"""实时转写的 AI 层（issue #8）：实时翻译、定稿修正和翻译、会议纪要。

三条线各跑一个线程（互不等待：纪要一次要十几秒，不能挡住翻译），网络出错只记一条提示，过一会儿再试，
不影响转写和保存。用哪个服务都是 core/engines.py 的编号（设置页「API 接口」里加的接口 api:<id>、免费大模型
free:<服务商>、免费翻译接口 google / microsoft / baidu）。

成本（2026-12-02 改）：以前 AI 翻译每个暂定段、每版草稿（1.5 秒一版）、每次重新识别和定稿、每次修正都各发一次请求，
另外每批暂定段还要单独发一次改原文的请求；每次都带提示词和前 8 句，10 分钟八九百次请求，DeepSeek 约 2 元。
用户的目标是每 5000 字的转写加翻译加校对总共 1 元左右，所以分成快、准两层：
- 快（tr 线，fast）：暂定段和草稿的译文，给悬浮窗看。默认用免费的谷歌 / 微软 / 百度或免费大模型；
  选了付费接口时不翻草稿。不再单独发改原文的请求。
- 准（fix 线，acc）：一句定下来后，等下一句也定下来（或等了 FIX_NEXT 秒、或结束时）交给 AI，一个请求同时改正原文
  （开了修正时）和翻译，替换快的那层的译文。请求里不变的部分放前面（提示词、词库、已经定好的上文，上文只往后加），
  DeepSeek 按前缀命中缓存，命中部分只收约五十分之一的钱。
- 纪要（sum 线）：先攒 SUM_FIRST 秒出第一版，之后每 SUM_SEC 秒按整份文字稿重写一份多层级 Markdown 大纲
  （标题、带时间的话题、要点和细节、决定、待办）；同一次请求里另写一份思维导图（map）：按概念而不是按时间组织，
  中心主题 → 核心对象和问题 → 原因、方案、分歧、例子等关键词，不照搬大纲（2026-12-01 用户反馈）。界面用 markmap 画导图。
  文字稿放在上一版纪要前面（文字稿只往后加，能命中缓存）。免费小模型写的纪要太潦草（2026-11-30 用户实测）。

每次请求的 token 记在 meter（core/usage.py），结束时存进任务的 usage。复制给 Agent 等不及实时，不支持。
"""
import difflib
import re
import threading
import time

from . import deepseek, engines, store, translate, usage

FREE_LLM = translate.FREE_LLM  # 免费大模型：和翻译用同一组，2026-11-29 实测这两个格式最稳
# tr 目标语言（空表示不翻译）；fast 快的那层用什么；acc 定稿的修正和翻译用哪个 AI（空表示不做）；
# sum_eng 纪要用哪个 AI（空跟 acc）
CONF = {"fix": False, "summary": False, "tr": "", "fast": "google", "acc": "", "sum_eng": "", "tone": "auto"}
# 译文语气（实时页「译文语气」）。只写“按场合定”时 AI 几乎都译成中性的书面腔（2026-12-03 用户实测 VTuber 直播），
# 所以每种语气给具体做法和例子
TONES = {
    "auto": ("自动", "语气按 info 说的场合定：学术、讲座、会议用严肃准确的书面语；直播、闲聊用口语，贴合主播或角色的人设（可爱、俏皮、毒舌……），不要书面腔。"),
    "formal": ("严肃准确", "语气严肃、准确、简洁，书面一些，术语译准，不加语气词，不加感叹号。"),
    "casual": ("自然口语", "像朋友聊天一样口语、自然，可以用「吧、呢、啊、嘛」，不要书面腔，不要翻译腔。"),
    "cute": ("可爱俏皮", "贴合主播、角色的人设：活泼可爱、俏皮，多用「啦、呀、嘛、哦、诶、呜」这类语气词和「超、巨、好」这类口语，"
             "保留口头禅、撒娇、吐槽的味道，该用感叹号、波浪号就用（例：「マジ可愛い」→「真的超可爱！」，"
             "「めあごめん」→「めあ对不起啦～」，「なんなのよーって」→「“搞什么嘛～”这样」）。不要书面腔。"),
}


def tone_text(key):
    return TONES.get(key, TONES["auto"])[1]
TR_LANGS = {"zh": "简体中文", "ja": "日语", "en": "英语"}
BAIDU_KEY = engines.BAIDU_KEY

