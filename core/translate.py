"""翻译和双语字幕：把校对好的字幕翻成另一种语言（只做中译日、日译中）。

数据放在每条字幕（job["segments"] 里拆好的条）上：
- tr：这一条对应的那段译文。同一句拆出来的几条（src 相同）的 tr 首尾相连就是整句译文；
  分不开时整句译文挂在第一条上，这句的每条都带 tr_whole=True，其余几条 tr 为空。
- tr_by：翻译方式（ai / agent / google / baidu / keep 原样保留 / user 用户手写）。
- tr_st：ok 已翻译、ask 存疑、keep 已经是目标语言不翻、user 用户改过。
- tr_src：翻译时整句原文的指纹（去掉标点后的文字），原文变了就知道要重翻（stale）。
- tr_why：存疑的原因。
任务上记 tr_lang（目标语言 zh / ja，或 mutual 中日互译：日语句子翻成中文、中文句子翻成日语）。

翻译方式有两类：
- 校对 AI（接口或复制给 Agent）：沿用大纲、词库和源文件名，按句给出译文，并按原文拆出的条数分段；
- 免费翻译接口（谷歌翻译、百度翻译）：不看上下文、不认词库，词库里的词先换成占位符，翻完换回来，
  占位符丢了的标成存疑；分段在译文的标点处按长度比例切，切不好就整句挂在第一条上。
"""
import difflib
import hashlib
import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

from . import deepseek, subtitles, words

LANG_NAME = {"zh": "中文", "ja": "日语"}
MUTUAL = "mutual"  # 中日互译：每句翻成另一种语言，所有字幕都是双语
TARGETS = {MUTUAL: "中日互译", **LANG_NAME}
KANA = re.compile(r"[぀-ヿ]")
_KEEP = re.compile(r"[\W_]+")
ENDS = "。！？!?．…"
COMMAS = "，、,；;：:"
CUT_AFTER = set(ENDS + COMMAS + " 　」』）)")
AI_BATCH = 40  # 走接口时每次请求翻译多少句
# 交给 Agent 时每次粘贴多少句。2026-12-07 实测：818 句一次给完，网页版 Agent 写到第 784 条就停了，
# 中途还把相邻两句合成一条、编号接着往下数，第 69 句以后的译文全部错位，到结尾错了 34 句。
# 每批 100 句又要粘贴太多次（818 句 18 次，用户粘贴 4 次就嫌累），现在每批最多 300 句、几批平分，
# 漏掉的并进下一批，最后只追问一次：818 句粘贴 4 次。错位靠抄回的原文（src）纠正，不靠批小
AGENT_BATCH = 300
SRC_SAME = 0.85  # Agent 抄回的原文和这句相同的字要占两边各八成五，才算是这一句（七成时长句后面合进一句「はい。」也算）
CONTEXT = 3
CACHE_MAX = 3000  # ai_translate.json 里最多存多少句的译文（至少是任务句数的 3 倍）
WORKERS = 4

# 翻译方式：proof 沿用设置里的校对 AI（proof_mode 决定走接口还是复制给 Agent）
ENGINES = {
    "proof": "校对 AI",
    "google": "谷歌翻译",
    "baidu": "百度翻译",
    "microsoft": "微软翻译",
    "llm": "免费大模型",
}  # 旧的翻译方式名；现在也可以是 core/engines.py 的编号（api:<id>、free:<服务商>）
BY_LABEL = {"ai": "AI", "agent": "Agent", "google": "谷歌翻译", "baidu": "百度翻译", "microsoft": "微软翻译", "llm": "免费大模型",
            "keep": "原样保留", "user": "手动"}
# 免费大模型（都是 OpenAI 兼容接口，要注册拿 API 密钥，密钥和校对 AI 同一个服务商的共用）：服务商 -> 默认模型。
# 免费模型的名字和额度常变，设置页可以从接口拉模型列表改选。2026-11-29 用造的句子实测：GLM-4-9B-0414 和
# glm-4-flash-250414 译得最好、格式都对；Qwen2.5-7B 把拆成两条的句子原样抄回；Hunyuan-MT-7B 不守 JSON 格式；
# Qwen3-8B 带思考过程，慢到超时。腾讯混元的接口已经不免费，没放进来。
FREE_LLM = {
    "siliconflow": "THUDM/GLM-4-9B-0414",
    "zhipu": "glm-4-flash-250414",
}
LLM_BATCH = 12  # 小模型一次翻太多容易漏句、格式出错，每批少一点
LLM_MAX_TOKENS = 4096  # 免费模型一般限制单次最多输出 4096 个 token


# ---------- 句子、指纹、需要重翻 ----------

def plain(text):
    return _KEEP.sub("", str(text or "")).lower()


def fp(text):
    """整句原文的指纹：标点和空格不算，只改了标点不用重翻。"""
    return hashlib.sha1(plain(text).encode("utf-8")).hexdigest()[:12]


def groups(segs):
    """同一句拆出来的几条（src 相同、相邻）放在一组，返回 [[条, ...], ...]。"""
    out = []
    for s in segs:
        if out and s.get("src") and out[-1][-1].get("src") == s["src"]:
            out[-1].append(s)
        else:
            out.append([s])
    return out


def full_text(group):
    return "".join(s.get("text", "") for s in group)


def full_tr(group):
    """整句译文：分段的首尾相连；整句挂在第一条上的取第一条。"""
    if group[0].get("tr_whole"):
        return group[0].get("tr", "")
    return "".join(s.get("tr", "") for s in group)


def has_tr(group):
    return any("tr" in s for s in group)


def stale(group):
    """这句翻过、但原文后来改了：需要重翻。用户手写的译文也算（原文变了，译文多半要跟着改）。"""
    src = group[0].get("tr_src")
    return bool(src) and has_tr(group) and fp(full_text(group)) != src


def lang_of(group):
    """这句是什么语言：有假名就是日语，否则看识别时判断的 lang。"""
    text = full_text(group)
    if KANA.search(text):
        return "ja"
    return group[0].get("lang") if group[0].get("lang") in LANG_NAME else "zh"


def default_target(job):
    """任务没选过目标语言时的默认值：中日互译。"""
    return job.get("tr_lang") or MUTUAL


def target_of(group, target):
    """这句实际翻成什么：中日互译时日语翻成中文、其余翻成日语。"""
    if target != MUTUAL:
        return target
    return "zh" if lang_of(group) == "ja" else "ja"


def annotate(segs):
    """给校对页用的标记（不存）：tr_stale 需要重翻。"""
    for g in groups(segs):
        st = stale(g)
        for s in g:
            if st:
                s["tr_stale"] = True
            else:
                s.pop("tr_stale", None)


