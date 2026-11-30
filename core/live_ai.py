"""实时转写的 AI 层（issue #8）：实时翻译、滚动修正、会议摘要。

三件事各跑一个线程（互不等待：摘要一次要十几秒，不能挡住翻译），网络出错只记一条提示，过一会儿再试，
不影响转写和保存。
- 翻译：跟着第一遍的暂定段走，出一段翻一段（不等第二遍定稿，定稿要晚 12–25 秒）；第二遍替换、修正改了字的重翻。
  默认用谷歌翻译（不用密钥，一次零点几秒），正在说的草稿也翻；也可以用百度翻译或 AI（慢，但术语更准）。
- 修正：定稿攒够 FIX_SEC 秒（或最早一句等了 FIX_WAIT 秒、或结束时）交给 AI，只改有依据的识别错误
  （同音字、专有名词、第一遍和第二遍写法不同的地方），改动太大的不采用（accept_fix）。
- 摘要：先攒 SUM_FIRST 秒出第一版，之后每 SUM_SEC 秒在上一版上增量更新（按话题分点，另列决定和待办）；
  用暂定段也行，不等定稿和修正。

AI 接口和校对 AI 共用 deepseek.Chat：可以用设置里的校对 AI（只能是接口方式），也可以用免费大模型
（硅基流动、智谱，密钥按服务商存，和翻译用的是同一个文件）。复制给 Agent 的方式等不及实时，不支持。
谷歌、百度两个翻译接口和翻译分支（core/translate.py 的 Google / Baidu）是同一套做法，合并后可以并成一处。
"""
import difflib
import hashlib
import json
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import deepseek, store

# 免费大模型：和翻译（core/translate.py 的 FREE_LLM，在翻译分支）用同一组，2026-11-29 实测这两个格式最稳
FREE_LLM = {"siliconflow": "THUDM/GLM-4-9B-0414", "zhipu": "glm-4-flash-250414"}
# tr_engine：google 谷歌翻译、baidu 百度翻译、ai 用 engine 选的 AI 接口
CONF = {"fix": False, "summary": False, "tr": "", "tr_engine": "google",
        "engine": "llm", "provider": "siliconflow", "model": ""}
TR_LANGS = {"zh": "简体中文", "ja": "日语", "en": "英语"}
TR_ENGINES = {"google": "谷歌翻译", "baidu": "百度翻译", "ai": "AI"}
BAIDU_KEY = "baidutr"  # 和翻译分支同一个文件：两行，APP ID、密钥

FIX_SEC = 8.0  # 定稿攒够这么多秒交给 AI 修正
FIX_WAIT = 15.0  # 最早一句没修正的等了这么久（按录音时间）也交
FIX_MAX = 20  # 一次最多这么多句
TR_MAX_AI = 6  # AI 翻译一次最多几句（越少越快，积压时先翻最新的）
TR_MAX_MT = 40  # 翻译接口一次最多几句
SUM_FIRST = 20.0  # 第一版摘要攒这么多秒就出
SUM_SEC = 60.0  # 之后每多这么多秒的新内容更新一次
SUM_MAX_TOPICS = 8
RETRY_AFTER = {"tr": 5.0, "fix": 20.0, "sum": 20.0}  # 请求失败后隔这么久再试
LANE_NAME = {"tr": "翻译", "fix": "修正", "sum": "摘要"}
BEFORE = 2  # 修正、翻译时带上前面几句作上下文（多了只会让请求变慢）
TERMS_FIX = 60  # 修正时最多带多少个词库词

_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)


def conf(cfg):
    return CONF | ((cfg.get("live") or {}).get("ai") or {})


def plain(text):
    return _PUNCT.sub("", text or "")


