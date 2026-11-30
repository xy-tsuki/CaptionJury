"""实时转写的 AI 层（issue #8）：实时翻译、滚动修正、会议摘要。

三件事各跑一个线程（互不等待：摘要一次要十几秒，不能挡住翻译），网络出错只记一条提示，过一会儿再试，
不影响转写和保存。
- 翻译：跟着第一遍的暂定段走，出一段翻一段（不等第二遍定稿，定稿要晚 12–25 秒）。第二遍定稿先沿用暂定段的译文
  （carry_tr），修正改了字的也先留着旧译文，结束时再统一重翻：转写中每改一次就重翻，请求多了会被谷歌限流
  （2026-11-30 实测三分钟左右就回 429），译文也会刚出来就消失。正在说的草稿不翻。
  默认用谷歌翻译（不用密钥，一次零点几秒）；也可以用百度翻译或 AI（慢，但术语更准）。
- 修正：定稿攒够 FIX_SEC 秒（或最早一句等了 FIX_WAIT 秒、或结束时）交给 AI，只改有依据的识别错误
  （同音字、专有名词、第一遍和第二遍写法不同的地方），改动太大的不采用（accept_fix）。
- 纪要（摘要）：先攒 SUM_FIRST 秒出第一版，之后每 SUM_SEC 秒按整份文字稿重写一份多层级 Markdown 大纲
  （标题、带时间的话题、要点和细节、决定、待办）；同一次请求里另写一份思维导图（map）：按概念而不是按时间组织，
  中心主题 → 核心对象和问题 → 原因、方案、分歧、例子等关键词，不照搬大纲（只把大纲换个样子画没有意义，2026-12-01 用户反馈）。
  界面用 markmap 画导图。可以单独选模型（sum_engine）：
  纪要不急，适合用准但慢的模型；免费小模型写的纪要太潦草，按小段增量合并还会把前面的顶掉（2026-11-30 用户实测）。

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
# sum_engine：纪要用哪个接口，空表示和修正一样（engine），也可以单独选 llm / proof
CONF = {"fix": False, "summary": False, "tr": "", "tr_engine": "google",
        "engine": "llm", "provider": "siliconflow", "model": "", "sum_engine": "", "tr_ai": ""}
TR_LANGS = {"zh": "简体中文", "ja": "日语", "en": "英语"}
TR_ENGINES = {"google": "谷歌翻译", "baidu": "百度翻译", "ai": "AI"}
BAIDU_KEY = "baidutr"  # 和翻译分支同一个文件：两行，APP ID、密钥

FIX_SEC = 30.0  # 定稿攒够这么多秒交给 AI 修正（修正不急：改过的字只进文字稿，译文结束时才重翻）
FIX_WAIT = 60.0  # 最早一句没修正的等了这么久（按录音时间）也交
FIX_MAX = 20  # 一次最多这么多句
TR_MAX_AI = 6  # AI 翻译一次最多几句（越少越快，积压时先翻最新的）
TR_MAX_MT = 40  # 翻译接口一次最多几句
TR_MAX_END = 30  # 结束时重翻，一次最多几句
CAP_SHOW = 4  # 悬浮窗字幕流最近几条优先翻
# AI 翻译最多同时几个请求：一个一个排队时，新说完的一句要等上一句的请求回来，偶尔一个请求慢到十几秒，
# 后面的全被堵住（2026-12-01 重放实测译文在一句说完后中位 5.8 秒才出来）。
TR_PAR = 2
TR_TIMEOUT = 12.0  # AI 翻译一个请求最多等几秒，超时放弃、下一轮再翻（慢到这个份上，字幕早已滚走）
MT_GAP = 1.0  # 翻译接口两次请求至少隔这么久
BACKOFF = (30.0, 300.0)  # 被限流（429）后先歇 30 秒，再犯就翻倍，最多 5 分钟
SUM_FIRST = 30.0  # 第一版纪要攒这么多秒就出
SUM_SEC = 120.0  # 之后每多这么多秒的新内容重写一次
SUM_CHARS = 12000  # 文字稿超过这么多字时只给最近一段，连同上一版纪要
SUM_MD_MAX = 8000  # 纪要最长多少字
MAP_MAX = 4000  # 导图最长多少字
RETRY_AFTER = {"tr": 5.0, "fix": 20.0, "sum": 20.0}  # 请求失败后隔这么久再试
LANE_NAME = {"tr": "翻译", "fix": "修正", "sum": "摘要"}
BEFORE = 2  # 修正时带上前面几句作上下文（多了只会让请求变慢）
TR_BEFORE = 8  # 翻译带前面几句的原文和译文：AI 靠前文认出识别错的专有名词，也知道哪些已经译过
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
    chat.max_tokens = 4096  # 纪要较长；免费模型单次最多 4096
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
    标准版每秒只能请求一次、额度有限。"""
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