def summary(segs):
    gs = groups(segs)
    return {
        "sentences": len(gs),
        "done": sum(has_tr(g) for g in gs),
        "stale": sum(stale(g) for g in gs),
        "ask": sum(has_tr(g) and g[0].get("tr_st") == "ask" for g in gs),
    }


# ---------- 分段 ----------

def split_parts(full, weights):
    """把整句译文按原文各条的长度比例分成 len(weights) 段，只在标点（和空格）后面切。

    返回各段（首尾相连等于 full），切不好（标点不够、离比例位置太远、切出空段）时返回 None。
    """
    n = len(weights)
    if n <= 1:
        return [full]
    text = full
    L = len(text)
    total = sum(max(1, w) for w in weights) or 1
    cands = [i + 1 for i, c in enumerate(text[:-1]) if c in CUT_AFTER]
    cuts, acc, last = [], 0, 0
    for w in weights[:-1]:
        acc += max(1, w)
        want = L * acc / total
        ok = [p for p in cands if p > last and abs(p - want) <= max(3, L * 0.25)]
        if not ok:
            return None
        p = min(ok, key=lambda p: abs(p - want))
        cuts.append(p)
        last = p
    parts = [text[a:b] for a, b in zip([0] + cuts, cuts + [L])]
    if any(not plain(p) for p in parts):
        return None
    return parts


# 标点切不开时退而求其次的切点。按字形猜词的分界，规则和导出切条共用（subtitles._score），中文再补一些：
# 这些字前面多半是一个短语的开头
ZH_START = set("就也都还把被跟和与或但而又再才让请我你他她它这那很")  # 「是、要、能、给」常在词里（倒是、主要、不能、发给），不算
# 中文常见的双字词，不从中间断开（subtitles.NO_SPLIT 之外再补一些）
ZH_WORDS = ("这个", "那个", "一个", "这些", "那些", "一些", "一下", "之后", "之前", "以后", "以前", "然后", "大家", "自己",
            "非常", "可能", "应该", "需要", "希望", "不是", "只是", "也是", "还有", "关于", "虽然", "而且", "比如", "存在",
            "意义", "时间", "问题", "内容", "部分", "工作", "开发", "研究", "说明", "介绍", "简单", "结束", "开始", "面试",
            "今天", "明天", "昨天", "这样", "那样", "怎样", "一样", "其实", "当然", "所谓", "或者", "以及", "通过", "进行",
            "也就是", "就是说", "或者说", "接收", "处理", "控制", "数据", "发生", "实际", "实施", "考虑", "功能", "电源",
            "不能", "能不能", "倒是", "主要", "感兴趣", "直接", "传达", "老师", "最初", "决定", "稍微", "特别", "工程师", "程序", "印象")
_WORD = re.compile(r"[A-Za-z0-9]")


def _cut_score(text, p):
    """在第 p 个字前面断开的好坏，越大越好（不含离比例位置的远近）。"""
    n = len(text)
    s = subtitles._score(text, [None] * n, p, n) + abs(p - n / 2) / n * 2  # 去掉它自带的“越靠中间越好”
    prev, cur = text[p - 1], text[p]
    if words.bounds(text) is not None:  # 有分词器时 subtitles._score 已经按词的分界打过分，只补短语开头
        return s + (1.5 if subtitles._kind(prev) == subtitles._kind(cur) == "han" and cur in ZH_START else 0)
    if subtitles._kind(prev) == subtitles._kind(cur) == "han" and not KANA.search(text):
        if any(text.startswith(w, p - k) for w in ZH_WORDS for k in range(1, len(w)) if p - k >= 0):
            s -= 4
        elif cur in ZH_START or any(text.startswith(w, p) or text.endswith(w, 0, p) for w in ZH_WORDS):
            s += 1.5  # 短语开头的字前面、常用词的两头
        elif prev not in subtitles.ZH_AFTER:
            s -= 4  # 两个汉字中间，没有别的依据，多半在一个词里
    return s


def force_parts(full, weights):
    """标点不够时硬切：在按原文各条长度比例算出的位置附近，挑最像词的分界的地方（标点、助词、虚词后面），
    离比例位置越远扣分越多，切出特别短的一段（「请」「也」）扣分更多；几个切点一起挑（动态规划），
    不切开英文单词和数字，不让标点落在下一段开头。译文的字比段数还少时返回 None。"""
    n, L = len(weights), len(full)
    if len(plain(full)) < n:
        return None
    total = sum(max(1, w) for w in weights)
    want = [L * sum(max(1, w) for w in weights[:k + 1]) / total for k in range(n - 1)]
    size = [L * max(1, w) / total for w in weights]  # 每段按比例该有多长
    score = {}
    for p in range(1, L):
        a, b = full[p - 1], full[p]
        if b not in CUT_AFTER and not (_WORD.match(a) and _WORD.match(b)):  # 标点不放下一段开头，英文单词、数字不切开
            score[p] = _cut_score(full, p)

    def short(a, b, k):  # 第 k 段是 full[a:b]，比该有的短太多时扣分
        m = len(plain(full[a:b]))
        return 0 if m >= min(2, size[k] * 0.4) else 6

    # best[k][p]：前 k+1 段切完、第 k 个切点在 p 时的最小代价
    best = [{p: (abs(p - want[0]) / max(L, 8) * 16 - score[p] + short(0, p, 0), None)
             for p in score if plain(full[:p])}]
    for k in range(1, n - 1):
        row = {}
        for p in score:
            d = abs(p - want[k]) / max(L, 8) * 16 - score[p]
            opts = [(c + d + short(q, p, k), q) for q, (c, _) in best[-1].items() if q < p and plain(full[q:p])]
            if opts:
                row[p] = min(opts)
        best.append(row)
    ends = [(c + short(p, L, n - 1), p) for p, (c, _) in best[-1].items() if plain(full[p:])]
    if not ends:
        return None
    cuts = [min(ends)[1]]
    for k in range(n - 2, 0, -1):
        cuts.append(best[k][cuts[-1]][1])
    cuts.reverse()
    return [full[a:b] for a, b in zip([0] + cuts, cuts + [L])]