def make_chat(cfg, c):
    """按设置建接口连接；缺东西时抛 RuntimeError，写明怎么补。"""
    if c["engine"] == "llm":
        p = c["provider"] if c["provider"] in FREE_LLM else "siliconflow"
        cc = dict(cfg, proof_mode="api", proof_provider=p, proof_url=deepseek.PROVIDERS[p][1],
                  proof_model=c.get("model") or FREE_LLM[p])
        key = store.get_key(p)
        if not key:
            raise RuntimeError(f"还没有保存{deepseek.PROVIDERS[p][0]}的密钥")
    else:
        if cfg.get("proof_mode") == "agent":
            raise RuntimeError("校对 AI 现在是「复制给 Agent」方式，实时 AI 只能走接口：请在设置里换成接口，或改用免费大模型")
        cc = cfg
        key = store.get_key()
        if not key:
            raise RuntimeError("校对 AI 还没有保存密钥")
    chat = deepseek.Chat(cc, key, 60)
    chat.max_tokens = 2048
    return chat


# ---------- 翻译接口 ----------

def _post(url, params=None, data=None, timeout=10):
    """用标准库发请求：谷歌的网页接口会把 httpx 的请求当成机器人、一律回 429（翻译分支 2026-11 实测）。"""
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data or {}).encode("utf-8"),
                                 headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b"").decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        raise ValueError(f"连不上：{getattr(e, 'reason', e)}") from None


class Google:
    """谷歌翻译的网页接口（client=gtx）：不用密钥、很快，但不是官方接口，可能限流，中国大陆要能访问谷歌才行。"""
    drafts = True  # 够快，正在说的草稿也翻
    CODES = {"zh": "zh-CN", "ja": "ja", "en": "en"}

    def __init__(self, post=_post):
        self.post = post

    def one(self, text, tgt):
        try:
            code, body = self.post("https://translate.googleapis.com/translate_a/single",
                                   {"client": "gtx", "sl": "auto", "tl": self.CODES[tgt], "dt": "t"}, {"q": text})
        except ValueError as e:
            raise ValueError(f"谷歌翻译{e}（中国大陆要能访问谷歌才能用，连不上可以换百度翻译）") from None
        if code >= 400:
            raise ValueError(f"谷歌翻译返回 {code}" + ("（请求太频繁，过一会儿再试）" if code == 429 else ""))
        try:
            return "".join(str(seg[0]) for seg in json.loads(body)[0] if seg and seg[0])
        except (ValueError, TypeError, IndexError, KeyError):
            raise ValueError("谷歌翻译返回的内容看不懂") from None

    def lines(self, texts, tgt):
        """一次翻好几行：用换行连起来发，回来按行拆开；行数对不上就一行一行翻。"""
        out = self.one("\n".join(texts), tgt).split("\n")
        if len(out) != len(texts):
            out = [self.one(t, tgt) for t in texts]
        return out


class Baidu:
    """百度翻译开放平台：要 APP ID 和密钥，个人认证后每月有免费额度，中国大陆能直接用。
    标准版每秒只能请求一次、额度有限，所以不翻草稿。"""
    drafts = False
    URL = "https://fanyi-api.baidu.com/api/trans/vip/translate"
    CODES = {"zh": "zh", "ja": "jp", "en": "en"}
    GAP = 1.05
    ERRORS = {"52003": "APP ID 或密钥不对", "54001": "签名错误，请检查密钥", "54003": "请求太频繁", "54004": "免费额度用完了",
              "58002": "服务没有开通", "90107": "认证没有通过或者还没生效"}

    def __init__(self, appid, secret, post=_post):
        self.appid, self.secret, self.post, self.last = appid, secret, post, 0.0

    def lines(self, texts, tgt):
        wait = self.last + self.GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        q, salt = "\n".join(texts), str(random.randint(32768, 65536))
        sign = hashlib.md5(f"{self.appid}{q}{salt}{self.secret}".encode("utf-8")).hexdigest()
        code, body = self.post(self.URL, None, {"q": q, "from": "auto", "to": self.CODES[tgt], "appid": self.appid, "salt": salt, "sign": sign})
        self.last = time.time()
        if code >= 400:
            raise ValueError(f"百度翻译返回 {code}")
        try:
            data = json.loads(body)
        except ValueError:
            raise ValueError("百度翻译返回的内容看不懂") from None
        if "error_code" in data and str(data["error_code"]) != "52000":
            c = str(data["error_code"])
            raise ValueError(f"百度翻译出错（{c}）：{self.ERRORS.get(c, data.get('error_msg', ''))}")
        out = [str(x.get("dst", "")) for x in data.get("trans_result") or []]
        return out if len(out) == len(texts) else ["" for _ in texts]