# 定稿：一句定下来（进了悬浮窗）以后，等下一句也定下来，就结合上下文改上一句、给准的译文（2026-12-02 用户实测：
# 以前攒够 20 秒才交一批，改完早滚出悬浮窗了）。最新一句等了 FIX_NEXT 秒还没有下一句，也交。
# 请求同时只有一个，上一个没回来时新定下来的几句攒着下次一起交。
FIX_NEXT = 6.0
FIX_MAX = 20  # 一次最多这么多句
# 回头改：定稿请求附上最近已经定好的几句（recent），后文说明了前面一个词的意思时（2026-12-02 实测：
# 先说「かけます」被改成「描けます」，几十秒后才「もしもし」；「ピア」二十秒后才说「ペアになってた」），可以把那几句也改了。
REF_WAIT = 5.0  # 云端识别加本机对照时，定稿线最多等本机的写法这么多秒（等不到就先交）
RECHECK_N = 8
RECHECK_SEC = 90.0
CTX_MAX = 6000  # 定稿请求带的上文超过这么多字时，只留最近 CTX_KEEP 字（换一次前缀，之后又能命中缓存）
CTX_KEEP = 2500
CTX_BLOCK = 8  # 上文每凑满这么多句才并进不变的部分（换一次缓存前缀），见 fin_parts
TR_MAX_AI = 6  # AI 翻译一次最多几句（越少越快，积压时先翻最新的）
TR_MAX_MT = 40  # 翻译接口一次最多几句
TR_MAX_END = 20  # 结束时补翻，一次最多几句
# 结束时一批 20 句，AI 要十几到几十秒：沿用实时的 12 秒超时，2026-12-01 一场 10 分钟直播结束时第一批就超时，
# 整条翻译线退出，130 条里 80 条留着按字数临时分过来的译文（错位一两行）进了任务
TR_END_TIMEOUT = 60.0
CAP_SHOW = 4  # 悬浮窗字幕流最近几条优先翻
# AI 翻译最多同时几个请求：一个一个排队时，新说完的一句要等上一句的请求回来，偶尔一个请求慢到十几秒，
# 后面的全被堵住（2026-12-01 重放实测译文在一句说完后中位 5.8 秒才出来）。
TR_PAR = 2
TR_TIMEOUT = 12.0  # AI 翻译一个请求最多等几秒，超时放弃、下一轮再翻（慢到这个份上，字幕早已滚走）
FIN_TIMEOUT = 60.0  # 定稿请求一批二十句，要十几秒
MT_GAP = 1.0  # 翻译接口两次请求至少隔这么久
BACKOFF = (30.0, 300.0)  # 被限流（429）后先歇 30 秒，再犯就翻倍，最多 5 分钟
SUM_FIRST = 30.0  # 第一版纪要攒这么多秒就出
SUM_SEC = 60.0  # 之后每多这么多秒的新内容重写一次。以前 120 秒，2026-12-03 用户嫌太久；30 秒时 GPT-6 Luna 一小时估计约 9 毛
# （花费大头是每次重写的输出，缓存省不了），用户定的是降不到 5 毛以下就用 1 分钟
SUM_BLOCK = 20  # 文字稿每凑满这么多行，前面的部分作为不变的消息单独发（OpenAI 新模型只在消息边界命中缓存，见 fin_parts）
SUM_CHARS = 12000  # 文字稿超过这么多字时只给最近一段，连同上一版纪要
SUM_MD_MAX = 8000  # 纪要最长多少字
# 让 AI 把纪要控制在这么多字以内：90 分钟的讲座照样写得下，回复不会长到被截断；被截断时压到 SUM_TIGHT 字再要一次
SUM_BUDGET = 2500
SUM_TIGHT = 1500
MAP_MAX = 4000  # 导图最长多少字
RETRY_AFTER = {"tr": 5.0, "fix": 20.0, "sum": 20.0}  # 请求失败后隔这么久再试
LANE_NAME = {"tr": "翻译", "fix": "定稿", "sum": "纪要"}
BEFORE = 2  # 只修正不翻译时带上前面几句作上下文
TR_BEFORE = 8  # 快的那层用 AI 翻译时带前面几句的原文和译文
TERMS_FIX = 60  # 最多带多少个词库词
INFO_MAX = 600  # 背景信息最多给几个字

_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)


def _old_eid(cfg, v, provider):
    """旧设置里的 llm / proof 换成 engines 编号。"""
    if v == "llm":
        return "free:" + (provider if provider in FREE_LLM else "siliconflow")
    if v == "proof":
        pe = cfg.get("proof_engine") or ""
        if pe.startswith(("api:", "free:")):
            return pe
        return "api:" + cfg["apis"][0]["id"] if cfg.get("apis") else ""
    return ""


def conf(cfg):
    """实时 AI 的设置；还是旧格式（engine / tr_engine / tr_ai / sum_engine）时换成新的：快的那层不再用付费接口。"""
    saved = dict((cfg.get("live") or {}).get("ai") or {})
    if saved and "fast" not in saved and ("engine" in saved or "tr_engine" in saved):
        prov = saved.get("provider")
        eng = _old_eid(cfg, saved.get("engine") or "llm", prov)
        te = saved.get("tr_engine") or "google"
        tr_ai = _old_eid(cfg, saved.get("tr_ai"), prov) or eng
        saved = {"fix": saved.get("fix", False), "summary": saved.get("summary", False), "tr": saved.get("tr", ""),
                 "fast": te if te in engines.MT else "free:" + (prov if prov in FREE_LLM else "siliconflow"),
                 "acc": tr_ai if te == "ai" else (eng if saved.get("fix") else ""),
                 "sum_eng": _old_eid(cfg, saved.get("sum_engine"), prov) or eng}
    return CONF | {k: v for k, v in saved.items() if k in CONF}


def plain(text):
    return _PUNCT.sub("", text or "")


def make_chat(cfg, eid):
    """按 engines 编号建接口连接；缺东西时抛 RuntimeError，写明怎么补。"""
    if not eid:
        raise RuntimeError("还没有选用哪个 AI")
    # 不再统一压到 4096：带思考的模型思考也算输出，纪要一次就要五千多个 token，4096 必然截断（2026-12-02 讲座实测，
    # 结束时那版纪要因此丢了）。免费模型的 4096 上限由 engines.make_chat 设。
    return engines.make_chat(cfg, eid, 60)


# ---------- 翻译接口 ----------

class MT:
    """把 translate.Google / Microsoft / Baidu 包成实时用的样子：源语言自动识别（中日混说），行数对不上时
    谷歌一行一行重翻、百度当作这批没翻（下一轮再试）。微软按句子数组回来，不会对不上。"""

    def __init__(self, client):
        self.client = client

    def lines(self, texts, tgt):
        out = self.client.lines(texts, "auto", tgt)
        if len(out) == len(texts):
            return out
        if isinstance(self.client, translate.Google):
            return [self.client.request(t, "auto", tgt) for t in texts]
        return ["" for _ in texts]


def make_mt(eid):
    return MT(engines.make_mt(eid))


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
        x.update(tr=sep.join(ps), tr_src=None, tr_lang=lang, tr_tmp=True, tr_by=done[0].get("tr_by"))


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


def key_of(it):
    """回复里条目的编号：有的模型（qwen-flash）把编号写成字符串 "1"，按数字认（2026-12-02 实测因此一句定稿都没对上）。"""
    k = it.get("k") if isinstance(it, dict) else None
    try:
        return int(str(k).strip())
    except (TypeError, ValueError):
        return None


def _mmss(t):
    t = int(t or 0)
    return f"{t // 60:02d}:{t % 60:02d}"


