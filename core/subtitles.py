"""把句子排成字幕条，写出 SRT、ASS、VTT 和 TXT。"""
import os
import re
from pathlib import Path

from . import words

MAX_CHARS = 28
# 导出时每条字幕的字数上限：横屏、竖屏短视频、不限（只在句子太长时才拆）
LINE_MAX = {"wide": 18, "tall": 12, "full": MAX_CHARS}
# 自定义（line_max 是 custom）：中文、日语每条字数分开设，存在 line_zh / line_ja
CUSTOM_ZH, CUSTOM_JA = 16, 24
CUSTOM_RANGE = (4, 60)
# 日语一句的字比中文多（假名一个音一个字），每条字数上限按中文的 1.5 倍算，不然切得太碎；ASS 里日语字号小一号
JA_RATIO = 1.5
JA_SCALE = 0.85
ENDS = "。！？!?．…"
COMMAS = "，、,；;：:"
NO_START = set(ENDS + COMMAS + "」』）)】\"'”’ー～~ゃゅょっぁぃぅぇぉゎャュョッァィゥェォヮ")  # 不能放在一条字幕开头的字
MIN_PIECE = 2
EXTRA_PIECE = 6  # 长句多切出一条的代价（和断点好坏的分数比）


def char_times(text, qwen, ct):
    """把 Qwen 每个字的开始时间（ct，和 qwen 逐字对应）对到改过的文字上：对得上的字用它的时间，对不上的是 None。"""
    out = [None] * len(text)
    if not ct or not qwen:
        return out
    import difflib
    for b in difflib.SequenceMatcher(None, qwen, text, autojunk=False).get_matching_blocks():
        for k in range(b.size):
            if b.a + k < len(ct):
                out[b.b + k] = ct[b.a + k]
    return out


JA_PARTICLES = set("はがをにでともへ")  # 名词后面跟这些助词时，助词后面多半是词的分界
JA_AFTER = ("とか", "けど", "から", "まで", "だけ", "って", "けれど", "ので", "のに", "たら", "ても", "でも")  # 这些说法后面适合断开
ZH_AFTER = set("的了吗呢吧啊呀着过")
# 常见的词，不从中间断开
NO_SPLIT = ("我们", "你们", "他们", "她们", "咱们", "什么", "怎么", "这么", "那么", "没有", "可以", "因为", "所以", "但是",
            "如果", "就是", "还是", "已经", "现在", "时候", "的话", "知道", "觉得",
            "いい", "ない", "ます", "です", "よろしく", "ありがとう", "ござい", "ちゃん", "っぽい", "ちょっと", "やっぱ", "みたい")  # 中文在这些字后面断开比较自然
# 动词活用、客套话的后半截，接在平假名后面时不放在一条开头（「お願い|します」「行き|ましょう」「ありが|とう」）
JA_TAIL = ("ます", "まし", "ませ", "します", "しまし", "しませ", "とう", "といけ", "とだめ", "たり", "ちゃう", "ちゃっ", "ない", "なかっ")
ZH_BEFORE = ("但是", "所以", "因为", "然后", "不过", "而且", "如果", "就是", "可是")


def _kind(c):
    if "ぁ" <= c <= "ゟ":
        return "hira"
    if "゠" <= c <= "ヿ":
        return "kata"
    if "一" <= c <= "鿿" or c in "々〆":
        return "han"
    return "other"


KANA_RE = re.compile(r"[぀-ヿ]")
OPEN, CLOSE = "（(「『“【《", "）)」』”】》"


def _inside_brackets(text, p):
    depth = 0
    for c in text[:p]:
        if c in OPEN:
            depth += 1
        elif c in CLOSE and depth:
            depth -= 1
    return depth > 0 and any(c in CLOSE for c in text[p:])