def make_mt(engine):
    if engine == "baidu":
        appid, _, secret = (store.get_key(BAIDU_KEY) or "").partition("\n")
        if not appid.strip() or not secret.strip():
            raise RuntimeError("还没有保存百度翻译的 APP ID 和密钥")
        return Baidu(appid.strip(), secret.strip())
    return Google()


def accept_fix(old, new):
    """AI 改的这句能不能用：不能空、要真的改了字（只动标点的不算）、和原文要大体对得上。"""
    a, b = plain(old), plain(new)
    if not b or a == b:
        return False
    if not 0.6 <= len(b) / max(1, len(a)) <= 1.6:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.5


def bad_tr(src, tr):
    """明显不对的译文：空的、比原文长太多的。"""
    return not tr or len(tr) > 4 * len(src) + 30


def _mmss(t):
    t = int(t or 0)
    return f"{t // 60:02d}:{t % 60:02d}"


# 提示词尽量短：免费小模型输入越长越慢；修正只要求输出改了的句子
FIX_SYS = """给实时语音识别（Qwen3-ASR，中文/日语/混说）的字幕改错。
输入：terms 词库（专有名词以它为准）；before 前文（不输出）；lines 要检查的句子；first_pass 同段第一遍识别（和 lines 不同处常是错处）。
只改有把握的识别错误：同音近音字、专有名词、明显漏字多字、日语汉字假名写错。不润色、不改语气词、不改标点、不合并拆分。没把握就不改。
只回复 JSON：{"items": [{"k": 编号, "text": "改后整句", "reason": "很短的原因"}]}，只列改了的，没有就 {"items": []}。"""

TR_SYS = """把 lines 每句译成{lang}，口语、简洁，当字幕用；专有名词按 terms 译；before 是前文（不输出）。已经是{lang}的原样写回。
只回复 JSON：{{"items": [{{"k": 编号, "tr": "译文"}}]}}"""

SUM_SYS = """给正在进行的会议（或直播、课程）做实时摘要，用{lang}写。
输入：summary 上一版（可能为空）；new 之后新说的话（t 是秒数）；terms 词库。
在上一版上更新：新内容归进已有话题或开新话题，不要无故删掉旧要点。每个话题：标题（≤12 字）、开始秒数 t、2–4 条要点（每条 ≤30 字，写具体内容）。
明确的决定放 decisions，要做的事放 todos，没有就空列表。话题最多 {n} 个，按时间排。
只回复 JSON：{{"topics": [{{"title": "", "t": 秒数, "points": [""]}}], "decisions": [], "todos": []}}"""


def check_summary(reply):
    """摘要回复的结构对不对，对就整理好返回，不对返回 None。"""
    if not isinstance(reply, dict) or not isinstance(reply.get("topics"), list):
        return None
    topics = []
    for t in reply["topics"][:SUM_MAX_TOPICS]:
        if not isinstance(t, dict) or not str(t.get("title") or "").strip():
            continue
        pts = [str(p).strip()[:80] for p in (t.get("points") or []) if isinstance(p, (str, int, float)) and str(p).strip()]
        try:
            at = max(0.0, float(t.get("t") or 0))
        except (TypeError, ValueError):
            at = 0.0
        topics.append({"title": str(t["title"]).strip()[:30], "t": at, "points": pts[:8]})
    if not topics and reply["topics"]:
        return None

    def strs(v):
        return [str(x).strip()[:80] for x in (v or []) if isinstance(x, (str, int, float)) and str(x).strip()][:10]
    return {"topics": sorted(topics, key=lambda x: x["t"]), "decisions": strs(reply.get("decisions")), "todos": strs(reply.get("todos"))}