_SENT_END = re.compile(r"(?<=[。！？!?…])|(?<=\.)\s+")


def carry_tr(old, new):
    """第二遍把一串暂定段换成定稿时，先把暂定段的译文按字数分给新的定稿，免得译文消失；
    这些译文标成 tr_tmp，结束时再按定稿重翻。分不到的句子留空，转写中会补翻。"""
    done = [x for x in old if x.get("tr")]
    if not done or not new:
        return
    lang = done[0].get("tr_lang")
    sep = " " if lang == "en" else ""
    pieces = [p.strip() for x in done for p in _SENT_END.split(x["tr"]) if p and p.strip()]
    weights = [max(1, len(plain(x["text"]))) for x in new]
    total, n = sum(weights), len(pieces)
    out = [[] for _ in new]
    acc = 0
    bounds = []
    for w in weights:  # 每条定稿在全部字数里的结束位置
        acc += w
        bounds.append(acc / total)
    for i, p in enumerate(pieces):
        mid = (i + 0.5) / n
        j = next(j for j, b in enumerate(bounds) if mid <= b + 1e-9)
        out[j].append(p)
    for x, ps in zip(new, out):
        x.update(tr=sep.join(ps), tr_src=None, tr_lang=lang, tr_tmp=True)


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

# 2026-12-01 和一个转播间的同传字幕对比后改写：语音识别常把游戏名、店名写成乱七八糟的片假名，
# 要让 AI 结合前文推断原意、用中文圈通行的译名；半句只译半句，不然 AI 会把下一句的意思挪上来，译文和原文错一行。
# 同一请求里顺带改正原文（src）：悬浮窗上的原文也跟着变准，请求数不变。
# 同一段直播（10 分钟）重放实测：悬浮窗原文专有名词对 41/48、译文 32/36（对方逐帧核对 38/48、32/36；改之前 36/48、13/36）。
# 免费的 GLM-4-9B 用同样的提示词译文只有 17/36，它不认识这些名字。
TR_SYS = """你是直播同传字幕员，把语音识别结果实时整理成原文字幕，再译成{lang}。
lines 是刚识别出的句子（可能只是半句），before 是前面几句（原文和已给出的译文），terms 是词库。
- 语音识别常有同音错字、专有名词写错：结合 before 的话题推断原意。src 写改正后的原文：只改有把握的识别错误
  （同音近音字、专有名词、明显的漏字多字），可以补标点；不润色、不改口语和语气词；没把握就照抄。
- tr 是 src 的译文：游戏名、作品名、店名、人名用通行的译名（比如 スタバ→星巴克、ポケモン→宝可梦、ファミチキ→全家炸鸡），
  词库里有的按词库；口语、简洁，像字幕；每句只译它自己的内容，是半句就译成半句，不要把下一句的意思提前写进来，
  也不要重复 before 里已经译过的内容；只有语气词就写空字符串；原文已经是{lang}的 tr 写空字符串。
只回复 JSON：{{"items": [{{"k": 编号, "src": "改正后的原文", "tr": "译文"}}]}}"""