def _score(text, times, p, n):
    """在第 p 个字前面断开的好坏：句末标点后最好，其次逗号后，再看词的分界和停顿长短，越靠中间越好。

    词的分界先问分词器（words.bounds：中文 jieba、日语 TinySegmenter）：切在词中间重扣分；中文在分界上时
    不再用下面按字形猜“是不是同一个词”的扣分，日语照用（TinySegmenter 切得比“一个词”细）。分词器不能用时全按字形猜：日语“汉字或片假名 + 助词”之后、
    平假名转汉字或片假名处；片假名词、汉字词中间尽量不断。中文在“的、了”之类后面、“但是、所以”之类前面断开。
    """
    prev, cur = text[p - 1], text[p]
    s = 10 if prev in ENDS else 6 if prev in COMMAS else 0
    kp, kc = _kind(prev), _kind(cur)
    if _inside_brackets(text, p):
        s -= 5  # 不在括号、引号里面断开（「盘片（也 | 就是磁盘）」）
    wb = words.bounds(text)
    if wb is not None and prev not in ENDS + COMMAS:
        # 分词器说这里在一个词中间。口语里平假名连着的地方 TinySegmenter 常切错（「とかさつまん」当成一个词），
        # 两个平假名之间只轻轻扣一点，主要交给下面按字形猜的规则
        if p not in wb:
            s -= 1.5 if kp == kc == "hira" else 6
        # 中文：jieba 切出的就是词，下面按字形猜“是不是同一个词”的扣分不要了。日语：TinySegmenter 把词尾、
        # 助动词也切成单独的词（「連れてきちゃっ|たんだ」「ありが|とう」），分界上照样按字形规则再判断一次
        guess = bool(words.KANA.search(text))
        sure = p in wb  # 日语：分词器说是分界时，汉字、片假名那几条“多半是同一个词”的猜测不用了
    else:
        guess, sure = True, False
    if prev in JA_PARTICLES and p >= 2 and _kind(text[p - 2]) in ("han", "kata"):
        s += 3
    if kp == "hira" and kc in ("han", "kata"):
        s += -3 if prev in "おご" else 2  # お、ご 是接头词，和后面的词连着
    if kp == "han" and kc == "hira" and guess and not sure:
        s -= 2.5  # 汉字后面的平假名多半是送假名或助词，和前面连着
    if kp == "kata" and kc == "hira":
        s += 1.5  # 片假名词结束
    if guess and any(text.startswith(w, p - k) for w in JA_AFTER for k in range(1, len(w))):
        s -= 4  # 不在“とか、けど”这类说法中间断开
    if any(text.endswith(w, 0, p) for w in JA_AFTER):
        s += 3
    elif guess and kp == kc == "hira" and prev not in JA_PARTICLES and prev not in "てねよ":
        # 两个平假名中间多半是一个词的中间；前一个是“う、る、た、い”这类词尾、后面又不是助词时，可能是词的分界
        s -= 1 if prev in "うるたい" and cur not in "でてじゃよねなのかけっ" else 2.5
    if kp in ("hira", "han") and text.startswith(JA_TAIL, p) and KANA_RE.search(text):
        s -= 5
    if prev in "ゃゅょャュョ" and cur in "うあウアー":
        s -= 6  # 拗音和后面的长音是一个音（「しょ|う」「じゃ|あ」）
    if cur in ZH_AFTER and not KANA_RE.search(text) or cur == "的" and kp in ("kata", "han"):
        s -= 4  # 「的、了、吗」跟着前面的话，不放在一条开头（日语「アプリケーション|的な」也是）
    if prev == "ま" and cur in "しすせ" and kp == "hira":
        s -= 5  # 「行きま|しょう」「使いま|した」
    if prev.isascii() and cur.isascii() and prev.isalnum() and cur.isalnum():
        s -= 8  # 不切开英文单词和数字（「Gene On|tology」「U-Boo|t」）
    if cur == "さ" and kp == "hira" and p + 1 < n and _kind(text[p + 1]) in ("han", "kata"):
        s -= 6  # “つーかさ別にさ見たくない”里的“さ”是语气词，跟着前面的话
    if cur in "ねよな" and kp == "hira":
        s -= 6 if cur in "ねよ" else 2  # 句末的“ね、よ、な”跟着前面的话，“ね、よ”几乎不会放在条首
    if guess and any(text.startswith(w, p - k) for w in NO_SPLIT for k in range(1, len(w)) if p - k >= 0):
        s -= 4
    if guess and not sure and kp == kc == "kata":
        s -= 4
    if kp == kc == "han" and not any(_kind(c) == "hira" for c in text):  # 中文：看虚词
        s += 2.5 if prev in ZH_AFTER and cur != "话" else -3 if prev == "的" and guess else 0  # “的话”连着
        s += 2.5 if text.startswith(ZH_BEFORE, p) else 0
    elif kp == kc == "han" and guess and not sure:
        s -= 3.5  # 日语里汉字连着的多半是一个词
    t0 = next((times[k] for k in range(p - 1, -1, -1) if times[k] is not None), None)
    t1 = next((times[k] for k in range(p, n) if times[k] is not None), None)
    if t0 is not None and t1 is not None:
        s += min(3.0, max(0.0, t1 - t0 - 0.25) * 4)  # 字和字之间明显的停顿
    return s - abs(p - n / 2) / n * 2