def fit_parts(parts, full):
    """AI 给的分段拼起来和整句译文不完全一样（改了几个字、换了标点）时，把它的切点按字对到整句上，
    返回整句切成的几段；差得太多（比如把一段话重复了几遍）时返回 None。"""
    joined = "".join(parts)
    if joined == full:
        return list(parts)
    if not full or len(joined) > len(full) * 1.3:
        return None
    sm = difflib.SequenceMatcher(None, joined, full, autojunk=False)
    if sm.ratio() < 0.8:
        return None
    blocks = sm.get_matching_blocks()

    def to_full(i):  # joined 里第 i 个字前面的位置，对应到 full 里
        for b in blocks:
            if b.a <= i < b.a + b.size:
                return b.b + i - b.a
            if b.a > i:
                return b.b
        return len(full)

    cuts, acc = [], 0
    for x in parts[:-1]:
        acc += len(x)
        cuts.append(to_full(acc))
    edges = [0] + cuts + [len(full)]
    if any(a >= b for a, b in zip(edges, edges[1:])):
        return None
    out = [full[a:b] for a, b in zip(edges, edges[1:])]
    return out if all(plain(x) for x in out) else None


def place(group, full, parts=None):
    """把整句译文放到这句的几条上：parts 给了且条数对就按它，否则按比例在标点处切，再不行硬切；
    译文太短切不开时整句挂在第一条上。"""
    n = len(group)
    if parts is not None and (len(parts) != n or any(not plain(p) for p in parts)):
        parts = None
    if parts is None:
        weights = [len(plain(s.get("text", ""))) for s in group]
        parts = split_parts(full, weights) or force_parts(full, weights)
    whole = parts is None
    for k, s in enumerate(group):
        s["tr"] = (full if k == 0 else "") if whole else parts[k].strip()
        if whole and n > 1:
            s["tr_whole"] = True
        else:
            s.pop("tr_whole", None)


def set_result(group, full, by, parts=None, status="ok", why=""):
    """记下一句的翻译结果。"""
    place(group, full, parts)
    for s in group:
        s.update(tr_by=by, tr_st=status, tr_src=fp(full_text(group)), tr_why=why)


def keep_original(group):
    """已经是目标语言的句子：译文就是原文，导出双语时只出一行。"""
    for s in group:
        s.update(tr=s.get("text", ""), tr_by="keep", tr_st="keep", tr_src=fp(full_text(group)), tr_why="")
        s.pop("tr_whole", None)


def clear(group):
    for s in group:
        for k in ("tr", "tr_by", "tr_st", "tr_src", "tr_why", "tr_whole", "tr_stale"):
            s.pop(k, None)


# 拼回、重新拆条时（lines.merge / lines.split）带上译文

def merged_fields(group):
    """把同一句几条的译文字段拼回整句（给 lines.merge 用）。"""
    if not has_tr(group):
        return {}
    sts = [s.get("tr_st") for s in group]
    st = "ask" if "ask" in sts else "user" if "user" in sts else group[0].get("tr_st", "ok")
    out = {k: group[0][k] for k in ("tr_by", "tr_src") if k in group[0]}
    out.update(tr=full_tr(group), tr_st=st, tr_why="；".join(dict.fromkeys(s["tr_why"] for s in group if s.get("tr_why"))))
    return out


def resplit_fields(pieces, s):
    """一句按新的字数拆成几条后，把整句译文 s["tr"] 重新分到这几条上（给 lines.split 用）。"""
    if "tr" not in s:
        return
    if s.get("tr_st") == "keep":
        for p in pieces:
            p["tr"] = p.get("text", "")
            p.pop("tr_whole", None)
        return
    place(pieces, s["tr"])


# ---------- 术语保护（免费接口用） ----------

PH = re.compile(r" *[{｛]\s*(\d{1,3})\s*[}｝] *")  # 中日文里不要空格：接口在占位符两边加的空格一起去掉


def protect(text, terms):
    """把文字里出现的词库词换成 {0}、{1}……，返回 (换过的文字, 用到的词)。长词优先，免得短词拆坏长词。"""
    used = []
    for t in sorted(dict.fromkeys(t for t in terms if t and len(t) >= 2), key=len, reverse=True):
        if t in text and "{" not in t:
            text = text.replace(t, "{%d}" % len(used))
            used.append(t)
    return text, used


def restore(text, used):
    """把占位符换回原词，返回 (文字, 没保住的词)。接口可能把 {0} 改成全角或加空格，都认。"""
    seen = set()

    def back(m):
        i = int(m.group(1))
        if i < len(used):
            seen.add(i)
            return used[i]
        return m.group(0)
    out = PH.sub(back, text)
    return out, [t for i, t in enumerate(used) if i not in seen]


# ---------- 免费翻译接口 ----------

class _Resp:
    def __init__(self, status_code, body):
        self.status_code, self.text = status_code, body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


class StdClient:
    """用标准库 urllib 发请求。谷歌的网页接口会把 httpx 的请求当成机器人、一律回 429（2026-11 实测），urllib 和 curl 正常。"""

    def __init__(self, timeout=30):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def post(self, url, params=None, data=None):
        import urllib.error
        import urllib.parse
        import urllib.request
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body = urllib.parse.urlencode(data or {}).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return _Resp(r.status, r.read())
        except urllib.error.HTTPError as e:
            return _Resp(e.code, e.read() or b"")
        except (urllib.error.URLError, OSError) as e:
            raise ValueError(f"连不上：{getattr(e, 'reason', e)}") from None


class Google:
    """谷歌翻译的网页接口（translate.googleapis.com，client=gtx）：不用密钥，但不是官方接口，可能限流，中国大陆一般连不上。"""
    name, by, chunk = "谷歌翻译", "google", 1800
    CODES = {"zh": "zh-CN", "ja": "ja", "en": "en", "auto": "auto"}  # en 和自动识别源语言是实时翻译用的

    def __init__(self, client=None):
        self.client = client or StdClient()

    def request(self, text, src, tgt):
        # 原文放在 POST 正文里，一批几千字也不会超出网址长度
        try:
            r = self.client.post("https://translate.googleapis.com/translate_a/single",
                                 params={"client": "gtx", "sl": self.CODES[src], "tl": self.CODES[tgt], "dt": "t"}, data={"q": text})
        except ValueError as e:
            raise ValueError(f"谷歌翻译{e}（中国大陆一般要能访问谷歌才能用）") from None
        if r.status_code >= 400:
            raise ValueError(f"谷歌翻译返回 {r.status_code}" + ("（请求太频繁，过一会儿再试）" if r.status_code == 429 else ""))
        return self.parse(r.json())

    @staticmethod
    def parse(data):
        """返回的是嵌套数组：data[0] 是一段段 [译文, 原文, ...]，拼起来就是整段译文。"""
        try:
            return "".join(str(seg[0]) for seg in data[0] if seg and seg[0])
        except (TypeError, IndexError, KeyError):
            raise ValueError("谷歌翻译返回的内容看不懂") from None

    def lines(self, texts, src, tgt):
        """一次翻好几行：用换行连起来发，回来按行拆开。"""
        out = self.request("\n".join(texts), src, tgt).split("\n")
        return out


