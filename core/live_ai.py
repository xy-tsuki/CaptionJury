"""实时转写的 AI 层（issue #8）：滚动修正定稿、会议摘要、实时翻译。

都在单独的线程里跑，不拖慢识别；网络出错只记一条提示，过一会儿再试，不影响转写和保存。
- 翻译：每出一批定稿就翻，悬浮窗和文字稿都显示；修正改了字的句子重翻。
- 修正：定稿攒够 FIX_SEC 秒（或最早一句等了 FIX_WAIT 秒、或结束时）交给 AI，只改有依据的识别错误
  （同音字、专有名词、第一遍和第二遍写法不同的地方），改动太大的不采用（accept_fix）。
- 摘要：每 SUM_SEC 秒在上一版摘要上增量更新（按话题分点，另列决定和待办），也作为修正时的背景。

接口和校对 AI 共用 deepseek.Chat：可以用设置里的校对 AI（只能是接口方式），也可以用免费大模型
（硅基流动、智谱，密钥按服务商存，和翻译用的是同一个文件）。复制给 Agent 的方式等不及实时，不支持。
"""
import difflib
import re
import threading
import time

import httpx

from . import deepseek, store

# 免费大模型：和翻译（core/translate.py 的 FREE_LLM，在翻译分支）用同一组，2026-11-29 实测这两个格式最稳
FREE_LLM = {"siliconflow": "THUDM/GLM-4-9B-0414", "zhipu": "glm-4-flash-250414"}
CONF = {"fix": False, "summary": False, "tr": "", "engine": "llm", "provider": "siliconflow", "model": ""}
TR_LANGS = {"zh": "简体中文", "ja": "日语", "en": "英语"}

FIX_SEC = 20.0  # 定稿攒够这么多秒交给 AI 修正
FIX_WAIT = 40.0  # 最早一句没修正的等了这么久（按录音时间）也交
FIX_MAX = 40  # 一次最多这么多句
TR_MAX = 30
SUM_SEC = 90.0  # 摘要每多这么多秒的新内容更新一次
SUM_MAX_TOPICS = 12
RETRY_AFTER = 20.0  # 请求失败后隔这么久再试
BEFORE = 6  # 修正、翻译时带上前面几句作上下文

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
    chat.max_tokens = 4096
    return chat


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


FIX_SYS = """你在给实时语音识别的字幕改错。语音是中文、日语或两者混说，识别模型是 Qwen3-ASR。
输入 JSON：terms 是词库（人名、作品名、术语，写法以它为准）；summary 是到目前为止的会议摘要；
before 是前面几句（已经改过，只作上下文，不要输出）；lines 是要检查的句子（k 是编号）；
first_pass 是同一段音频第一遍识别的写法（分段更短，常有错，但和 lines 写法不同的地方往往就是识别出错的地方）。
只改有把握的识别错误：同音字或近音词写错、专有名词写错（按词库和上下文）、明显漏字多字、日语该用汉字假名写错。
不要润色、不要改口语和语气词、不要补全没说完的话、不要合并或拆分句子、不要改标点。没把握就不改。
只回复 JSON：{"items": [{"k": 编号, "text": "改后的整句", "reason": "很短的原因"}]}，只列改了的句子，没有要改的回 {"items": []}。"""

TR_SYS = """你在给实时字幕做翻译。把 lines 里每一句译成{lang}，口语自然、简洁，适合当字幕；
人名、作品名、术语按 terms 和上下文统一译法；before 是前面几句的原文和译文，只作参考，不要输出。
某句已经是{lang}时原样写回。只回复 JSON：{{"items": [{{"k": 编号, "tr": "译文"}}]}}，每句都要有。"""