def split_line(text, times, max_chars):
    """把一句切成不超过 max_chars 个字的几条，返回各条的 (起, 止) 下标。

    条数尽量少（字数除以上限向上取整；挤得太紧、断点都很差时可以多一两条），几个切点一起挑（动态规划）：断点好坏看 _score
    （句末标点、逗号、词的分界、停顿），各条长短越平均越好，每条不少于 MIN_PIECE 个字。
    """
    n = len(text)
    if n <= max_chars:
        return [(0, n)]
    ok = [p for p in range(MIN_PIECE, n - MIN_PIECE + 1) if text[p] not in NO_START and not text[p].isspace()]
    score = {p: _score(text, times, p, n) + abs(p - n / 2) / n * 2 for p in ok}  # 去掉它自带的“越靠中间越好”
    k0 = -(-n // max_chars)
    for k in range(k0, n // MIN_PIECE + 1):
        # 最少的条数挤得太紧时，多切一两条可能断得自然得多：每多一条扣 EXTRA_PIECE 分，一起比
        tries = [(c + (j - k) * EXTRA_PIECE, cuts) for j in range(k, k + 3) if (got := _best_cuts(n, j, max_chars, score))
                 for c, cuts in [got]]
        if tries:
            cuts = min(tries)[1]
            return list(zip([0] + cuts, cuts + [n]))
    p = n // 2  # 怎么都切不开（几乎不会发生）：从中间切
    return split_line(text[:p], times[:p], max_chars) + [(a + p, b + p) for a, b in split_line(text[p:], times[p:], max_chars)]


def _best_cuts(n, k, max_chars, score):
    """切成 k 条的最好切法，返回 (代价, 切点列表)；切不成时返回 None。"""
    avg = n / k

    def size(m, last=False):  # 长短不用很平均，只是别差太多；特别短的一条（「でも」）、最后剩下的一小截（「思う。」）扣分多
        return abs(m - avg) / avg * 1.5 + ((7 if last else 4) if m <= avg * (0.5 if last else 0.35) else 0)
    best = {0: (0.0, None)}  # 切点 -> (代价, 上一个切点)
    trail = []
    for _ in range(k - 1):
        row = {}
        for p in score:
            opts = [(c + size(p - q) - score[p], q) for q, (c, _) in best.items()
                    if MIN_PIECE <= p - q <= max_chars]
            if opts:
                row[p] = min(opts)
        if not row:
            return None
        trail.append(row)
        best = row
    ends = [(c + size(n - p, True), p) for p, (c, _) in best.items() if MIN_PIECE <= n - p <= max_chars]
    if not ends:
        return None
    cost, last = min(ends)
    cuts = [last]
    for row in reversed(trail[1:]):
        cuts.append(row[cuts[-1]][1])
    return cost, cuts[::-1]


def plain(text):
    """去掉标点：句号全部删掉，逗号和日语顿号换成空格。"""
    text = re.sub(r"[。．]", "", text)
    text = re.sub(r"[，、,]", " ", text)
    return re.sub(r" {2,}", " ", text).strip()


def pieces(s, max_chars=MAX_CHARS):
    """把一句拆成不超过 max_chars 个字的几段，返回 [(起, 止, 开始时间, 结束时间)]，下标对应 s["text"]。

    拆开处的时间用那个字的开始时间（ct），对不上时按字数分摊，并保证每段至少 0.2 秒。
    """
    raw = s["text"]
    lead = len(raw) - len(raw.lstrip())
    text = raw.strip()
    if not text:
        return []
    max_chars = char_limit(text, max_chars)
    times = char_times(raw, s.get("qwen", ""), s.get("ct"))[lead:lead + len(text)]
    spans = split_line(text, times, max_chars)
    a, b = s["a"], s["b"]
    starts = [a]
    for x, _ in spans[1:]:
        guess = a + (b - a) * x / len(text)  # 按字数分摊的时间
        known = times[x] if times[x] is not None else guess
        starts.append(min(max(known, starts[-1] + 0.2), b - 0.2) if b - starts[-1] > 0.4 else guess)
    return [(x + lead, y + lead, t0, t1) for (x, y), t0, t1 in zip(spans, starts, starts[1:] + [b])]


def breaks(s, max_chars=MAX_CHARS):
    """导出时这句在哪些字前面拆开（下标对应 s["text"]），给校对页标出来。和 cues 用同一套切法。"""
    if len(s["text"].strip()) <= char_limit(s["text"], max_chars):
        return []
    return [x for x, _, _, _ in pieces(s, max_chars)[1:]]


def char_limit(text, max_chars):
    """这句每条最多几个字：max_chars 是按中文定的，带假名的（日语）放宽到 JA_RATIO 倍。

    自定义字数时 max_chars 是 (中文, 日语) 两个数，带假名的用后一个。
    """
    if isinstance(max_chars, (tuple, list)):
        return max_chars[1] if KANA_RE.search(text or "") else max_chars[0]
    return int(max_chars * JA_RATIO) if KANA_RE.search(text or "") else max_chars


def _clamp(v, default):
    try:
        return max(CUSTOM_RANGE[0], min(CUSTOM_RANGE[1], int(v)))
    except (TypeError, ValueError):
        return default


def custom_limits(d):
    """自定义的 (中文, 日语) 每条字数；d 是任务或设置。"""
    return _clamp(d.get("line_zh"), CUSTOM_ZH), _clamp(d.get("line_ja"), CUSTOM_JA)


def split_key(job):
    """记在 job["split"] 里：按哪种字数拆过。自定义时带上两个数，改了数也要重拆。"""
    kind = job.get("line_max") or "wide"
    return "custom:%d:%d" % custom_limits(job) if kind == "custom" else kind


def _fs(text, size):
    """日语那行在 ASS 里用小一号的字：返回加在行首的字号标签，中文返回空。"""
    return "{\\fs%d}" % round(size * JA_SCALE) if KANA_RE.search(text or "") else ""


def line_max(job):
    """这个任务导出时每条字幕最多几个字；自定义时是 (中文, 日语)。"""
    if job.get("line_max") == "custom":
        return custom_limits(job)
    return LINE_MAX.get(job.get("line_max") or "wide", MAX_CHARS)


def cues(segments, names=None, no_punct=False, max_chars=MAX_CHARS):
    """把句子排成字幕条。超过 max_chars 个字的句子拆开，按逐字时间（ct）定拆开处的时间，没有逐字时间时按字数分摊。

    names 把说话人编号对应到显示名；no_punct 时去掉标点（见 plain）。
    """
    result = []
    for s in segments:
        who = (names or {}).get(s.get("speaker"), "")
        for x, y, t0, t1 in pieces(s, max_chars):
            piece = s["text"][x:y].strip()
            if piece:
                result.append((t0, t1, plain(piece) if no_punct else piece, who))
    return result


def _tc(t, sep=","):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02}{sep}{ms:03}"


def _ass_tc(t):
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def _tagged(who, t):
    return f"[{who}] {t}" if who else t


def srt(c):
    return "\n".join(f"{i}\n{_tc(a)} --> {_tc(b)}\n{_tagged(w, t)}\n" for i, (a, b, t, w) in enumerate(c, 1))


def vtt(c):
    return "WEBVTT\n\n" + "\n".join(f"{_tc(a, '.')} --> {_tc(b, '.')}\n{f'<v {w}>' if w else ''}{t}\n" for a, b, t, w in c)


def txt(c):
    return "\n".join(f"{w}：{t}" if w else t for _, _, t, w in c) + "\n"


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
ASS_STYLE = "Style: {name},Microsoft YaHei,{size},{color},&H000000FF,&H00303030,&H00000000,0,0,0,0,100,100,0,0,1,2.5,0,2,60,60,{mv},1\n"
ORIG_SIZE = 60
TR_SIZE = 46  # 译文默认比原文小一号
TR_COLOR = "#FFE9A8"  # 译文默认淡黄色，和白色的原文区分开
BOTTOM = 50


def ass_color(hexrgb, fallback="&H00FFFFFF"):
    """#RRGGBB 换成 ASS 的 &H00BBGGRR。"""
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(hexrgb or ""))
    if not m:
        return fallback
    h = m.group(1).upper()
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}"