# 提示词尽量短：免费小模型输入越长越慢；修正只要求输出改了的句子
FIX_SYS = """给实时语音识别（Qwen3-ASR，中文/日语/混说）的字幕改错。
输入：info 背景信息（谁的直播、标题、出场的人，用来推断专有名词）；terms 词库（专有名词以它为准）；before 前文（不输出）；lines 要检查的句子；first_pass 同段第一遍识别（和 lines 不同处常是错处）；other 另一个识别模型对同一段的写法（两份不同处挑说得通的）。
只改有把握的识别错误：同音近音字、专有名词、明显漏字多字、日语汉字假名写错。不润色、不改语气词、不改标点、不合并拆分。没把握就不改。
假名写的词不要随手换成汉字：同音多义的（かける＝電話を掛ける / 描ける / 書ける / 賭ける，とる，きく……）
  上下文看不出是哪个意思就保持假名，改错了比不改更糟（2026-12-02 实测把打电话的「かけます」改成了「描けます」）。
  说不通的片假名多半是外来语、网络用语听错了，按读音找话题里说得通的词（例：讲换头像时的「ピア」是「ペア」，情头）。
只回复 JSON：{"items": [{"k": 编号, "text": "改后整句", "reason": "很短的原因"}]}，只列改了的，没有就 {"items": []}。"""

# 定稿的修正和翻译一次做完（2026-12-02 起取代单独的修正请求、改原文请求和定稿重翻）。
# 2026-12-01 和一个转播间的同传字幕对比后定下的要求：语音识别常把游戏名、店名写成乱七八糟的片假名，
# 要让 AI 结合上文推断原意、用中文圈通行的译名；半句只译半句，不然 AI 会把下一句的意思挪上来，译文和原文错一行。
# 输入是纯文本，不变的部分在前：词库、上文（只往后加）；每批变的 first_pass 和 lines 在最后，前面的部分能命中缓存。
FIN_SYS = """你是直播、会议字幕的校对兼翻译。字幕来自语音识别（中文 / 日语 / 中日混说），常有同音错字、专有名词写错。
输入是纯文本，分几段：
- info：背景信息（谁的直播或会议、标题、出场的人等），用来推断话题和专有名词，不要输出。
- terms：词库，专有名词以它为准。
- context：前面已经定好的字幕（「原文 => 译文」），只用来理解话题和专有名词，不要输出。
- first_pass：同一段话第一遍识别的写法，和 lines 不同的地方多半是识别错处。
- other：另一个识别模型（本机 Qwen3-ASR）对同一段话的写法，每行「编号,编号…|写法」。两份写法不同的地方多半有一份听错了：
  按读音、上下文和词库挑说得通的那份；都说不通时按读音推断。两份一致的地方一般是对的，不要改。
- recent：最近已经定好的几句，每行「编号|原文 => 译文」。看了后面的句子才明白的地方（某个词其实是另一个意思、
  专有名词后来说清楚了），可以在 items 里给出那句的编号和改好的内容；没问题的不要列。
- lines：要处理的句子，每行「编号|原文」。
{fix}- tr：把{tr_of}译成{lang}。游戏名、作品名、店名、人名用通行的译名，词库里有的按词库；口语、简洁，像字幕；
  每句只译它自己的内容，是半句就译成半句，不要把下一句的意思提前写进来；只有语气词或原文已经是{lang}时写空字符串。
  {tone}
只回复 JSON：{{"items": [{{"k": 编号, {src}"tr": "译文"}}]}}，lines 里每句都要有，recent 里只列要改的。"""
FIN_FIX = """- src：改正后的原文。只改有把握的识别错误：同音近音字、专有名词、明显的漏字多字、日语汉字假名写错；
  结合 info、context 和后面的句子推断原意。不润色、不改口语和语气词、不改标点、不合并拆分句子；没把握就照抄原文。
  假名写的词不要随手换成汉字：同音多义的（かける＝電話を掛ける / 描ける / 書ける / 賭ける，とる，きく……）
  上下文看不出是哪个意思就保持假名，改错了比不改更糟（2026-12-02 实测把打电话的「かけます」改成了「描けます」）。
  说不通的片假名多半是外来语、网络用语听错了，按读音找话题里说得通的词（例：讲换头像时的「ピア」是「ペア」，情头）。
"""


def fin_parts(terms, ctx, first_pass, lines, info="", recent=(), other=()):
    """定稿请求的输入拆成 (不变的部分, 变的部分)，两段首尾相接就是 fin_user。
    不变的部分是背景信息、词库和上文里凑满 CTX_BLOCK 句的那几块，变的部分从上文剩下的几句接着写。
    OpenAI 的新模型（GPT-5.6 以后）只在消息的边界上找缓存：上文每次多一句，整条消息的结尾就变了，一次都命中不了
    （2026-12-03 实测 GPT-6.1 Terra 定稿 62 次请求命中 0）。所以不变的部分单独作为一条 system 消息
    （Chat.ask_text 的 stable），凑满一块才变一次。"""
    head = ["info：" + info] if info else []
    if terms:
        head.append("terms：" + "、".join(terms))
    n = len(ctx) // CTX_BLOCK * CTX_BLOCK
    head.append("context：")
    head += ctx[:n]
    out = list(ctx[n:])
    if first_pass:
        out.append("first_pass：")
        out += first_pass
    if other:
        out.append("other：")
        out += other
    if recent:
        out.append("recent：")
        out += [f"{x['k']}|{x['text']} => {x.get('tr', '')}" for x in recent]
    out.append("lines：")
    out += [f"{x['k']}|{x['text']}" for x in lines]
    return "\n".join(head), "\n".join(out)


def fin_user(*a, **kw):
    """定稿请求的完整输入：不变的在前（背景信息、词库、上文），变的在后。"""
    return "\n".join(fin_parts(*a, **kw))