# 实时翻译走这个：只要译文、纯文本一行一句。同一句 DeepSeek 中位 1.26 秒，上面那种 JSON 带原文的 1.95 秒
# （2026-12-01 各 36 次实测）。改正原文另发 TR_SYS 并行去做，不拖慢译文。
TR_FAST = """你是直播同传字幕员，把语音识别结果实时译成{lang}字幕。
before 是前面几句（原文 => 已给出的译文），lines 是刚识别出的句子（可能只是半句），每行开头是编号。
- 识别常有同音错字、专有名词写错：结合前文推断原意；游戏名、作品名、店名、人名用通行的译名，terms 里有的按 terms。
- 译文口语、自然、简洁，像人工校对过的字幕，标点完整；半句就译半句，不要提前写下一句的意思，也不要重复前文已译的内容。
每句输出一行「编号|译文」，不要别的文字；只有语气词、或原文已经是{lang}时，竖线后面留空。"""
_TR_LINE = re.compile(r"^\s*(\d+)\s*[|｜]\s?(.*)$")


def tr_user(terms, before, lines):
    """TR_FAST 的输入：纯文本，比 JSON 短。"""
    out = []
    if terms:
        out.append("terms：" + "、".join(terms))
    out.append("before：")
    out += [f"{b['text']} => {b['tr']}" for b in before]
    out.append("lines：")
    out += [f"{x['k']}|{x['text']}" for x in lines]
    return "\n".join(out)


def tr_parse(reply, ks):
    """从「编号|译文」的回复里取出译文；只问一句、AI 没写编号时整段当译文。"""
    got = {}
    for ln in (reply or "").splitlines():
        m = _TR_LINE.match(ln)
        if m and int(m[1]) in ks:
            got[int(m[1])] = m[2].strip()
    if not got and len(ks) == 1 and (reply or "").strip() and "|" not in reply:
        got[ks[0]] = reply.strip()
    return got


SUM_SYS = """你在给一场正在进行的会议（或直播、课程、访谈）写实时纪要，用{lang}写，给正在听的人随时回顾用。
输入：transcript 是语音识别的文字稿（每行开头 [分:秒]，可能有同音错字，按上下文和 terms 词库理解）；
previous 是上一版纪要（文字稿太长时只给最近一段，这时在上一版的基础上补充，不要删掉上一版的内容；previous 为空就从头写）。
写成多层级的 Markdown 大纲：
# 一句话标题（概括这场在讲什么）
## 话题标题 [分:秒]（按时间顺序，话题的开始时间照抄文字稿里的时间）
- 要点：一句完整的话，写具体内容：谁、说了什么、数字、理由、结论
  - 细节或例子（需要时再分一层，最多三层）
最后两节固定为“## 决定”和“## 待办”（待办写清谁、做什么、什么时候），没有就写“- 暂无”。
要求：按意思归纳，不要逐句复述；同一件事只写一次；话题 3–10 个，每个 2–6 条要点；不确定的识别内容不要编造。

另写一份思维导图 map。它不是大纲换个样子：大纲按时间记“说了什么”，导图按概念理清“这些东西之间是什么关系”，帮人一眼看懂整体结构。
- 第一行 “# 中心主题”：整场围绕的核心对象或问题，2–10 个字的关键词，不是一句话。
- 一级分支（“- ”）3–7 个：按概念分，比如核心对象（人、项目、产品、作品）、要解决的问题、各方观点、方案、影响；
  不按时间先后、不照抄大纲的话题标题；不同时间说到的同一件事归到同一分支下。
- 下面每层缩进两个空格，用层级表示关系：组成部分、原因 → 结果、问题 → 方案、对比的两边、谁持什么观点、关键数字和例子。
  可以用“原因”“方案”“分歧”“例子”“待定”这样的短词做中间节点，把下面的内容归类。
- 每个节点是关键词或短语，一般不超过 12 个字，不写完整句子，不带时间；2–4 层，每个节点下 2–6 个。
- previous_map 是上一版导图（文字稿太长时才给），在它的基础上调整和补充。

只回复 JSON：{{"md": "Markdown 大纲", "map": "导图 Markdown"}}"""