def ass(c):
    lines = [f"Dialogue: 0,{_ass_tc(a)},{_ass_tc(b)},Default,{w},0,0,0,,{_fs(t, ORIG_SIZE)}{_tagged(w, t)}" for a, b, t, w in c]
    styles = ASS_STYLE.format(name="Default", size=ORIG_SIZE, color="&H00FFFFFF", mv=BOTTOM)
    return ASS_HEAD.format(styles=styles) + "\n".join(lines) + "\n"


WRITERS = {"SRT": (srt, ".srt"), "VTT": (vtt, ".vtt"), "ASS": (ass, ".ass"), "TXT": (txt, ".txt")}
# 不是字幕、只按原文导出的格式：WORDS 逐字时间码（word_times，JSON）
EXTRA_WRITERS = {"WORDS": (None, ".words.json")}


# ---------- 双语字幕 ----------
# 一个“单位”是一段译文和它对应的原文字幕条：(原文各条 [(起, 止, 文字, 说话人)], 译文, 译文起, 译文止, 只出一行)。
# 译文分好段时每条字幕一个单位；整句译文挂在第一条上（tr_whole）时整句一个单位，译文跨这句的全部时间。
# 已经是目标语言、原样保留的句子（tr_st == keep）只出一行。

def units(segments, names=None, no_punct=False, max_chars=MAX_CHARS):
    out = []
    i = 0
    while i < len(segments):
        s = segments[i]
        group = [s]
        if s.get("tr_whole") and s.get("src"):
            while i + len(group) < len(segments) and segments[i + len(group)].get("src") == s["src"]:
                group.append(segments[i + len(group)])
        i += len(group)
        orig = cues(group, names, no_punct, max_chars)
        if not orig:
            continue
        tr = str(s.get("tr") or "").strip()
        if no_punct and tr:
            tr = plain(tr)
        out.append((orig, tr, orig[0][0], orig[-1][1], s.get("tr_st") == "keep"))
    return out