# 实时翻译走这个：只要译文、纯文本一行一句。同一句 DeepSeek 中位 1.26 秒，上面那种 JSON 带原文的 1.95 秒
# （2026-12-01 各 36 次实测）。快的那层用 AI 时走这个；改原文交给定稿线（FIN_SYS）。
TR_FAST = """你是直播同传字幕员，把语音识别结果实时译成{lang}字幕。
info 是背景信息（谁的直播、标题、出场的人），before 是前面几句（原文 => 已给出的译文），lines 是刚识别出的句子（可能只是半句），每行开头是编号。
- 识别常有同音错字、专有名词写错：结合前文推断原意；游戏名、作品名、店名、人名用通行的译名，terms 里有的按 terms。
- 译文口语、自然、简洁，像人工校对过的字幕，标点完整；半句就译半句，不要提前写下一句的意思，也不要重复前文已译的内容。
- {tone}
每句输出一行「编号|译文」，不要别的文字；只有语气词、或原文已经是{lang}时，竖线后面留空。"""
_TR_LINE = re.compile(r"^\s*(\d+)\s*[|｜]\s?(.*)$")


def tr_user(terms, before, lines, info=""):
    """TR_FAST 的输入：纯文本，比 JSON 短。背景信息放最前面，不变，能命中缓存。"""
    out = ["info：" + info] if info else []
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


SUM_SYS = """你在给一场正在进行的会议（或直播、课程、讲座、访谈）写实时纪要，用{lang}写，给正在听的人随时回顾用。
输入：
- info 是用户给的背景信息（谁的直播或会议、标题、出场的人等），用来认出话题和专有名词；
- transcript 是语音识别的文字稿（每行开头 [分:秒]；文字稿长时前面一大段在第二条 system 消息里，user 里的 transcript 接着往下）。会有同音错字：遇到说不通的词，先按读音推断原词
  （例：讲天气反常却写成「以上気象」，按读音和上下文应为「異常気象」）；推断不出就不写这一点，
  不要按字面硬解释，也不要写成另一件说得通的事。terms 是词库，写法以它为准。
- names 是前几版定下的人名、地名、术语的写法（原文 → 写法），照用，不要换译名；
- previous 是上一版纪要的标题、最后一个话题和结尾（为空就从头写）；transcript 从最后一个话题开始：接着写最后一个话题（可以补充、修改它的要点和结尾，不要删掉已有的内容），再写之后的新话题；
- frozen 是更早的话题（文字稿里已经不给了），程序会原样放在你写的话题前面：不要再写这些话题，只写 previous 和 transcript
  里的话题；但一级标题和结尾要概括整场，包括 frozen。
写成多层级的 Markdown 大纲：
# 一句话标题（概括这场在讲什么）
## 话题标题 [分:秒]（按时间顺序，话题的开始时间照抄文字稿里的时间）
- 要点：一句完整的话，写具体内容：谁、说了什么、数字、理由、结论
  - 细节或例子（需要时再分一层，最多三层）
结尾按场合二选一：
- 会议、讨论：最后两节是“## 决定”和“## 待办”（待办写清谁、做什么、什么时候），只写真有的，没有就整节省略；
- 课程、讲座、演讲、直播：最后一节是“## 结论”，1–3 条，写讲者的核心主张或这一段的落点；还没讲到结论就先省略。
要求：按意思归纳，不要逐句复述；同一件事只写一次；话题 3–10 个，每个 2–6 条要点；不确定的识别内容不要编造。
讲者自己的观点和他介绍的别人的观点分开写清楚。只写内容，不写关于文字稿本身的说明（如“文字稿未展开”“转录不完整”）；
外语词翻成{lang}，不要照搬原文的汉字词（如「勉強」写成“学习”，「大丈夫」写成“没问题”）。
篇幅：大纲全文不超过 {budget} 字；内容多时把早期的话题压缩成一两条要点，不要整节删掉。

另写一份思维导图 map。它不是大纲换个样子：大纲按时间记“说了什么”，导图按概念理清“这些东西之间是什么关系”，帮人一眼看懂整体结构。
- 第一行 “# 中心主题”：整场围绕的核心问题或核心主张，2–12 个字（如“该不该涨价”“远程办公利大于弊”），不要只写一个人名或泛泛的名词。
- 一级分支（“- ”）3–7 个：按概念分，比如核心对象（人、项目、产品、作品）、要解决的问题、各方观点、方案、影响、结论；
  不按时间先后、不照抄大纲的话题标题；不同时间说到的同一件事归到同一分支下。已经讲出结论时，要有一支写结论。
- 下面每层缩进两个空格，用层级表示关系：组成部分、原因 → 结果（结果挂在原因下面）、问题 → 方案、谁持什么观点、关键数字和例子。
  对比的两边（甲方案 / 乙方案、A 国 / B 国）放在同一个父节点下。可以用“原因”“方案”“分歧”“例子”“待定”这样的短词做中间节点。
- 每个节点是关键词或短语，一般不超过 12 个字，不写完整句子，不带时间；2–4 层，每个节点下 2–6 个。
  叶子节点要带信息，不要只列名词（不要“过去 / 现在 / 未来”这种）。
- previous_map 是上一版导图：沿用它的中心主题和一级分支，新内容优先挂到已有分支下；只有原来的分法明显不合适时才改，
  免得听的人每看一次结构都在变。previous_map 为空就从头画。

另给 names：这场里出现的人名、地名、作品名、术语和你用的写法，{{"原文": "写法"}}，包括 names 里原有的，最多 40 个。

只回复 JSON：{{"md": "Markdown 大纲", "map": "导图 Markdown", "names": {{"原文": "写法"}}}}"""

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


_TOPIC = re.compile(r"^##\s.*\[(\d+):(\d{2})\]")


def md_parts(md):
    """把大纲拆成 (开头, [(话题开始秒数, 整节文字)], 结尾)：开头是 # 标题那几行，话题是带 [分:秒] 的 ## 节，
    第一个话题之后不带时间的 ## 节（决定、待办、结论）连同后面的都算结尾。"""
    head, topics, tail, cur = [], [], [], None
    for ln in (md or "").splitlines():
        m = _TOPIC.match(ln)
        if m and not tail:
            cur = [int(m[1]) * 60 + int(m[2]), [ln]]
            topics.append(cur)
        elif ln.startswith("## ") and (topics or tail):
            tail.append(ln)
            cur = None
        elif tail:
            tail.append(ln)
        elif cur:
            cur[1].append(ln)
        else:
            head.append(ln)
    return "\n".join(head).strip(), [(t, "\n".join(x).strip()) for t, x in topics], "\n".join(tail).strip()