class Microsoft:
    """微软翻译（Azure AI Translator 官方接口）：要在 Azure 建「翻译」资源拿密钥和区域，免费档（F0）每月 200 万字符。
    不用 Edge 浏览器那个不要密钥的网页接口：它要冒充浏览器才拿得到授权。"""
    name, by, chunk = "微软翻译", "microsoft", 4000
    URL = "https://api.cognitive.microsofttranslator.com/translate"
    CODES = {"zh": "zh-Hans", "ja": "ja", "en": "en", "auto": ""}

    def __init__(self, key, region="", client=None):
        if not key:
            raise ValueError("还没有保存微软翻译的密钥，请先在设置里填写")
        self.key, self.region = key, region
        self.client = client or httpx.Client(timeout=30)

    def lines(self, texts, src, tgt):
        """一次翻好几句：每句一个元素，按顺序回来（不靠换行拆，不会错位）。"""
        params = {"api-version": "3.0", "to": self.CODES[tgt]}
        if self.CODES.get(src):
            params["from"] = self.CODES[src]
        headers = {"Ocp-Apim-Subscription-Key": self.key, "Content-Type": "application/json"}
        if self.region:
            headers["Ocp-Apim-Subscription-Region"] = self.region
        r = self.client.post(self.URL, params=params, headers=headers, json=[{"Text": t} for t in texts])
        if r.status_code >= 400:
            msg = {401: "密钥或区域不对", 403: "免费额度用完了或没有权限", 429: "请求太频繁"}.get(r.status_code, "")
            raise ValueError(f"微软翻译返回 {r.status_code}" + (f"（{msg}）" if msg else ""))
        return self.parse(r.json())

    @staticmethod
    def parse(data):
        try:
            return [str(x["translations"][0]["text"]) for x in data]
        except (KeyError, IndexError, TypeError):
            raise ValueError("微软翻译返回的内容看不懂") from None

    def request(self, text, src, tgt):
        return self.lines([text], src, tgt)[0]


class Baidu:
    """百度翻译开放平台的通用文本翻译：要 APP ID 和密钥，个人认证后每月有免费额度，中国大陆能直接用。"""
    name, by, chunk = "百度翻译", "baidu", 1800
    URL = "https://fanyi-api.baidu.com/api/trans/vip/translate"
    CODES = {"zh": "zh", "ja": "jp", "en": "en", "auto": "auto"}
    GAP = 1.05  # 标准版每秒只能请求一次

    def __init__(self, appid, secret, client=None):
        if not appid or not secret:
            raise ValueError("还没有保存百度翻译的 APP ID 和密钥，请先在设置里填写")
        self.appid, self.secret = appid, secret
        self.client = client or httpx.Client(timeout=30)
        self.last = 0.0

    def sign(self, q, salt):
        return hashlib.md5(f"{self.appid}{q}{salt}{self.secret}".encode("utf-8")).hexdigest()

    def body(self, q, src, tgt, salt=None):
        salt = str(salt if salt is not None else random.randint(32768, 65536))
        return {"q": q, "from": self.CODES[src], "to": self.CODES[tgt], "appid": self.appid, "salt": salt, "sign": self.sign(q, salt)}

    ERRORS = {"52003": "APP ID 不对或没开通通用文本翻译（APP ID 在「开发者信息」页）", "54001": "签名错误，请检查密钥", "54003": "请求太频繁", "54004": "账户余额不足或免费额度用完了",
              "58001": "不支持这个语言方向", "58002": "服务没有开通", "90107": "认证没有通过或者还没生效"}

    @classmethod
    def parse(cls, data):
        """一行一条 trans_result（百度按换行拆开）。出错时是 error_code。"""
        if "error_code" in data and str(data["error_code"]) not in ("52000",):
            code = str(data["error_code"])
            raise ValueError(f"百度翻译出错（{code}）：{cls.ERRORS.get(code, data.get('error_msg', ''))}")
        try:
            return [str(x["dst"]) for x in data["trans_result"]]
        except (KeyError, TypeError):
            raise ValueError("百度翻译返回的内容看不懂") from None

    def lines(self, texts, src, tgt):
        wait = self.last + self.GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        r = self.client.post(self.URL, data=self.body("\n".join(texts), src, tgt))
        self.last = time.time()
        if r.status_code >= 400:
            raise ValueError(f"百度翻译返回 {r.status_code}")
        return self.parse(r.json())


def _chunks(texts, size):
    """按总字数把一串文字分成几批，每批首尾相连不超过 size 个字。"""
    out, cur, n = [], [], 0
    for i, t in enumerate(texts):
        if cur and n + len(t) + 1 > size:
            out.append(cur)
            cur, n = [], 0
        cur.append(i)
        n += len(t) + 1
    if cur:
        out.append(cur)
    return out


def machine(engine, items, terms, check=None):
    """用免费接口翻译。items 是 [(句子编号, 原文, 原文语言, 目标语言)]，返回 {编号: (译文, 存疑原因)}。

    词库里的词先换成占位符；一批里按行拆开对不上时，这批改成一句一句地翻。check() 用来看用户有没有取消。
    """
    out = {}
    by_dir = {}
    for it in items:
        by_dir.setdefault((it[2], it[3]), []).append(it)
    for (src, tgt), rows in by_dir.items():
        prepared = []
        for sid, text, _, _ in rows:
            line = " ".join(text.split())  # 句子里不能有换行，换行是分行的记号
            q, used = protect(line, terms)
            prepared.append((sid, q, used, line))
        for idx in _chunks([p[1] for p in prepared], engine.chunk):
            if check:
                check()
            batch = [prepared[i] for i in idx]
            got = engine.lines([p[1] for p in batch], src, tgt)
            if len(got) != len(batch):  # 接口把行合并或拆开了：一句一句来
                got = []
                for p in batch:
                    if check:
                        check()
                    got.append("".join(engine.lines([p[1]], src, tgt)))
            for (sid, q, used, line), t in zip(batch, got):
                text, lost = restore(t.strip(), used)
                why = []
                if lost:
                    why.append("术语没保住：" + "、".join(lost) + "，请检查译文里这些词")
                if plain(text) == plain(line) and plain(line):
                    why.append("译文和原文一样，可能没有翻译")
                if not plain(text):
                    why.append("没有拿到译文")
                out[sid] = (text, "；".join(why))
    return out


# ---------- 校对 AI 翻译 ----------