def _pair(orig, tr, single, top):
    """一条字幕里的两行：top 是 tr 时译文在上。没有译文或原样保留时只有原文一行。"""
    if single or not tr:
        return [orig]
    return [tr, orig] if top == "tr" else [orig, tr]


def bi_cues(us, top="orig"):
    """SRT / VTT 用：每条原文字幕带上它的译文，写成两行。整句译文的单位里每条都带整句译文。"""
    return [(a, b, "\n".join(_pair(t, tr, single, top)), w) for orig, tr, _, _, single in us for a, b, t, w in orig]


def tr_cues(us):
    """只导出译文：每个单位一条，原样保留的句子用原文。"""
    out = []
    for orig, tr, a, b, single in us:
        text = orig_text(orig) if single else tr
        if text:
            out.append((a, b, text, orig[0][3]))
    return out


def orig_text(orig):
    return "".join(t for _, _, t, _ in orig)


def bi_txt(us, top="orig"):
    out = []
    for orig, tr, _, _, single in us:
        who = orig[0][3]
        text = orig_text(orig)
        for line in _pair(text, tr, single, top):
            out.append(f"{who}：{line}" if who else line)
    return "\n".join(out) + "\n"


def bi_ass(us, top="orig", tr_size=TR_SIZE, tr_color=TR_COLOR):
    """原文和译文各一种样式，各自按自己的时间出现；上面那行的底边距让出下面那行的高度。"""
    tr_size = int(tr_size or TR_SIZE)
    low, high = BOTTOM, BOTTOM + int((tr_size if top == "orig" else ORIG_SIZE) * 1.25)
    styles = ASS_STYLE.format(name="Default", size=ORIG_SIZE, color="&H00FFFFFF", mv=high if top == "orig" else low)
    styles += ASS_STYLE.format(name="Trans", size=tr_size, color=ass_color(tr_color), mv=low if top == "orig" else high)
    lines = []
    for orig, tr, a, b, single in us:
        for x, y, t, w in orig:
            # 只出一行的句子放在下面那行的位置
            mv = low if (single or not tr) and top == "orig" else 0
            lines.append(f"Dialogue: 0,{_ass_tc(x)},{_ass_tc(y)},Default,{w},0,0,{mv},,{_fs(t, ORIG_SIZE)}{_tagged(w, t)}")
        if tr and not single:
            lines.append(f"Dialogue: 0,{_ass_tc(a)},{_ass_tc(b)},Trans,{orig[0][3]},0,0,0,,{_fs(tr, tr_size)}{tr}")
    return ASS_HEAD.format(styles=styles) + "\n".join(lines) + "\n"