def freeze(prev, start):
    """文字稿只给 start 秒之后时，上一版纪要里开始得更早的话题定稿：返回 (定稿的话题, 交给 AI 接着写的上一版)。
    最后一个早于 start 的话题可能还没讲完，留给 AI；以前定稿的话题原样在里面（start 只会往后走）。"""
    head, topics, tail = md_parts(prev)
    old = [x for x in topics if x[0] < start][:-1]
    rest = topics[len(old):]
    return old, "\n\n".join(x for x in [head] + [b for _, b in rest] + [tail] if x)


def join_frozen(md, frozen, limit=None):
    """把定稿的话题放回 AI 写的大纲：标题和结尾用 AI 的，AI 又写了一遍的早期话题去掉。
    超过 limit 字时定稿的话题只留标题和前两条要点，还超就只留标题。"""
    if not frozen:
        return md
    limit = limit or SUM_MD_MAX
    head, topics, tail = md_parts(md)
    last = frozen[-1][0]
    topics = [x for x in topics if x[0] > last]

    def build(fr):
        return "\n\n".join(x for x in [head] + fr + [b for _, b in topics] + [tail] if x)

    out = build([b for _, b in frozen])
    if len(out) > limit:
        out = build(["\n".join([ln for ln in b.splitlines() if ln.startswith("- ") or ln.startswith("##")][:3]) for _, b in frozen])
    if len(out) > limit:
        out = build([b.splitlines()[0] for _, b in frozen])
    return out


def check_names(reply):
    """译名表：{原文: 写法}，只留字符串、最多 40 个；不对返回 None（沿用上一版）。"""
    n = reply.get("names") if isinstance(reply, dict) else None
    if not isinstance(n, dict):
        return None
    out = {k.strip(): v.strip() for k, v in n.items() if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()}
    return dict(list(out.items())[:40]) or None


def summary_md(s, title=""):
    """纪要存进任务目录、复制用的 Markdown；没有一级标题时用 title 补上。"""
    md = (s or {}).get("md", "").strip()
    if not md.startswith("# "):
        md = f"# {title or '会议纪要'}\n\n{md}"
    return md + "\n"