SYSTEM = """你是中日双语字幕的翻译。输入是一段视频已经校对好的字幕，请把每句翻译成 target 指定的语言。
- title 是视频的文件名，常含主播名、作品名；outline 是全文大纲（可能为空）；glossary 是用户的术语表。人名、作品名、专有名词按 title、glossary 和 outline 的写法，前后译法保持一致；日语人名、作品名在中文里没有通行译名时保留原文写法。
- names 是这个视频统一定好的专有名词译法（可能没有），原文出现这些词时照这个译，不要另起译法。
- segments 每项是一句：id、text（原文）、可选的 speaker（说话人编号）、可选的 parts。context_before 和 context_after 只用来理解上下文，不要翻译它们，也不要列出它们的 id。
- 译文要口语、自然、简洁，适合做字幕：保留语气和说话人的风格，不要解释、不要加注释、不要合并或拆分句子。中文用简体中文和中文标点，日语用日语的通用写法和标点。
- 有 parts 的句子，原文在字幕里被拆成了这几条（按顺序）。请同时给出 parts：把整句译文分成同样多的段，每段对应原文那一条的意思，按目标语言的语序可以调整，但段数必须一样、每段都不能为空，几段首尾相连就是整句译文。
- 原文听不清、说不通或译法拿不准时，照样给出最可能的译文，uncertain 设为 true，reason 用一句中文说明原因。
每个 segments 里的句子都要输出，只输出 JSON：
{"items":[{"id":编号,"text":"整句译文","parts":["第1段","第2段"],"uncertain":false,"reason":""}]}
没有 parts 的句子不用写 parts。"""
# 交给 Agent 时多要一个 src（照抄原文），用来核对每条译文是不是这个编号的句子：长列表里 Agent 会合并相邻的句子、
# 编号却接着往下数，后面的译文就全挂错了句子。照抄原文也让它一句一句对着翻，不容易跟丢
SYSTEM_AGENT = SYSTEM.replace(
    '每个 segments 里的句子都要输出，只输出 JSON：\n{"items":[{"id":编号,',
    '每个 segments 里的句子都要输出，一个 id 一条，按顺序，不要漏掉、跳过或合并句子。每条先把这个 id 的 text 原样抄进 src，再写译文。只输出 JSON：\n{"items":[{"id":编号,"src":"照抄原文",')
assert SYSTEM_AGENT != SYSTEM


def _row(group, sid):
    row = {"id": sid, "text": full_text(group).strip()}
    if group[0].get("speaker"):
        row["speaker"] = group[0]["speaker"]
    if len(group) > 1:
        row["parts"] = [s.get("text", "").strip() for s in group]
    return row


def ai_payload(job, cfg, todo, all_groups, target):
    """交给 AI 的数据。todo 是要翻的句子在 all_groups 里的下标，编号是下标加一。"""
    from pathlib import Path
    return {
        "target": LANG_NAME[target], "title": Path(job.get("name", "")).stem, "outline": job.get("outline") or "",
        "glossary": deepseek.glossary(cfg),
        "rows": [_row(all_groups[i], i + 1) for i in todo],
    }


def src_score(echo, text):
    """Agent 抄回来的原文 echo 和 text 这一句有多像（0～1）：相同的字分别占两边的几成，取小的那个。
    允许抄错几个字、标点不同；把下一句也抄进来（合并了两句）时，相同的字只占抄回来的一部分，分数就低。"""
    a, b = plain(echo), plain(text)
    if not a or not b:
        return float(a == b)
    same = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return min(same / len(a), same / len(b))


def same_src(echo, text):
    return src_score(echo, text) >= SRC_SAME


def check_items(reply, want, src=None, need_src=False):
    """AI 回复里的条目：返回 ({编号: 条目}, 缺的编号)。want 是 {编号: 段数}。

    src 是 {编号: 原文} 时核对条目里抄回来的原文（src 字段）：对不上这个编号、但正好是这批里另一句的，改挂到那一句上
    （Agent 合并了两句、编号却接着数时，后面的条目就是这样错开的）；哪句都对不上的不要，当作没输出。
    need_src 时没抄原文的条目也不要（交给 Agent 时要求每条都抄）。
    """
    got, shift = {}, 0
    for item in reply.get("items") or []:
        if not isinstance(item, dict):
            continue
        try:
            sid = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        text = str(item.get("text") or "").strip()
        echo = item.get("src") if src is not None else None
        has_src = isinstance(echo, str) and bool(echo.strip())
        if not text or (sid not in want and not has_src):
            continue
        if src is not None:
            if not has_src:
                if need_src:
                    continue
            else:  # 挑这批里最像的那句。编号不在这批里（追问只给几句时，Agent 常自己从头编号）也按原文去找。
                # 几句一样像（重复的「そうですね。」）时挑离「编号 + 前面错开的句数」最近的：Agent 的错位是一点点累积的
                score = {i: src_score(echo, src[i]) for i in want if i not in got or i == sid}
                top = max(score.values(), default=0)
                if top < SRC_SAME:
                    continue
                near = sid + shift
                best = min((i for i, v in score.items() if v == top), key=lambda i: (abs(i - near), i))
                if best in got:
                    continue
                shift, sid = best - sid, best
        if sid in got:  # 同一句给了两条：用先给的那条
            continue
        parts = item.get("parts")
        if not (isinstance(parts, list) and len(parts) == want[sid] and all(isinstance(p, str) and p.strip() for p in parts)):
            parts = None
        if parts:  # 分段和整句对不上时把切点对到整句上；差太多（重复了几遍）就不要分段，后面再专门要
            parts = fit_parts([p.strip() for p in parts], text)
        got[sid] = {"text": text, "parts": parts, "uncertain": bool(item.get("uncertain")),
                    "reason": str(item.get("reason") or "").strip()}
    return got, [i for i in want if i not in got]


# JSON 的残渣：小模型有时把 parts 写成一个字符串，里面带着 ['…', 或 」}, { 这样的格式字符
JSON_JUNK = re.compile(r"[{}\[\]]|^\s*['\"]|['\"]\s*,?\s*$")
# 小模型分段时会把同一段话写好几遍（「会问很多问题、会问很多问题，会问很多问题」）：去掉标点后有 4 个字以上的一段紧接着又出现
REPEAT = re.compile(r"(.{4,})\1")