def summary_md(s, title=""):
    """摘要写成 Markdown（存进任务目录、复制用）。"""
    out = [f"# {title or '会议摘要'}", ""]
    for t in s.get("topics", []):
        out.append(f"## {t['title']}（{_mmss(t['t'])}）")
        out += [f"- {p}" for p in t["points"]] + [""]
    for name, key in (("决定", "decisions"), ("待办", "todos")):
        if s.get(key):
            out.append(f"## {name}")
            out += [f"- {p}" for p in s[key]] + [""]
    return "\n".join(out).rstrip() + "\n"


class LiveAI:
    """跟着一次实时转写跑的 AI。session 要有 state（items、draft、rev）、terms、bump()。
    翻译、修正、摘要三条线（tr / fix / sum）各一个线程、各一个连接，互不等待；
    chat_factory、mt_factory 用来在测试里换掉接口。"""
    LANES = ("tr", "fix", "sum")

    def __init__(self, session, chat_factory=None, mt_factory=None):
        self.s = session
        self.make = chat_factory or (lambda c: make_chat(store.load_config(), c))
        self.make_mt = mt_factory or make_mt
        self.conf = dict(CONF)
        self.chats = {}  # 线 -> (接口设置, 连接)
        self.mt = None
        self.ending = threading.Event()
        self.wakes = {k: threading.Event() for k in self.LANES}
        self.threads = []
        self.by_lane = {}
        self.p1 = {}  # 第二遍替换掉的第一遍写法：{组号: 文字}
        self.sum_upto = 0.0  # 摘要已经包含到哪一秒
        self.fail_at = {k: 0.0 for k in self.LANES}
        self.errors = {}
        self.busy = set()
        session.state.update(ai={"busy": "", "error": "", "fixed": 0, "calls": 0, "secs": {}}, summary=None, srev=0)

    def wake(self):
        for e in self.wakes.values():
            e.set()

    def set_conf(self, c):
        old = self.conf
        self.conf = CONF | {k: v for k, v in (c or {}).items() if k in CONF}
        if self.conf["tr_engine"] != old["tr_engine"]:
            self.mt = None
        self.errors.clear()
        self._show()
        self.fail_at = {k: 0.0 for k in self.LANES}
        self.wake()

    def on(self):
        c = self.conf
        return bool(c["fix"] or c["summary"] or c["tr"] in TR_LANGS)

    def start(self):
        for lane in self.LANES:
            t = threading.Thread(target=self._loop, args=(lane,), daemon=True)
            t.start()
            self.threads.append(t)
            self.by_lane[lane] = t

    def finish(self, timeout=90):
        """录音结束后把剩下的都处理完再返回（最多等 timeout 秒）。"""
        self.ending.set()
        self.wake()
        end = time.time() + timeout
        for t in self.threads:
            t.join(max(0.0, end - time.time()))
        for _, chat in self.chats.values():
            client = getattr(chat, "client", None)
            if client:
                client.close()
        self.chats = {}

    # ---------- 线程 ----------
    def _loop(self, lane):
        step = getattr(self, "step_" + lane)
        while True:
            ending = self.ending.is_set()
            try:
                did = step(ending)
            except Exception as e:  # 接口出错、回复不对：记下来，过一会儿再试，不影响转写
                self._fail(lane, e)
                did = False
                if ending:
                    return
            if ending and not did:
                fixer = self.by_lane.get("fix")
                if lane != "tr" or not fixer or not fixer.is_alive():
                    return
                time.sleep(0.1)  # 结束时修正可能还会改字，等它做完再收尾，改过的句子要重翻
                continue
            if not did:
                self.wakes[lane].wait(0.3 if lane == "tr" else 1.0)
                self.wakes[lane].clear()

    def _cool(self, lane, ending):
        """刚出过错：歇一会儿再请求（结束时不歇）。"""
        return not ending and time.time() - self.fail_at[lane] < RETRY_AFTER[lane]

    def _fail(self, lane, e):
        self.errors[lane] = str(e).splitlines()[0][:160] if str(e) else e.__class__.__name__
        self.fail_at[lane] = time.time()
        self._show()

    def _show(self):
        ai = self.s.state["ai"]
        ai["busy"] = "、".join(LANE_NAME[k] for k in self.LANES if k in self.busy)
        ai["error"] = "；".join(f"{LANE_NAME[k]}：{v}" for k, v in self.errors.items())

    def _timed(self, lane, fn):
        """跑一次请求：记耗时（界面显示，用来看哪条线慢）和忙闲；成功就清掉这条线的错误。"""
        self.busy.add(lane)
        self._show()
        t0 = time.time()
        try:
            out = fn()
        finally:
            self.busy.discard(lane)
            self._show()
        ai = self.s.state["ai"]
        ai["secs"] = dict(ai["secs"], **{lane: round(time.time() - t0, 1)})
        ai["calls"] += 1
        if self.errors.pop(lane, None) is not None:
            self._show()
        return out

    def _ask(self, lane, system, payload):
        key = (self.conf["engine"], self.conf["provider"], self.conf.get("model"))
        if lane not in self.chats or self.chats[lane][0] != key:
            self.chats[lane] = (key, self.make(self.conf))
        chat = self.chats[lane][1]
        return self._timed(lane, lambda: chat.ask(system, payload)[0])

    def step(self, ending=False):
        """三条线各走一步（测试用；平时各在各的线程里跑），做了任何一件就返回 True。"""
        did = False
        for lane in self.LANES:
            did = getattr(self, "step_" + lane)(ending) or did
        return did

    # ---------- 翻译 ----------
    def _need_tr(self, x):
        return (x.get("tr_src") != x["text"] or x.get("tr_lang") != self.conf["tr"]) and x.get("tr_try", 0) < 2

    def step_tr(self, ending=False):
        c = self.conf
        if c["tr"] not in TR_LANGS or self._cool("tr", ending):
            return False
        items = self.s.state["items"]
        ai = c["tr_engine"] == "ai"
        todo = [x for x in items if self._need_tr(x)][-(TR_MAX_AI if ai else TR_MAX_MT):]  # 积压时先翻最新的
        if todo:
            self.translate(items, todo)
            return True
        d = self.s.state.get("draft")
        if ai or ending or not d or not d.get("text") or d.get("tr_src") == d["text"]:
            return False
        if self.mt is None:
            self.mt = self.make_mt(c["tr_engine"])
        if not self.mt.drafts:
            return False
        src = d["text"]
        tr = str(self._timed("tr", lambda: self.mt.lines([src], c["tr"]))[0]).strip()
        d.update(tr="" if plain(tr) == plain(src) or bad_tr(src, tr) else tr, tr_src=src)
        return True

    def translate(self, items, todo):
        lang = self.conf["tr"]
        if self.conf["tr_engine"] == "ai":
            text = "".join(x["text"] for x in todo)
            i = items.index(todo[0]) if todo[0] in items else 0
            before = [{"text": x["text"], "tr": x.get("tr", "")} for x in items[max(0, i - BEFORE):i]]
            payload = {"terms": [t for t in self.s.terms if t in text][:20], "before": before,
                       "lines": [{"k": x["k"], "text": x["text"]} for x in todo]}
            reply = self._ask("tr", TR_SYS.format(lang=TR_LANGS[lang]), payload)
            got = {it.get("k"): str(it.get("tr") or "").strip() for it in reply.get("items") or [] if isinstance(it, dict)}
        else:
            if self.mt is None:
                self.mt = self.make_mt(self.conf["tr_engine"])
            srcs = [x["text"] for x in todo]
            out = self._timed("tr", lambda: self.mt.lines(srcs, lang))
            got = {x["k"]: str(t).strip() for x, t in zip(todo, out)}
        for x in todo:
            tr = got.get(x["k"])
            if tr is None or bad_tr(x["text"], tr):
                x["tr_try"] = x.get("tr_try", 0) + 1
                if tr is None and x["tr_try"] < 2:
                    continue  # 漏了的下一轮再翻一次
                tr = ""
            if plain(tr) == plain(x["text"]):
                tr = ""  # 本来就是目标语言，不重复显示
            x.update(tr=tr, tr_src=x["text"], tr_lang=lang, tr_try=0)
        self.s.bump()

    # ---------- 修正 ----------
    def step_fix(self, ending=False):
        if not self.conf["fix"] or self._cool("fix", ending):
            return False
        finals = [x for x in self.s.state["items"] if x.get("st") == "final"]
        todo = [x for x in finals if not x.get("ai_ok")]
        if not todo:
            return False
        span = sum(x["b"] - x["a"] for x in todo)
        now = self.s.state.get("elapsed") or finals[-1]["b"]
        if ending or span >= FIX_SEC or now - todo[0]["a"] >= FIX_WAIT:
            self.fix(finals, todo[:FIX_MAX])
            return True
        return False

    def fix(self, finals, todo):
        groups = {x.get("g") for x in todo} - {None}
        i = finals.index(todo[0])
        payload = {"terms": self.s.terms[:TERMS_FIX], "before": [x["text"] for x in finals[max(0, i - BEFORE):i]],
                   "lines": [{"k": x["k"], "text": x["text"]} for x in todo],
                   "first_pass": [self.p1[g] for g in sorted(groups) if g in self.p1]}
        reply = self._ask("fix", FIX_SYS, payload)
        by_k = {x["k"]: x for x in todo}
        changed = 0
        for it in reply.get("items") or []:
            if not isinstance(it, dict):
                continue
            x = by_k.get(it.get("k"))
            new = str(it.get("text") or "").strip()
            if x is None or not accept_fix(x["text"], new):
                continue
            x.setdefault("asr", x["text"])
            x.update(text=new, why=str(it.get("reason") or "").strip()[:60], ai="fix")
            changed += 1
        for x in todo:
            x["ai_ok"] = True
        self.s.state["ai"]["fixed"] += changed
        self.s.bump()
        if changed:
            self.wakes["tr"].set()  # 改了字的重翻

    # ---------- 摘要 ----------
    def step_sum(self, ending=False):
        if not self.conf["summary"] or self._cool("sum", ending):
            return False
        ready = [x for x in self.s.state["items"] if x["a"] >= self.sum_upto - 0.01]
        span = sum(x["b"] - x["a"] for x in ready)
        first = self.s.state["summary"] is None
        if ready and (span >= (SUM_FIRST if first else SUM_SEC) or (ending and span > 0)):
            self.summarize(ready)
            return True
        return False

    def summarize(self, ready):
        lang = TR_LANGS.get(self.conf["tr"], "简体中文")
        text = "".join(x["text"] for x in ready)
        prev = {k: v for k, v in (self.s.state["summary"] or {}).items() if k != "upto"}
        payload = {"summary": prev, "terms": [t for t in self.s.terms if t in text][:30],
                   "new": [{"t": round(x["a"]), "text": x["text"]} for x in ready]}
        reply = self._ask("sum", SUM_SYS.format(lang=lang, n=SUM_MAX_TOPICS), payload)
        s = check_summary(reply)
        if s is None:
            raise ValueError("回复格式不对，过一会儿再试")
        s["upto"] = ready[-1]["b"]
        self.sum_upto = ready[-1]["b"]
        self.s.state["summary"] = s
        self.s.state["srev"] += 1