class LiveAI:
    """跟着一次实时转写跑的 AI。session 要有 state（items、draft、rev）、terms、bump()。
    翻译（快的那层）、定稿（修正和准的译文）、纪要三条线（tr / fix / sum）各一个线程，互不等待；
    chat_factory(编号)、mt_factory(编号) 用来在测试里换掉接口。"""
    LANES = ("tr", "fix", "sum")

    def __init__(self, session, chat_factory=None, mt_factory=None):
        self.s = session
        cfg = store.load_config()
        self.make = chat_factory or (lambda eid: make_chat(store.load_config(), eid))
        self.make_mt = mt_factory or make_mt
        self.meter = usage.Meter(prices=cfg.get("prices"))
        self.conf = dict(CONF)
        self.chats = {}  # 用途 -> (编号, 连接)：草稿、暂定段、定稿、纪要各一个连接（几个线程同时用，用途也分得清）
        self.mt = None
        self.mt_lock = threading.Lock()
        self.ending = threading.Event()
        self.wakes = {k: threading.Event() for k in self.LANES}
        self.threads = []
        self.by_lane = {}
        self.p1 = {}  # 第二遍替换掉的第一遍写法：{组号: 文字}
        self.alt = {}  # 本机对照（云端识别时本机 Qwen 识别同一段）的写法：{组号: 文字}
        self.ctx = []  # 定稿请求的上文：已经定好的「原文 => 译文」，只往后加
        self.ctx_from = 0
        self.sum_upto = 0.0  # 纪要已经包含到哪一秒
        self.fail_at = {k: 0.0 for k in self.LANES}
        self.errors = {}
        self.busy = set()
        self.cache = {}  # (目标语言, 原文) -> 译文
        self.mt_last = 0.0
        self.backoff = 0.0  # 被限流后这条线要歇多久，0 表示按 RETRY_AFTER
        self.tr_flying = set()  # 正在翻译中的条目编号（AI 翻译并行时不重复请求）
        self.tr_lock = threading.Lock()
        session.state.update(ai={"busy": "", "error": "", "fixed": 0, "calls": 0, "secs": {}, "usage": None}, summary=None, srev=0)

    def wake(self):
        for e in self.wakes.values():
            e.set()

    def info(self):
        """用户在实时页填的背景信息（谁的直播、标题、出场的人），转写中也能改。"""
        return (getattr(self.s, "info", "") or "").strip()[:INFO_MAX]

    def set_conf(self, c):
        old = self.conf
        self.conf = CONF | {k: v for k, v in (c or {}).items() if k in CONF}
        if self.conf["fast"] != old["fast"]:
            self.mt = None
        self.errors.clear()
        self._show()
        self.fail_at = {k: 0.0 for k in self.LANES}
        self.wake()

    def on(self):
        c = self.conf
        return bool(c["fix"] or c["summary"] or c["tr"] in TR_LANGS)

    # 快的那层是免费翻译接口、免费大模型还是付费接口
    def fast_kind(self):
        f = self.conf["fast"]
        return "mt" if f in engines.MT else "free" if f.startswith("free:") else "api" if f.startswith("api:") else ""

    def acc_on(self):
        """定稿线要不要跑：选了 AI，并且开了修正或翻译。"""
        c = self.conf
        return bool(c["acc"]) and (c["fix"] or c["tr"] in TR_LANGS)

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
                waiting = lane == "tr" and (self.tr_flying or (fixer and fixer.is_alive()))
                if not waiting:
                    return
                time.sleep(0.1)  # 结束时定稿线还在修正、翻译，等它做完，剩下没翻好的再补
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
            self._usage()
        ai = self.s.state["ai"]
        ai["secs"] = dict(ai["secs"], **{lane: round(time.time() - t0, 1)})
        ai["calls"] += 1
        if lane == "tr":
            self.backoff = 0.0
        if self.errors.pop(lane, None) is not None:
            self._show()
        return out

    def _usage(self):
        if self.meter.rows:
            self.s.state["ai"]["usage"] = self.meter.summary()["total"]

    def eid(self, purpose):
        """这个用途用哪个服务：草稿和暂定段走 fast，定稿走 acc，纪要走 sum_eng（空跟 acc，再空跟 fast）。"""
        c = self.conf
        if purpose in ("tr", "draft"):
            return c["fast"]
        if purpose in ("final", "fix"):
            return c["acc"]
        return c["sum_eng"] or c["acc"] or (c["fast"] if c["fast"] not in engines.MT else "")

    def tr_by(self, purpose="tr"):
        """译文是哪种方式翻的，存任务时按翻译分支的 tr_by 记（ai / llm / google / microsoft / baidu）。"""
        e = self.eid(purpose)
        return e if e in engines.MT else "llm" if e.startswith("free:") else "ai"

    def _chat(self, purpose):
        eid = self.eid(purpose)
        if purpose not in self.chats or self.chats[purpose][0] != eid:
            self.chats[purpose] = (eid, usage.attach(self.make(eid), self.meter, purpose))
            c = self.chats[purpose][1]
            if hasattr(c, "cache_key"):
                c.cache_key = f"captionjury-live-{purpose}-{id(self):x}"  # 这一段实时转写里同一条线共用缓存
            if purpose != "sum" and hasattr(c, "think") and not getattr(c, "think_fixed", False):
                self.chats[purpose][1].think = "off"  # 译文和定稿要快，不要思考；纪要不急，用默认的 low
        chat = self.chats[purpose][1]
        if getattr(chat, "client", None) is not None:
            if purpose in ("tr", "draft"):
                chat.client.timeout = TR_END_TIMEOUT if self.ending.is_set() else TR_TIMEOUT
            elif purpose in ("final", "fix"):
                chat.client.timeout = FIN_TIMEOUT
        return chat

    def _ask(self, purpose, lane, system, payload, stable=""):
        chat = self._chat(purpose)
        if stable:
            return self._timed(lane, lambda: chat.ask(system, payload, stable=stable)[0])
        return self._timed(lane, lambda: chat.ask(system, payload)[0])

    def step(self, ending=False):
        """三条线各走一步（测试用；平时各在各的线程里跑），做了任何一件就返回 True。"""
        did = False
        for lane in self.LANES:
            did = getattr(self, "step_" + lane)(ending) or did
        return did

    # ---------- 翻译（快的那层） ----------
    def _need_tr(self, x):
        return (x.get("tr_src") != x["text"] or x.get("tr_lang") != self.conf["tr"]) and x.get("tr_try", 0) < 2

    def _need_now(self, x):
        """转写中快的那层要马上翻的：暂定段（悬浮窗显示的就是它们），以及一点译文都没有的。
        定稿由定稿线翻（准的那层）；没开定稿线、快的那层又是免费的时候，定稿和改过字的句子转写中就重翻
        （按字数分过来的译文常错位一两行，2026-12-01 用户实测）。付费接口留到结束时再补，省钱。"""
        if not self._need_tr(x):
            return False
        if x.get("st") == "tent":  # 暂定段只翻定下来的（进了悬浮窗的），还在变长的不翻
            return bool(x.get("ov"))
        if not x.get("tr") or x.get("tr_lang") != self.conf["tr"]:
            return True
        return not self.acc_on() and self.fast_kind() in ("mt", "free")

    def step_tr(self, ending=False):
        c = self.conf
        if c["tr"] not in TR_LANGS or not c["fast"] or self._cool("tr", ending):
            return False
        items = self.s.state["items"]
        ai = self.fast_kind() != "mt"
        if ending:
            # 定稿线做完以后还没翻好的（定稿线出错、没开定稿线）用快的那层补
            todo = [x for x in items if self._need_tr(x) and x["k"] not in self.tr_flying][:TR_MAX_END]
        else:
            # 悬浮窗的字幕流优先（暂定段被第二遍换掉后还留在那里），再翻文字稿里缺译文的，积压时先翻最新的
            cap = [x for x in self.s.state.get("cap", [])[-CAP_SHOW:] if self._need_tr(x)]
            todo = cap or [x for x in items if self._need_now(x)][-(TR_MAX_AI if ai else TR_MAX_MT):]
        if self.threaded and not ending:  # 线程里跑时并行：新说完的一句不用等上一句的请求回来（结束时照旧一批批来）
            with self.tr_lock:
                todo = [x for x in todo if x["k"] not in self.tr_flying]
                if not todo:  # 正在说的草稿不翻：译文只给定下来的句子，翻一次，不跟着变（2026-12-02 用户选的）
                    return False
                if len(self.tr_flying) >= TR_PAR * TR_MAX_AI or self._flights >= TR_PAR:
                    return False
                self.tr_flying.update(x["k"] for x in todo)
                self._flights += 1
            threading.Thread(target=self._tr_flight, args=(items, todo), daemon=True).start()
            return True
        if not todo:
            return False
        if ending:  # 结束时一批出错只算这几句试过一次，接着翻下一批（以前整条线直接退出，后面的全没重翻）
            try:
                self.translate(items, todo)
            except Exception as e:  # noqa: BLE001
                for x in todo:
                    x["tr_try"] = x.get("tr_try", 0) + 1
                self._fail("tr", e)
            return True
        self.translate(items, todo)
        return True

    _flights = 0  # 正在路上的翻译请求数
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

    def _mt(self, srcs, lang):
        """调免费翻译接口：两次请求至少隔开一点，免得被限流。"""
        with self.mt_lock:
            if self.mt is None:
                self.mt = self.make_mt(self.conf["fast"])
            wait = self.mt_last + MT_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            try:
                return self._timed("tr", lambda: self.mt.lines(srcs, lang))
            finally:
                self.mt_last = time.time()

    def translate(self, items, todo):
        lang = self.conf["tr"]
        got = {}
        ask = []
        for x in todo:  # 一样的原文不再请求（比如第二遍和第一遍写法一样）
            hit = self.cache.get((lang, x["text"]))
            if hit is None:
                ask.append(x)
            else:
                got[x["k"]] = hit
        snap = {x["k"]: x["text"] for x in todo}  # 请求期间原文可能被定稿线改掉，改掉的不用这次的译文
        if ask and self.fast_kind() != "mt":
            text = "".join(x["text"] for x in ask)
            i = items.index(ask[0]) if ask[0] in items else len(items)
            before = [{"text": x["text"], "tr": x.get("tr", "")} for x in items[max(0, i - TR_BEFORE):i]]
            terms = [t for t in self.s.terms if t in text][:20]
            chat = self._chat("tr")
            user = tr_user(terms, before, ask, self.info())
            reply = self._timed("tr", lambda: chat.text(TR_FAST.format(lang=TR_LANGS[lang], tone=tone_text(self.conf.get("tone"))), user))
            got.update(tr_parse(reply, [x["k"] for x in ask]))
        elif ask:
            out = self._mt([x["text"] for x in ask], lang)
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
            self._set_tr(x, tr, lang, self.tr_by("tr"))
        self.s.bump()

    def _set_tr(self, x, tr, lang, by):
        if plain(tr) == plain(x["text"]):
            tr = ""  # 本来就是目标语言，不重复显示
        if len(self.cache) > 2000:
            self.cache.clear()
        self.cache[(lang, x["text"])] = tr
        x.update(tr=tr, tr_src=x["text"], tr_lang=lang, tr_try=0, tr_by=by)
        x.pop("tr_tmp", None)

    # ---------- 定稿：修正和准的译文 ----------
    def step_fix(self, ending=False):
        if not self.acc_on() or self._cool("fix", ending):
            return False
        # 定下来的句子：进了悬浮窗的（ov；云端的定稿都是），或者没有 ov 标记的定稿（第二遍的结果）
        finals = [x for x in self.s.state["items"] if x.get("ov") or (x.get("st") == "final" and "ov" not in x)]
        todo = [x for x in finals if not x.get("ai_ok")]
        now = self.s.state.get("elapsed") or (finals[-1]["b"] if finals else 0)
        if todo and not ending and todo[-1] is finals[-1] and now - todo[-1]["b"] < FIX_NEXT:
            todo = todo[:-1]  # 最新一句等下一句定下来再一起看（有下文才好改）
        wait = getattr(self.s, "ref_pending", ())
        if wait and not ending:  # 本机对照还没出来的句子等一会儿（最多 REF_WAIT 秒）
            i = next((n for n, x in enumerate(todo) if x.get("g") in wait and now - x["b"] < REF_WAIT), len(todo))
            todo = todo[:i]
        if not todo:
            return False
        todo = todo[:FIX_MAX]
        if self.conf["tr"] in TR_LANGS:
            self.final(finals, todo)
        else:
            self.fix(finals, todo)
        return True

    def _context(self):
        """定稿请求的上文：超过 CTX_MAX 字时一次去掉前面一大截（之后几次请求的前缀又一样了）。"""
        if sum(len(t) + 1 for t in self.ctx[self.ctx_from:]) > CTX_MAX:
            n, i = 0, len(self.ctx)
            while i > self.ctx_from and n + len(self.ctx[i - 1]) + 1 <= CTX_KEEP:
                i -= 1
                n += len(self.ctx[i]) + 1
            self.ctx_from = i
        return self.ctx[self.ctx_from:]

    def final(self, finals, todo):
        """一个请求同时改正原文（开了修正时）和翻译；没回的句子下次再试一次，还没有就算了（留着快的那层的译文）。"""
        lang, fix = self.conf["tr"], self.conf["fix"]
        groups = sorted({x.get("g") for x in todo} - {None})
        system = FIN_SYS.format(fix=FIN_FIX if fix else "", tr_of="改正后的原文" if fix else "原文", lang=TR_LANGS[lang],
                                tone=tone_text(self.conf.get("tone")),
                                src='"src": "改正后的原文", ' if fix else "")
        recent = self._recent(finals, todo)
        stable, user = fin_parts(self.s.terms[:TERMS_FIX], self._context(), [self.p1[g] for g in groups if g in self.p1], todo,
                                 self.info(), recent, self._other(todo))
        chat = self._chat("final")
        reply = self._timed("fix", lambda: chat.ask_text(system, user, stable))
        by_k = {x["k"]: x for x in todo}
        old = {x["k"]: x for x in recent}
        done, changed = set(), 0
        for it in reply.get("items") or []:
            if not isinstance(it, dict):
                continue
            if key_of(it) in old:  # 回头改前面已经定好的句子
                changed += self._revisit(old[key_of(it)], it, fix, lang)
                continue
            if key_of(it) not in by_k:
                continue
            x = by_k[key_of(it)]
            src = str(it.get("src") or "").strip()
            if fix and accept_fix(x["text"], src):
                x.setdefault("asr", x["text"])
                x.update(text=src, why="AI 修正", ai="fix")
                changed += 1
            tr = str(it.get("tr") or "").strip()
            if "tr" in it and not (tr and bad_tr(x["text"], tr)):
                self._set_tr(x, tr, lang, self.tr_by("final"))
            done.add(x["k"])
        for x in todo:
            x["fin_try"] = x.get("fin_try", 0) + 1
            if x["k"] in done or x["fin_try"] >= 2:
                x["ai_ok"] = True
                self.ctx.append(f"{x['text']} => {x.get('tr', '')}" if x.get("tr") else x["text"])
        self.s.state["ai"]["fixed"] += changed
        self.s.bump()

    def _other(self, todo):
        """本机对照的写法，按组给：「这组的编号|写法」；和云端写法（去掉标点）一样的不给，省 token。"""
        out = []
        for g in sorted({x.get("g") for x in todo if x.get("g") in self.alt}):
            xs = [x for x in todo if x.get("g") == g]
            alt = self.alt[g]
            if alt and plain(alt) != plain("".join(x["text"] for x in xs)):
                out.append(",".join(str(x["k"]) for x in xs) + "|" + alt)
        return out

    def _recent(self, finals, todo):
        """最近已经定好的几句（不超过 RECHECK_N 句、RECHECK_SEC 秒），附在定稿请求里，让 AI 看了后文回头改。"""
        i = finals.index(todo[0]) if todo[0] in finals else len(finals)
        a = todo[0]["a"] - RECHECK_SEC
        return [x for x in finals[max(0, i - RECHECK_N):i] if x.get("ai_ok") and x["b"] >= a]

    def _revisit(self, x, it, fix, lang):
        """AI 回头改了一句已经定好的：原文按同样的规则才采用，译文跟着换。返回改没改原文（0 / 1）。"""
        src = str(it.get("src") or "").strip()
        n = 0
        if fix and accept_fix(x["text"], src):
            x.setdefault("asr", x["text"])
            x.update(text=src, why="AI 看了后文回头修正", ai="fix")
            n = 1
        tr = str(it.get("tr") or "").strip()
        if tr and not bad_tr(x["text"], tr):
            self._set_tr(x, tr, lang, self.tr_by("final"))
        x["ai_re"] = True
        return n

    def fix(self, finals, todo):
        """只修正、不翻译时：只要改了的句子。"""
        groups = {x.get("g") for x in todo} - {None}
        i = finals.index(todo[0])
        payload = {"info": self.info(), "terms": self.s.terms[:TERMS_FIX], "before": [x["text"] for x in finals[max(0, i - BEFORE):i]],
                   "lines": [{"k": x["k"], "text": x["text"]} for x in todo],
                   "first_pass": [self.p1[g] for g in sorted(groups) if g in self.p1], "other": self._other(todo)}
        reply = self._ask("fix", "fix", FIX_SYS, payload)
        by_k = {x["k"]: x for x in todo}
        changed = 0
        for it in reply.get("items") or []:
            if not isinstance(it, dict):
                continue
            x = by_k.get(key_of(it))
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

    # ---------- 纪要 ----------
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
        """纪要只写新的：上一版里除了最后一个话题，前面的话题都定稿、由程序原样保留（freeze / join_frozen），
        AI 只拿到最后一个话题开始以后的文字稿，接着写最后一个话题（可以补它的结尾）和之后的新话题，再重写标题、结尾和导图。
        以前每次按整份文字稿把所有话题重写一遍，输出大半是重复的（2026-12-03 用户指出：前面的输出是白花的）；
        早期话题光靠提示词“不要删”也保不住（1:49 的讲座实测到第 8 版时前 29 分钟的话题整节没了）。
        最后一个话题太长时只给最近 SUM_CHARS 字。"""
        lang = TR_LANGS.get(self.conf["tr"], "简体中文")
        old = self.s.state["summary"] or {}
        old_md = old.get("md", "")
        _, topics, _ = md_parts(old_md)
        start = min(topics[-1][0], items[-1]["a"]) if topics else 0  # 最后一个话题从这里开始
        i0 = next((i for i, x in enumerate(items) if x["a"] >= start - 0.01), 0)
        rows = [f"[{_mmss(x['a'])}] {x['text']}" for x in items[i0:]]
        if sum(len(r) + 1 for r in rows) > SUM_CHARS:
            n, k = 0, 0
            for r in reversed(rows):
                n += len(r) + 1
                if n > SUM_CHARS:
                    break
                k += 1
            i0 += -(-(len(rows) - k) // SUM_BLOCK) * SUM_BLOCK  # 从前面去掉整块：起点凑满一块才挪，不变的那段能命中缓存
            i0 = min(i0, len(items) - 1)
            rows = [f"[{_mmss(x['a'])}] {x['text']}" for x in items[i0:]]
        if topics:
            frozen, prev = freeze(old_md, int(max(start, items[i0]["a"])) + 1)
        else:
            frozen, prev = [], old_md
        n = (len(rows) - 1) // SUM_BLOCK * SUM_BLOCK if rows else 0
        stable = "transcript 的前面一段（user 里的 transcript 接着往下）：\n" + "\n".join(rows[:n]) if n else ""
        text = "\n".join(rows[n:])
        # 顺序：词库、文字稿（只往后加）在前，会变的 names、上一版纪要和导图在后，前面的部分能命中缓存。
        # 上一版导图每次都给（以前只在文字稿太长时给）：让它沿用一级分支，不然导图每两分钟换一次结构（2026-12-02 讲座实测）
        payload = {"info": self.info(), "terms": self.s.terms[:40], "transcript": text, "names": old.get("names") or {},
                   "frozen": "\n\n".join(b for _, b in frozen), "previous": prev, "previous_map": old.get("map") or ""}
        try:
            reply = self._ask("sum", "sum", SUM_SYS.format(lang=lang, budget=SUM_BUDGET), payload, stable)
        except deepseek.Truncated:  # 原样重发还是一样长：要求写短一点再要一次
            payload["limit"] = f"上一次回复太长被截断了：这次大纲全文压缩到 {SUM_TIGHT} 字以内，导图只留三层"
            reply = self._ask("sum", "sum", SUM_SYS.format(lang=lang, budget=SUM_TIGHT), payload, stable)
        md = check_md(reply)
        if md is None:
            raise ValueError("回复格式不对，过一会儿再试")
        md = join_frozen(md, frozen)
        upto = items[-1]["b"]
        self.sum_upto = upto
        # 导图这一版不合格时沿用上一版，不让导图忽有忽无
        self.s.state["summary"] = {"md": md, "map": check_map(reply) or old.get("map"), "upto": upto,
                                   "names": check_names(reply) or old.get("names") or {}}
        self.s.state["srev"] += 1