def bad_translation(src, item, target, terms=()):
    """一条译文明显不对时返回原因：没翻（和原文一样、翻成中文却满是假名）、短得离谱、混着 JSON 格式字符。

    实测免费小模型会这样（2026-11-29）：Qwen2.5-7B 把拆成两条的句子原样抄回来；Hunyuan-MT-7B 回「第1段」；
    GLM-4-Flash 旧版把分段写成带方括号的字符串。
    """
    text = item["text"]
    pieces = [text] + list(item.get("parts") or [])
    if any(JSON_JUNK.search(p) for p in pieces):
        return "混着 JSON 格式字符"
    a, b = plain(src), plain(text)
    if len(a) >= 5 and a == b:  # 太短的可能本来就一样（「大吉！」）
        return "和原文一样，没有翻译"
    kana = b
    for w in terms:  # 词库里的假名名字（すいせい）原样留在中文译文里是对的，不算
        kana = kana.replace(plain(w), "")
    if target == "zh" and len(KANA.findall(kana)) > max(2, len(b) * 0.3):
        return "要翻成中文，译文里却大多是假名"
    if target == "ja" and len(b) >= 8 and not KANA.search(b):
        return "要翻成日语，译文里却没有假名"
    if len(a) >= 8 and len(b) < len(a) * 0.25:
        return "比原文短太多，可能没翻完"
    if any(len(set(m.group(1))) > 2 for m in REPEAT.finditer(b)):  # 「哈哈哈哈」「谢谢谢谢」不算
        return "同一段话重复了好几遍"
    return None


def _context(lines, ids, before):
    """一批前后的几句（按全文的编号取，不只是这次要翻的句子），只给 AI 看上下文。"""
    if before:
        lo = min(ids)
        pick = [i for i in range(lo - CONTEXT, lo) if i in lines]
    else:
        hi = max(ids)
        pick = [i for i in range(hi + 1, hi + 1 + CONTEXT) if i in lines]
    return [{"id": i, "text": lines[i]} for i in pick]


def _ai_batch(chat, base, rows, lines):
    want = {r["id"]: len(r.get("parts") or [1]) for r in rows}
    ids = list(want)
    payload = dict(base, context_before=_context(lines, ids, True), segments=rows, context_after=_context(lines, ids, False))
    src = {r["id"]: r["text"] for r in rows}
    target = next((k for k, v in LANG_NAME.items() if v == base.get("target")), None)

    def screen(got):  # 明显不对的译文当作没输出，返回 {编号: 原因}
        bad = {i: why for i, it in got.items() if (why := bad_translation(src[i], it, target, base.get("glossary") or ()))}
        for i in bad:
            got.pop(i)
        return bad

    agent = not chat.batch  # 交给 Agent：要求每条抄回原文，按原文核对编号
    system = SYSTEM_AGENT if agent else SYSTEM
    reply, raw = chat.ask(system, payload)
    got, missing = check_items(reply, want, src, need_src=agent)
    bad = screen(got)
    if (missing or bad) and chat.attempts > 1:  # 漏了的、明显不对的再要一次
        why = "；".join([f"id {i} 没有输出或者格式不对" for i in missing] + [f"id {i} {r}" for i, r in bad.items()])
        reply2, _ = chat.ask(system, payload, [(raw, f"{why}。请只重新输出这些句子的译文，格式同前。")])
        more, _ = check_items(reply2, {i: want[i] for i in [*missing, *bad]}, src, need_src=agent)
        screen(more)
        got.update(more)
    return got


# 一批失败时能接着翻别的批的错误（回复解析不了、接口偶尔出错）；用户取消等其他异常照常抛出
BATCH_ERRORS = (ValueError, KeyError, TypeError, httpx.HTTPError)


def _pass(fn, chunks, on_batch=None):
    """并发跑 fn(每一块)，合并结果。返回 (结果, 出错的块数)；全部出错时抛出第一个错误。

    on_batch(这一块的结果) 在每一块完成时调用（在调用方的线程里），用来报进度、及时存缓存。
    """
    out, errors = {}, []
    with ThreadPoolExecutor(min(WORKERS, len(chunks)) or 1) as pool:
        for j in as_completed([pool.submit(fn, c) for c in chunks]):
            try:
                got = j.result()
            except BATCH_ERRORS as e:
                errors.append(e)
                continue
            out.update(got)
            if on_batch and got:
                on_batch(got)
    if errors and len(errors) == len(chunks):
        raise errors[0]
    return out, len(errors)


def _cut(rows, size):
    return [rows[a:a + size] for a in range(0, len(rows), size)] if size else [rows]


NAMES_SYSTEM = """你是中日双语字幕的翻译。lines 是一段视频的字幕原文（可能只是其中一部分），之后要翻译成 target 指定的语言。正式翻译会分成好几批同时进行，为了各批译法一致，请先找出原文里的人名、昵称、作品名、团体名、公司名、地名、专有名词和反复出现的特殊说法，定好译法。
- title 是视频的文件名，glossary 是用户的术语表，outline 是全文大纲（可能为空），专有名词按它们的写法。
- 日语人名、作品名在中文里没有通行译名时保留原文写法；中文人名译成日语时用汉字原样或通行写法。
- src 必须是 lines 里原样出现过的写法（同一个词有几种写法就各列一条，译法相同）。普通词不用列，最多列 60 个。
只输出 JSON：{"names":[{"src":"原文写法","tr":"译法"}]}"""
NAMES_CHUNK = 6000  # 每次给多少字的原文
NAMES_MAX = 80


def _names_chunk(chat, base, texts):
    reply, _ = chat.ask(NAMES_SYSTEM, dict(base, lines=texts))
    whole = "\n".join(texts)
    out = {}
    for item in reply.get("names") or []:
        if not isinstance(item, dict):
            continue
        src, tr = str(item.get("src") or "").strip(), str(item.get("tr") or "").strip()
        if 2 <= len(src) <= 20 and tr and len(tr) <= 30 and src in whole and not JSON_JUNK.search(tr):
            out[src] = tr
    return out


def names(chat, base, texts):
    """先从全文挑出专有名词、定好译法，返回 [{"src", "tr"}]。分批并发翻译时各批看不到别的批怎么译，
    词库里没有的人名、作品名会这批译成 A、那批译成 B，所以先统一定下来交给每一批。出错时返回空列表。"""
    base = {k: base[k] for k in ("target", "title", "outline", "glossary") if k in base}
    try:
        got, _ = _pass(lambda idx: _names_chunk(chat, base, [texts[i] for i in idx]), _chunks(texts, NAMES_CHUNK))
    except BATCH_ERRORS:
        return []
    return [{"src": k, "tr": v} for k, v in list(got.items())[:NAMES_MAX]]


SPLIT_SYSTEM = """你是字幕编辑。每句话的原文在字幕里被拆成了几条，译文是整句的，请把译文也拆成同样多段，和原文一条一条对应。
输入 items 每项：id、parts（原文的几条，按顺序）、text（整句译文）。
- 段数必须和 parts 一样，每段都不能为空，每段对应原文那一条的意思；语序不同时按意思尽量对应。
- 不要改动、增删译文里的任何字，只能在字之间切开：几段首尾相连必须正好等于 text。
只输出 JSON：{"items":[{"id":编号,"parts":["第1段","第2段"]}]}"""
SPLIT_BATCH = 20