_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def check_md(reply):
    """纪要回复的 Markdown 对不对：要有话题或要点。对就整理好返回，不对返回 None。"""
    md = reply.get("md") if isinstance(reply, dict) else None
    if not isinstance(md, str):
        return None
    md = _FENCE.sub("", md.strip()).strip()
    lines = [ln.rstrip() for ln in md.splitlines()]
    if not any(re.match(r"\s*(#{2,6}\s|[-*+]\s|\d+[.)]\s)", ln) for ln in lines):
        return None
    return "\n".join(lines)[:SUM_MD_MAX]


def check_map(reply):
    """导图对不对：至少要有两个分支。对就整理好返回（没有中心主题时补一个），不对返回 None。"""
    m = reply.get("map") if isinstance(reply, dict) else None
    if not isinstance(m, str):
        return None
    m = _FENCE.sub("", m.strip()).strip()
    lines = [ln.rstrip() for ln in m.splitlines() if ln.strip()]
    if sum(1 for ln in lines if re.match(r"\s*([-*+]|\d+[.)])\s", ln)) < 2:
        return None
    if not lines[0].startswith("# "):
        lines.insert(0, "# 导图")
    return "\n".join(lines)[:MAP_MAX]


def summary_md(s, title=""):
    """纪要存进任务目录、复制用的 Markdown；没有一级标题时用 title 补上。"""
    md = (s or {}).get("md", "").strip()
    if not md.startswith("# "):
        md = f"# {title or '会议纪要'}\n\n{md}"
    return md + "\n"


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
        self.cache = {}  # (目标语言, 原文) -> 译文
        self.mt_last = 0.0
        self.backoff = 0.0  # 被限流后这条线要歇多久，0 表示按 RETRY_AFTER
        self.tr_flying = set()  # 正在翻译中的条目编号（AI 翻译并行时不重复请求）
        self.src_busy = False  # 改正原文的请求在路上（同时只发一个）
        self.draft_busy = False  # 草稿的翻译请求在路上（同时只发一个）
        self.tr_lock = threading.Lock()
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
        self.threaded = True  # 先置上再起线程：线程一起来就可能走到 step_tr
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
                waiting = lane == "tr" and (self.tr_flying or self.src_busy or (fixer and fixer.is_alive()))
                if not waiting:
                    return
                time.sleep(0.1)  # 结束时修正可能还会改字，等它做完再收尾，改过的句子要重翻
                continue
            if not did:
                self.wakes[lane].wait(0.3 if lane == "tr" else 1.0)
                self.wakes[lane].clear()

    def _cool(self, lane, ending):
        """刚出过错：歇一会儿再请求（结束时不歇）。"""
        wait = self.backoff if lane == "tr" and self.backoff else RETRY_AFTER[lane]
        return not ending and time.time() - self.fail_at[lane] < wait

    def _fail(self, lane, e):
        msg = str(e).splitlines()[0][:160] if str(e) else e.__class__.__name__
        if lane == "tr" and "429" in msg:  # 被限流：一次比一次歇得久
            self.backoff = min(BACKOFF[1], self.backoff * 2) if self.backoff else BACKOFF[0]
            msg += f"，{int(self.backoff)} 秒后再试"
        self.errors[lane] = msg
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
        if lane == "tr":
            self.backoff = 0.0
        if self.errors.pop(lane, None) is not None:
            self._show()
        return out

    def lane_conf(self, lane):
        """这条线用的接口设置：纪要（sum_engine）和 AI 翻译（tr_ai）可以单独选接口，空的跟 engine。"""
        c = self.conf
        own = {"sum": c.get("sum_engine"), "tr": c.get("tr_ai")}.get(lane)
        if own in ("llm", "proof"):
            return dict(c, engine=own)
        return c

    def _chat(self, lane):
        c = self.lane_conf(lane)
        key = (c["engine"], c["provider"], c.get("model"))
        if lane not in self.chats or self.chats[lane][0] != key:
            self.chats[lane] = (key, self.make(c))
        chat = self.chats[lane][1]
        if lane == "tr" and getattr(chat, "client", None) is not None:
            chat.client.timeout = TR_TIMEOUT
        return chat

    def _ask(self, lane, system, payload):
        chat = self._chat(lane)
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

    def _need_now(self, x):
        """转写中要马上翻的：暂定段（悬浮窗显示的就是它们），以及第二遍定稿后一点译文都没有的。
        定稿和修正改过字的句子先沿用暂定段的译文，结束时再统一重翻：每改一次就重翻，请求太多会被谷歌限流，译文也会一闪一闪。"""
        if not self._need_tr(x):
            return False
        return x.get("st") == "tent" or not x.get("tr") or x.get("tr_lang") != self.conf["tr"]

    def step_tr(self, ending=False):
        c = self.conf
        if c["tr"] not in TR_LANGS or self._cool("tr", ending):
            return False
        items = self.s.state["items"]
        ai = c["tr_engine"] == "ai"
        if ending:
            todo = [x for x in items if self._need_tr(x) and x["k"] not in self.tr_flying][:TR_MAX_END]
        else:
            # 悬浮窗的字幕流优先（暂定段被第二遍换掉后还留在那里），再翻文字稿里缺译文的，积压时先翻最新的
            cap = [x for x in self.s.state.get("cap", [])[-CAP_SHOW:] if self._need_tr(x)]
            todo = cap or [x for x in items if self._need_now(x)][-(TR_MAX_AI if ai else TR_MAX_MT):]
        if ai and self.threaded and not ending:  # 线程里跑时 AI 翻译并行：新说完的一句不用等上一句的请求回来（结束时照旧一批批来）
            with self.tr_lock:
                todo = [x for x in todo if x["k"] not in self.tr_flying]
                if not todo:  # 说完的都在翻或翻完了：翻正在说的草稿
                    return self._draft_tr()
                if len(self.tr_flying) >= TR_PAR * TR_MAX_AI or self._flights >= TR_PAR:
                    return False
                self.tr_flying.update(x["k"] for x in todo)
                self._flights += 1
            threading.Thread(target=self._tr_flight, args=(items, todo), daemon=True).start()
            return True
        if not todo:
            return False
        self.translate(items, todo)
        return True

    def _draft_tr(self):
        """没有说完的句子要翻时，翻正在说的草稿：一句话说到一半译文就出来，不用等切段、识别完再翻。
        草稿每 1.5 秒更新一次，同时只发一个请求；切成正式段时先拿草稿的译文顶着（live._work）。"""
        d = self.s.state.get("draft")
        if not d or d.get("tr_src") == d["text"] or self.draft_busy or self._flights >= TR_PAR:
            return False
        self.draft_busy = True
        threading.Thread(target=self._tr_draft, args=(d, self.conf["tr"]), daemon=True).start()
        return True

    def _tr_draft(self, d, lang):
        text = d["text"]
        try:
            items = self.s.state["items"]
            before = [{"text": x["text"], "tr": x.get("tr", "")} for x in items[-TR_BEFORE:]]
            user = tr_user([t for t in self.s.terms if t in text][:20], before, [{"k": 0, "text": text}])
            reply = self._chat("tr").text(TR_FAST.format(lang=TR_LANGS[lang]), user)
            tr = tr_parse(reply, [0]).get(0, "")
            if tr and not bad_tr(text, tr) and plain(tr) != plain(text):
                d.update(tr=tr, tr_src=text)
                now = self.s.state.get("draft")
                if now is not None and now is not d and not now.get("tr") and plain(now["text"]).startswith(plain(text)[:4]):
                    now["tr"] = tr  # 草稿已经说长了（开头一样）：先顶着，下一轮再翻新的；换了一段话的不顶，免得对不上
            else:
                d["tr_src"] = text
        except Exception:  # noqa: BLE001  草稿翻不出来不要紧，切段后照常翻
            d["tr_src"] = text
        finally:
            self.draft_busy = False
            self.wakes["tr"].set()

    _flights = 0  # 正在路上的 AI 翻译请求数
    threaded = False  # start() 之后为 True（测试里直接调 step 时是同步的）

    def _tr_flight(self, items, todo):
        try:
            self.translate(items, todo)
        except Exception as e:  # noqa: BLE001  和 _loop 一样：记下来，过一会儿再试
            if "timeout" in type(e).__name__.lower() or "timed out" in str(e):
                self.errors["tr"] = f"一句翻译超过 {TR_TIMEOUT:.0f} 秒，先跳过"  # 偶尔慢一次不用整条线歇着
                self._show()
            else:
                self._fail("tr", e)
        finally:
            with self.tr_lock:
                self.tr_flying.difference_update(x["k"] for x in todo)
                self._flights -= 1
            self.wakes["tr"].set()

    def _cached(self, lang, text):
        return self.cache.get((lang, text))

    def translate(self, items, todo):
        lang = self.conf["tr"]
        got = {}
        ask = []
        for x in todo:  # 一样的原文不再请求（比如第二遍和第一遍写法一样）
            hit = self._cached(lang, x["text"])
            if hit is None:
                ask.append(x)
            else:
                got[x["k"]] = hit
        snap = {x["k"]: x["text"] for x in todo}  # 请求期间原文可能被改正原文的请求换掉，换掉的不用这次的译文
        if ask and self.conf["tr_engine"] == "ai":
            text = "".join(x["text"] for x in ask)
            i = items.index(ask[0]) if ask[0] in items else len(items)
            before = [{"text": x["text"], "tr": x.get("tr", "")} for x in items[max(0, i - TR_BEFORE):i]]
            terms = [t for t in self.s.terms if t in text][:20]
            chat = self._chat("tr")
            user = tr_user(terms, before, ask)
            reply = self._timed("tr", lambda: chat.text(TR_FAST.format(lang=TR_LANGS[lang]), user))
            got.update(tr_parse(reply, [x["k"] for x in ask]))
            tent = [x for x in ask if x.get("st") == "tent"]
            if tent and not self.ending.is_set() and not self.src_busy:
                self.src_busy = True
                args = (lang, terms, before, tent)
                if self.threaded:
                    threading.Thread(target=self._src_fix, args=args, daemon=True).start()
                else:
                    self._src_fix(*args)
        elif ask:
            if self.mt is None:
                self.mt = self.make_mt(self.conf["tr_engine"])
            wait = self.mt_last + MT_GAP - time.time()  # 两次请求至少隔开一点，免得被限流
            if wait > 0:
                time.sleep(wait)
            srcs = [x["text"] for x in ask]
            try:
                out = self._timed("tr", lambda: self.mt.lines(srcs, lang))
            finally:
                self.mt_last = time.time()
            got.update({x["k"]: str(t).strip() for x, t in zip(ask, out)})
        for x in todo:
            if x["text"] != snap[x["k"]]:
                continue
            tr = got.get(x["k"])
            if tr is None or bad_tr(x["text"], tr):
                x["tr_try"] = x.get("tr_try", 0) + 1
                if tr is None and x["tr_try"] < 2:
                    continue  # 漏了的下一轮再翻一次
                tr = ""
            if plain(tr) == plain(x["text"]):
                tr = ""  # 本来就是目标语言，不重复显示
            if len(self.cache) > 2000:
                self.cache.clear()
            self.cache[(lang, x["text"])] = tr
            x.update(tr=tr, tr_src=x["text"], tr_lang=lang, tr_try=0)
            x.pop("tr_tmp", None)
        self.s.bump()

    def _src_fix(self, lang, terms, before, lines):
        """改正暂定段的原文（悬浮窗上的原文也跟着变准）：和译文请求并行，改了的连同新译文一起换上。
        改动太大的不采用（accept_fix），原来的识别结果留在 asr。出错只记一下，不让翻译线歇着。"""
        snap = {x["k"]: x["text"] for x in lines}
        try:
            payload = {"terms": terms, "before": before, "lines": [{"k": x["k"], "text": x["text"]} for x in lines]}
            reply = self._chat("tr").ask(TR_SYS.format(lang=TR_LANGS[lang]), payload)[0]
            by_k = {x["k"]: x for x in lines}
            for it in [it for it in reply.get("items") or [] if isinstance(it, dict)]:
                x, src = by_k.get(it.get("k")), str(it.get("src") or "").strip()
                if x is None or x["text"] != snap[x["k"]] or x.get("st") != "tent" or not accept_fix(x["text"], src):
                    continue
                x.update(asr=x.get("asr") or x["text"], text=src, ai="fix", why="翻译时按上下文改")
                tr = str(it.get("tr") or "").strip()
                if tr and not bad_tr(src, tr) and plain(tr) != plain(src):
                    self.cache[(lang, src)] = tr
                    x.update(tr=tr, tr_src=src, tr_lang=lang, tr_try=0)
                    x.pop("tr_tmp", None)
            self.s.bump()
        except Exception as e:  # noqa: BLE001
            self.errors["tr"] = "改正原文：" + (str(e).splitlines()[0][:80] if str(e) else type(e).__name__)
            self._show()
        finally:
            self.src_busy = False
            self.wakes["tr"].set()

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
        items = self.s.state["items"]
        new = [x for x in items if x["a"] >= self.sum_upto - 0.01]
        span = sum(x["b"] - x["a"] for x in new)
        first = self.s.state["summary"] is None
        if new and (span >= (SUM_FIRST if first else SUM_SEC) or (ending and span > 0)):
            self.summarize(items)
            return True
        return False

    def summarize(self, items):
        """每次按整份文字稿重写纪要（一点点往上补，小模型会越补越乱、把前面的顶掉）；
        文字稿太长时只给最近一段，连同上一版纪要，让它在上一版上补充。"""
        lang = TR_LANGS.get(self.conf["tr"], "简体中文")
        rows = [f"[{_mmss(x['a'])}] {x['text']}" for x in items]
        prev = ""
        if sum(len(r) + 1 for r in rows) > SUM_CHARS:
            keep, n = [], 0
            for r in reversed(rows):
                n += len(r) + 1
                if n > SUM_CHARS:
                    break
                keep.append(r)
            rows = keep[::-1]
            prev = (self.s.state["summary"] or {}).get("md", "")
        old = self.s.state["summary"] or {}
        text = "\n".join(rows)
        payload = {"terms": [t for t in self.s.terms if t in text][:40], "previous": prev, "transcript": text}
        if prev:
            payload["previous_map"] = old.get("map") or ""
        reply = self._ask("sum", SUM_SYS.format(lang=lang), payload)
        md = check_md(reply)
        if md is None:
            raise ValueError("回复格式不对，过一会儿再试")
        upto = items[-1]["b"]
        self.sum_upto = upto
        # 导图这一版不合格时沿用上一版，不让导图忽有忽无
        self.s.state["summary"] = {"md": md, "map": check_map(reply) or old.get("map"), "upto": upto}
        self.s.state["srev"] += 1