SUM_SYS = """你在给一场正在进行的会议（或直播、课程）做实时摘要，用{lang}写。
输入 JSON：summary 是上一版摘要（可能为空）；new 是之后新说的话（t 是开始的秒数）；terms 是词库。
在上一版的基础上更新：新内容归到已有话题下或开新话题，已有要点可以合并、改写得更准，不要无故删掉。
每个话题写标题（不超过 16 字）、开始的秒数 t、2–6 条要点（每条不超过 40 字，写具体内容，不写“讨论了某事”这种空话）；
明确作出的决定放 decisions，要做的事（谁、做什么、什么时候）放 todos，没有就给空列表。话题最多 {n} 个，按时间排。
只回复 JSON：{{"topics": [{{"title": "", "t": 秒数, "points": [""]}}], "decisions": [""], "todos": [""]}}"""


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
    """跟着一次实时转写跑的 AI 线程。session 要有 state（items、rev）、terms、bump()；chat_factory 用来在测试里换掉接口。"""

    def __init__(self, session, chat_factory=None):
        self.s = session
        self.make = chat_factory or (lambda c: make_chat(store.load_config(), c))
        self.conf = dict(CONF)
        self.chat = None
        self.chat_key = None
        self.ending = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.p1 = {}  # 第二遍替换掉的第一遍写法：{组号: 文字}
        self.sum_upto = 0.0  # 摘要已经包含到哪一秒（定稿的结束时间）
        self.fail_at = 0.0
        session.state.update(ai={"busy": "", "error": "", "fixed": 0, "calls": 0}, summary=None, srev=0)

    def set_conf(self, c):
        self.conf = CONF | {k: v for k, v in (c or {}).items() if k in CONF}
        self.s.state["ai"]["error"] = ""
        self.fail_at = 0.0
        self.wake.set()

    def on(self):
        c = self.conf
        return bool(c["fix"] or c["summary"] or c["tr"] in TR_LANGS)

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def finish(self, timeout=90):
        """录音结束后把剩下的都处理完再返回（最多等 timeout 秒）。"""
        self.ending.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout)
        if self.chat:
            self._close()
            self.chat = None

    def _close(self):
        client = getattr(self.chat, "client", None)
        if client:
            client.close()

    # ---------- 线程 ----------
    def _loop(self):
        while True:
            ending = self.ending.is_set()
            try:
                did = self.step(ending)
            except Exception as e:  # 接口出错、回复不对：记下来，过一会儿再试，不影响转写
                self._fail(e)
                did = False
                if ending:
                    return
            if ending and not did:
                return
            if not did:
                self.wake.wait(1.0)
                self.wake.clear()

    def _fail(self, e):
        msg = str(e).splitlines()[0][:160] if str(e) else e.__class__.__name__
        self.s.state["ai"].update(error=msg, busy="")
        self.fail_at = time.time()

    def _get_chat(self):
        key = (self.conf["engine"], self.conf["provider"], self.conf.get("model"))
        if self.chat is None or self.chat_key != key:
            if self.chat:
                self._close()
            self.chat = self.make(self.conf)
            self.chat_key = key
        return self.chat

    def _ask(self, what, system, payload):
        ai = self.s.state["ai"]
        ai["busy"] = what
        try:
            reply, _ = self._get_chat().ask(system, payload)
        finally:
            ai["busy"] = ""
        ai["calls"] += 1
        ai["error"] = ""
        return reply

    def step(self, ending=False):
        """做一件到时候该做的事，做了返回 True。顺序：该修正就先修正（免得刚翻完又改），再翻译，最后摘要。"""
        if not self.on() or (not ending and time.time() - self.fail_at < RETRY_AFTER):
            return False
        finals = [x for x in self.s.state["items"] if x.get("st") == "final"]
        if not finals:
            return False
        c = self.conf
        if c["fix"]:
            todo = [x for x in finals if not x.get("ai_ok")]
            span = sum(x["b"] - x["a"] for x in todo)
            now = self.s.state.get("elapsed") or finals[-1]["b"]
            if todo and (ending or span >= FIX_SEC or now - todo[0]["a"] >= FIX_WAIT):
                self.fix(finals, todo[:FIX_MAX])
                return True
        if c["tr"] in TR_LANGS:
            todo = [x for x in finals if x.get("tr_src") != x["text"] or x.get("tr_lang") != c["tr"]]
            if todo:
                self.translate(finals, todo[:TR_MAX])
                return True
        if c["summary"]:
            ready = [x for x in finals if x["a"] >= self.sum_upto - 0.01 and (x.get("ai_ok") or not c["fix"])]
            span = sum(x["b"] - x["a"] for x in ready)
            if ready and (span >= SUM_SEC or (ending and span > 0) or (self.s.state["summary"] is None and span >= SUM_SEC / 3)):
                self.summarize(ready)
                return True
        return False

    # ---------- 三件事 ----------
    def _before(self, finals, first, tr=False):
        i = finals.index(first)
        prev = finals[max(0, i - BEFORE):i]
        return [{"text": x["text"], "tr": x.get("tr", "")} if tr else x["text"] for x in prev]

    def fix(self, finals, todo):
        groups = {x.get("g") for x in todo} - {None}
        payload = {"terms": self.s.terms[:200], "summary": summary_md(self.s.state["summary"]) if self.s.state["summary"] else "",
                   "before": self._before(finals, todo[0]), "lines": [{"k": x["k"], "text": x["text"]} for x in todo],
                   "first_pass": [self.p1[g] for g in sorted(groups) if g in self.p1]}
        reply = self._ask("修正", FIX_SYS, payload)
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

    def translate(self, finals, todo):
        lang = self.conf["tr"]
        payload = {"terms": self.s.terms[:200], "before": self._before(finals, todo[0], tr=True),
                   "lines": [{"k": x["k"], "text": x["text"]} for x in todo]}
        reply = self._ask("翻译", TR_SYS.format(lang=TR_LANGS[lang]), payload)
        got = {it.get("k"): str(it.get("tr") or "").strip() for it in reply.get("items") or [] if isinstance(it, dict)}
        for x in todo:
            tr = got.get(x["k"])
            if tr is None or bad_tr(x["text"], tr):
                x["tr_try"] = x.get("tr_try", 0) + 1
                if tr is None and x["tr_try"] < 2:
                    continue  # 漏了的下一轮再翻一次
                tr = ""
            if plain(tr) == plain(x["text"]):
                tr = ""  # 本来就是目标语言，不重复显示
            x.update(tr=tr, tr_src=x["text"], tr_lang=lang)
        self.s.bump()

    def summarize(self, ready):
        lang = TR_LANGS.get(self.conf["tr"], "简体中文")
        payload = {"summary": self.s.state["summary"] or {}, "terms": self.s.terms[:200],
                   "new": [{"t": round(x["a"]), "text": x["text"]} for x in ready]}
        reply = self._ask("摘要", SUM_SYS.format(lang=lang, n=SUM_MAX_TOPICS), payload)
        s = check_summary(reply)
        if s is None:
            raise ValueError("摘要的回复格式不对，过一会儿再试")
        s["upto"] = ready[-1]["b"]
        self.sum_upto = ready[-1]["b"]
        self.s.state["summary"] = s
        self.s.state["srev"] += 1