def _split_batch(chat, rows, out):
    items = [{"id": r["id"], "parts": r["parts"], "text": out[r["id"]]["text"]} for r in rows]
    reply, _ = chat.ask(SPLIT_SYSTEM, {"items": items})
    want = {r["id"]: len(r["parts"]) for r in rows}
    got = {}
    for item in reply.get("items") or []:
        try:
            sid = int(item.get("id"))
        except (AttributeError, TypeError, ValueError):
            continue
        parts = item.get("parts")
        if sid in want and isinstance(parts, list) and len(parts) == want[sid] \
                and all(isinstance(p, str) and plain(p) for p in parts):
            fit = fit_parts([p.strip() for p in parts], out[sid]["text"])  # 改了几个字的按字对回整句，改太多的不要
            if fit:
                got[sid] = fit
    return got


def ai(chat, payload, lines=None, batch=AI_BATCH, on_batch=None, check=None):
    """用校对 AI 翻译，返回 {编号: 条目}。走接口时分批并发，交给 Agent 时一批一批地等用户粘贴（_agent）。

    lines 是全文 {编号: 原文}，用来给每批带上前后文。走接口时：一批失败只丢这一批，没拿到的再分小批、
    最后一句一句地翻；拆成几条的句子没给对分段的，再专门要一次分段（小模型常不按条数分）。
    on_batch(这一批的结果) 每翻完一批调用一次。check() 在每批发出前调用，用户取消时由它抛出异常：
    还没发的批不再发（不再花钱），已经翻好的批在 on_batch 里存过了。
    """
    rows = payload["rows"]
    lines = lines or {}
    base = {k: v for k, v in payload.items() if k != "rows"}
    size = chat.batch and batch

    def one(c):
        if check:
            check()
        return _ai_batch(chat, base, c, lines)
    if not size:
        return _agent(chat, rows, one, on_batch)
    out, _ = _pass(one, _cut(rows, size), on_batch)
    for small in (max(1, size // 4), 1):
        left = [r for r in rows if r["id"] not in out]
        if left and small < size:
            try:
                out.update(_pass(one, _cut(left, small), on_batch)[0])
            except BATCH_ERRORS:
                pass
    if check:
        check()
    ai_parts(chat, rows, out)
    return out


def _agent(chat, rows, one, on_batch=None):
    """交给 Agent：最多 AGENT_BATCH 句一批、几批平分，一批一批地等用户粘贴（同一时间只能等一份回复，不能并发）。
    每批漏掉的、原文对不上的并进下一批，最后一批之后还有的再要一次、只给这几句；还没有就算没翻。
    用户跳过一批（回复里一条也没有）时，这一批连同并进来的都算没翻。chat.where 告诉界面现在是第几批。"""
    out, carry = {}, []
    n_all = -(-len(rows) // AGENT_BATCH) or 1
    size = -(-len(rows) // n_all)
    chunks = _cut(rows, size)
    for n, c in enumerate(chunks, 1):
        ask = carry + c
        tag = f"第 {n} / {len(chunks)} 批，" if len(chunks) > 1 else ""
        chat.where = tag + f"{len(ask)} 句" + (f"（含上一批漏掉的 {len(carry)} 句）" if carry else "")
        got = one(ask)
        carry = [r for r in ask if r["id"] not in got] if got else []
        out.update(got)
        if on_batch and got:
            on_batch(got)
    if carry:
        chat.where = f"补上漏掉或对不上原文的 {len(carry)} 句"
        got = one(carry)
        out.update(got)
        if on_batch and got:
            on_batch(got)
    chat.where = ""
    return out


def ai_parts(chat, rows, out):
    """拆成几条的句子没给对分段的，专门再要一次分段，就地写进 out。返回补上了几句。"""
    need = [r for r in rows if r.get("parts") and r["id"] in out and not out[r["id"]].get("parts")]
    if not need:
        return 0
    try:
        parts, _ = _pass(lambda c: _split_batch(chat, c, out), _cut(need, SPLIT_BATCH))
    except BATCH_ERRORS:
        return 0
    for sid, p in parts.items():
        out[sid]["parts"] = p
    return len(parts)




def parse_paste(text):
    """解析用户粘贴的 Agent 回复：里面能读出来的 {"items": [...]} 都拼起来（Agent 分几条消息回复、用户拼在一起粘贴），
    最后一段没写完时，写完的条目也要。一个都读不出来时按 deepseek.parse_reply 报错。
    （parse_reply 遇到两个 ```json 代码块只取第一块，后面的不报错就丢了，所以不先用它。）"""
    t = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S)
    dec, items, found, i = json.JSONDecoder(), [], False, 0
    while (a := t.find("{", i)) >= 0:
        try:
            obj, end = dec.raw_decode(t, a)
        except ValueError:
            i = a + 1
            continue
        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
            items += obj["items"]
            found = True
        elif isinstance(obj, dict) and "id" in obj and "text" in obj:
            items.append(obj)
            found = True
        i = end
    if found:
        return {"items": items}
    return deepseek.parse_reply(text)


def check_shape(reply):
    """粘贴回来的结果是不是翻译这一步的格式。"""
    if not isinstance(reply.get("items"), list):
        return "缺少 items 列表。请确认粘贴的是翻译这一步的回复"
    if reply["items"] and not any(isinstance(x, dict) and "id" in x and "text" in x for x in reply["items"]):
        return "items 里的条目要有 id 和 text"
    if reply["items"] and not any(isinstance(x, dict) and x.get("src") for x in reply["items"]):
        return "条目里没有抄原文（src），没法核对译文对的是哪一句。请让 Agent 按提示词的格式重新输出"
    return None


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:24]


def row_key(row, base, cfg, agent=False):
    """一句的缓存键：原文、分段、说话人，加上目标语言、源文件名、大纲、词库和用的哪家模型。不含编号和前后文，
    所以只翻一句、或者前后的句子改了，没变的句子照样沿用。

    Agent 粘贴的单独一套键（agent=True）：2026-12-07 以前 Agent 一次粘贴全文，长任务的译文会挂错句子，
    那时存下的不再沿用；也不和走接口翻的混在一起。"""
    return fingerprint("tr-row", 3, {k: row[k] for k in ("text", "parts", "speaker") if k in row},
                       base.get("target"), base.get("title"), base.get("outline"), base.get("glossary"),
                       cfg.get("proof_mode"), cfg.get("proof_provider"), cfg.get("proof_model"),
                       *(["agent", 2] if agent else []))


# ---------- 整个任务 ----------

def pick(segs, target, only="new", ids=None):
    """要处理的句子在 groups(segs) 里的下标。

    only：new 没翻过的和需要重翻的；stale 只要需要重翻的；all 全部重翻；ids 时只要包含这些条目编号的句子。
    """
    out = []
    for i, g in enumerate(groups(segs)):
        if ids is not None:
            hit = any(s["id"] in ids for s in g)
        elif only == "all":
            hit = True
        elif only == "stale":
            hit = stale(g)
        else:
            hit = stale(g) or not has_tr(g) or (g[0].get("tr_st") == "keep" and lang_of(g) != target_of(g, target))
        if hit and plain(full_text(g)):
            out.append(i)
    return out


def run(job, cfg, target, engine, todo, chat=None, cache=None, check=None, report=None, by="ai", batch=AI_BATCH,
        fresh=False):
    """翻译 job 里 todo 这些句子，结果写进 job["segments"]，返回 {"done", "keep", "ask", "failed"}。

    engine 是 "proof"（chat 是 deepseek.Chat 或 Agent）或免费接口的实例（Google / Baidu）。
    cache 是 (读, 写) 两个函数：读() 返回上次存的 dict（没有时 None），写(dict) 整个存回去。AI 翻译按句沿用上次的结果，
    每翻完一批就存；fresh=True（「全部重新翻译」）时不沿用，照样存。report(已完成, 总数) 报进度。
    target 是 MUTUAL 时按句子语言分成翻成中文、翻成日语两份，各跑一遍。
    """
    if target == MUTUAL:
        gs = groups(job["segments"])
        stats, off = {"done": 0, "keep": 0, "ask": 0, "failed": 0}, 0
        for t in ("zh", "ja"):
            part = [i for i in todo if target_of(gs[i], MUTUAL) == t]
            if not part:
                continue
            rep = (lambda d, n, o=off: report(o + d, len(todo))) if report else None
            got = run(job, cfg, t, engine, part, chat, cache, check, rep, by, batch, fresh)
            for k in stats:
                stats[k] += got[k]
            off += len(part)
        job["tr_lang"] = MUTUAL
        return stats
    job["tr_lang"] = target
    gs = groups(job["segments"])
    keep, send = [], []
    for i in todo:
        (keep if lang_of(gs[i]) == target else send).append(i)
    for i in keep:
        keep_original(gs[i])
    stats = {"done": 0, "keep": len(keep), "ask": 0, "failed": 0}
    if report:
        report(len(keep), len(todo))
    if not send:
        return stats
    terms = deepseek.glossary(cfg)
    if engine == "proof":
        payload = ai_payload(job, cfg, send, gs, target)
        base = {k: v for k, v in payload.items() if k != "rows"}
        store = (cache[0]() if cache else None) or {}
        rows_c = store.setdefault("rows", {})
        keys = {r["id"]: row_key(r, base, cfg, by == "agent") for r in payload["rows"]}
        got = {} if fresh else {sid: rows_c[k] for sid, k in keys.items() if k in rows_c}
        lines = {i + 1: full_text(g).strip() for i, g in enumerate(gs)}
        finished = set(got)

        def save(items):
            for sid, it in items.items():
                if sid in keys:
                    rows_c.pop(keys[sid], None)  # 删了再放，最近用过的排在后面
                    rows_c[keys[sid]] = it
            for k in list(rows_c)[:max(0, len(rows_c) - max(CACHE_MAX, 3 * len(gs)))]:  # 改过多次的旧写法不留太多
                rows_c.pop(k)
            if cache:
                cache[1](store)

        def on_batch(items):  # 每翻完一批就存一次、报一次进度：中途取消或出错，翻好的不白翻
            finished.update(items)
            save(items)
            if report:
                report(len(keep) + len(finished), len(todo))
        left = [r for r in payload["rows"] if r["id"] not in got]
        if left and chat is not None:
            on_batch({})
            slot = "names" if target == "zh" else "names_" + target
            nm = store.get(slot) or {}
            if check:
                check()
            if chat.batch and len(left) > batch:  # 要分好几批时，先统一定好专有名词的译法
                texts = [t for t in lines.values() if t]
                nk = fingerprint("tr-names", 1, texts, {k: base.get(k) for k in ("target", "title", "outline", "glossary")},
                                 cfg.get("proof_provider"), cfg.get("proof_model"))
                if nm.get("key") != nk:
                    nm = store[slot] = {"key": nk, "target": target, "items": names(chat, base, texts)}
                    save({})
            elif nm.get("target") != target:  # 只翻几句时沿用上次定好的，没有就不定了
                nm = {}
            more = {"names": nm["items"]} if nm.get("items") else {}
            got.update(ai(chat, dict(payload, rows=left, **more), lines, batch, on_batch, check))
        if check:
            check()
        if chat is not None and chat.batch and ai_parts(chat, payload["rows"], got):  # 沿用的结果没分好段的也补上
            save(got)
        for i in send:
            item = got.get(i + 1)
            if not item:
                stats["failed"] += 1
                continue
            ask = item["uncertain"]
            set_result(gs[i], item["text"], by, item.get("parts"), "ask" if ask else "ok", item["reason"] if ask else "")
            stats["ask" if ask else "done"] += 1
        if report:
            report(len(todo), len(todo))
        return stats
    items = [(i, full_text(gs[i]).strip(), lang_of(gs[i]), target) for i in send]
    done = [len(keep)]

    def step():
        if check:
            check()
    got = {}
    # 分几次调，每次之后报一下进度
    for a in range(0, len(items), 40):
        part = items[a:a + 40]
        got.update(machine(engine, part, terms, step))
        done[0] += len(part)
        if report:
            report(done[0], len(todo))
    for i in send:
        text, why = got.get(i, ("", "没有拿到译文"))
        if not plain(text):
            stats["failed"] += 1
            continue
        set_result(gs[i], text, engine.by, None, "ask" if why else "ok", why)
        stats["ask" if why else "done"] += 1
    return stats


def edit(group, seg_id, text):
    """用户改了某一条的译文。整句挂在第一条上时，改的是整句。"""
    for s in group:
        if s["id"] == seg_id:
            s["tr"] = text
    src = fp(full_text(group))  # 用户对着现在的原文改的译文，不再算需要重翻
    for s in group:
        s.setdefault("tr", "")
        s.update(tr_by=s.get("tr_by") if s.get("tr_by") not in (None, "keep") else "user", tr_st="user", tr_src=src, tr_why="")