def has_translation(job):
    return any("tr" in s for s in job.get("segments", []))


def render(job, fmt, content="orig"):
    """一种格式的全文。content：orig 只要原文、both 双语、tr 只要译文。"""
    if fmt == "WORDS":
        return word_times(job)
    names = job.get("speakers") if job.get("speaker_tags") else None
    nop, n = job.get("no_punct", False), line_max(job)
    if content == "orig" or not has_translation(job):
        return WRITERS[fmt][0](cues(job["segments"], names, nop, n))
    us = units(job["segments"], names, nop, n)
    top = job.get("tr_top", "orig")
    if content == "tr":
        return WRITERS[fmt][0](tr_cues(us))
    if fmt == "ASS":
        return bi_ass(us, top, job.get("tr_size", TR_SIZE), job.get("tr_color", TR_COLOR))
    if fmt == "TXT":
        return bi_txt(us, top)
    return WRITERS[fmt][0](bi_cues(us, top))


def _token_kind(c):
    """逐字时间里怎么分：英文字母和数字连着的算一个词，标点和空白不单独列，其他（汉字、假名）一个字一个。"""
    if c.isspace() or not c.isalnum() and c not in "々〆ヶー":
        return "punct"
    return "latin" if c.isascii() else "char"


def word_times(job):
    """逐字时间码（导出格式 WORDS）：每条字幕的每个字（英文单词、数字算一个）的起止时间，JSON。

    时间来自对齐模型（ct，和 qwen 逐字对应，改过的文字按 char_times 对回去）；对不上的字在前后两个有时间的字之间
    按字数均分，标 "est": true。结束时间是下一个字的开始，最后一个字到这条字幕的出点。
    """
    import json
    out = []
    for s in job["segments"]:
        text, a, b = s.get("text") or "", float(s["a"]), float(s["b"])
        times = char_times(text, s.get("qwen") or "", s.get("ct") or [])
        # 词（起点下标、文字）
        toks, i = [], 0
        while i < len(text):
            k = _token_kind(text[i])
            if k == "punct":
                if toks:  # 标点跟在前一个字后面，不单独计时
                    toks[-1][1] += text[i]
                i += 1
                continue
            j = i + 1
            if k == "latin":
                while j < len(text) and _token_kind(text[j]) == "latin":
                    j += 1
            toks.append([i, text[i:j]])
            i = j
        starts = [times[p] for p, _ in toks]
        starts = [t if t is not None and a - 0.05 <= t <= b + 0.05 else None for t in starts]
        est = [t is None for t in starts]
        # 对不上的按字数在前后有时间的字之间均分
        n = len(starts)
        k = 0
        while k < n:
            if starts[k] is not None:
                k += 1
                continue
            j = k
            while j < n and starts[j] is None:
                j += 1
            # 前面有带时间的字时从它之后排起（skip=1），没有时第一个字就在入点
            lo, skip = (starts[k - 1], 1) if k else (a, 0)
            hi = starts[j] if j < n else b
            step = max(0.0, hi - lo) / (j - k + skip)
            for m in range(k, j):
                starts[m] = lo + step * (m - k + skip)
            k = j
        for m in range(1, n):  # 时间不往回走
            starts[m] = max(starts[m], starts[m - 1])
        ws = []
        for m, (_, t) in enumerate(toks):
            end = starts[m + 1] if m + 1 < n else b
            w = {"text": t, "start": round(starts[m], 2), "end": round(max(end, starts[m]), 2)}
            if est[m]:
                w["est"] = True
            ws.append(w)
        row = {"id": s["id"], "start": round(a, 2), "end": round(b, 2), "text": text, "words": ws}
        if s.get("speaker"):  # 没开说话人区分时是空的，不写
            row["speaker"] = s["speaker"]
        out.append(row)
    return json.dumps({"source": job.get("name") or Path(job["source"]).name, "duration": job.get("duration"),
                       "note": "start / end 是秒；est 表示这个字没有对齐时间，是按字数估的", "segments": out},
                      ensure_ascii=False, indent=1)


# 源文件所在的文件夹写不进去时（比如在 Program Files 里、文件夹被删了），改存到这里
FALLBACK = Path(os.environ.get("USERPROFILE", Path.home())) / "Documents" / "字幕对照组"


def _free_path(path):
    """不覆盖不是这个任务写的文件。"""
    if not path.exists():
        return path
    n = 2
    while True:
        p = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not p.exists():
            return p
        n += 1


def _target(src, ext, content, job):
    """导出文件名：原文是 视频名.srt，双语是 视频名.双语.srt，只要译文是 视频名.中文.srt / 视频名.日语.srt。"""
    if content == "both":
        return src.with_name(src.stem + ".双语" + ext)
    if content == "tr":
        return src.with_name(src.stem + "." + {"zh": "中文", "ja": "日语"}.get(job.get("tr_lang"), "译文") + ext)
    return src.with_suffix(ext)


def export(job, formats, content=None, out_dir=None):
    """写出各格式的字幕，返回写好的路径。优先写在源文件旁边（给了 out_dir 时写在那里），写不进去就写到 FALLBACK。

    content 是 orig / both / tr，不给时用任务里记的 tr_export（没有译文时总是原文）。
    """
    src = Path(job["source"])
    if job.get("name"):  # 历史页改过名字时按新名字导出（实时转写的录音名是时间码），仍写在源文件旁边
        src = src.with_name(Path(job["name"]).stem + src.suffix)
    if out_dir:  # 命令行指定的输出文件夹
        out_dir = Path(out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        src = out_dir / src.name
    content = content or job.get("tr_export") or "both"
    if not has_translation(job):
        content = "orig"
    known = job.setdefault("exports", {})
    written = []
    for fmt in formats:
        ext = (WRITERS.get(fmt) or EXTRA_WRITERS[fmt])[1]
        c = "orig" if fmt in EXTRA_WRITERS else content
        slot = fmt if c == "orig" else f"{fmt}:{c}"
        if out_dir:  # 每个文件夹各记各的：同一个任务导出到别处时不覆盖源文件旁边那份，反过来也一样
            slot += "@" + str(out_dir)
        path = Path(known[slot]) if slot in known else _free_path(_target(src, ext, c, job))
        text, enc = render(job, fmt, c), "utf-8-sig" if fmt in ("SRT", "ASS") else "utf-8"  # SRT 和 ASS 带 BOM，不少 Windows 播放器没有它会读错
        try:
            path.write_text(text, encoding=enc)
        except OSError:
            FALLBACK.mkdir(parents=True, exist_ok=True)
            path = _free_path(FALLBACK / _target(Path(src.name), ext, c, job).name)
            path.write_text(text, encoding=enc)
        known[slot] = str(path)
        written.append(str(path))
    return written
