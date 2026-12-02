"""校对页按导出的样子拆好字幕条：长句按每条字数拆成几条，各自有文字、时间和各模型的写法。

改了每条字数时，先把同一句拆出来的几条（src 相同）拼回原句，再按新的字数重新拆。
"""
import difflib
import uuid

from . import sentences, subtitles, translate

ORDER = ("ask", "fix", "raw", "keep", "ok")  # 拼回原句时，状态取最需要注意的那个


def _rank(status):
    return ORDER.index(status) if status in ORDER else ORDER.index("raw")


def _ct(s):
    """和 qwen 逐字对应的开始时间，长度不够的补 None。"""
    q = s.get("qwen", "")
    return ((s.get("ct") or []) + [None] * len(q))[:len(q)]


def merge(group):
    """把同一句拆出来的几条拼回去。"""
    s = dict(group[0])
    s.pop("tr_whole", None)
    if len(group) == 1:
        return s
    s.update(translate.merged_fields(group))  # 译文也拼回整句
    s["text"] = "".join(x["text"] for x in group)
    s["qwen"] = "".join(x.get("qwen", "") for x in group)
    if any(x.get("ct") for x in group):
        s["ct"] = [t for x in group for t in _ct(x)]
    s["b"] = group[-1]["b"]
    full = group[0].get("full") or {}  # 拆开前各模型的整句写法，拼回时原样还原，不受切分误差影响
    for f in sentences.OTHERS:
        s[f] = full.get(f, "".join(x.get(f, "") for x in group))
    alts = [a for x in group for a in x.get("alts") or []]
    if alts:
        s["alts"] = alts
    s["status"] = min((x.get("status", "raw") for x in group), key=_rank)
    s["why"] = "；".join(dict.fromkeys(x["why"] for x in group if x.get("why")))
    s["extra"] = all(x.get("extra") for x in group)
    if not s["extra"]:
        s.pop("extra")
    return s


def _qpos(text, qwen):
    """文字里每个下标对到 qwen 里的下标（长度 len(text)+1，单调不减）。"""
    pos = [None] * (len(text) + 1)
    for b in difflib.SequenceMatcher(None, qwen, text, autojunk=False).get_matching_blocks():
        for k in range(b.size):
            pos[b.b + k] = b.a + k
    pos[len(text)] = len(qwen)
    for i in range(len(text) - 1, -1, -1):  # 对不上的字跟着后面第一个对得上的字
        if pos[i] is None:
            pos[i] = pos[i + 1]
    pos[0] = 0
    for i in range(1, len(pos)):
        pos[i] = max(pos[i], pos[i - 1])
    return pos


def split(s, max_chars):
    """按每条字数拆开一句；不用拆时原样返回。"""
    parts = subtitles.pieces(s, max_chars)
    if len(parts) <= 1:
        s.pop("full", None)
        s.pop("src", None)
        s.pop("tr_whole", None)
        return [s]
    text, qwen = s["text"], s.get("qwen", "")
    pos = _qpos(text, qwen)
    qspans = [(pos[x], pos[y]) for x, y, _, _ in parts]
    qspans[0] = (0, qspans[0][1])
    qspans[-1] = (qspans[-1][0], len(qwen))
    ct = _ct(s) if s.get("ct") else None
    full = {f: s[f] for f in sentences.OTHERS if s.get(f)}
    cut = {f: sentences.cut_at(qspans, qwen, t) if qwen else [] for f, t in full.items()}
    src = s.get("src") or uuid.uuid4().hex[:8]
    out = []
    for k, ((x, y, t0, t1), (q0, q1)) in enumerate(zip(parts, qspans)):
        p = {key: v for key, v in s.items() if key not in ("alts", "full")}
        p.update(text=text[x:y].strip(), qwen=qwen[q0:q1], a=round(t0, 3), b=round(t1, 3), src=src)
        if ct is not None:
            p["ct"] = ct[q0:q1]
        for f in sentences.OTHERS:
            got = cut.get(f) or []
            # 切不开（比如 Qwen 一栏为空的补插段）时，整句写法放在第一条
            p[f] = got[k] if any(got) else (full.get(f, "") if k == 0 else "")
        if k == 0:
            p["full"] = full
            if s.get("alts"):
                p["alts"] = s["alts"]
        out.append(p)
    translate.resplit_fields(out, s)  # 整句译文按新拆出的条数重新分段
    return out


def resplit(segs, max_chars):
    """把整个任务按 max_chars 重新拆一遍，返回重新编号的句子。"""
    out = [p for g in translate.groups(segs) for p in split(merge(g), max_chars) if p["text"]]
    for n, s in enumerate(out, 1):
        s["id"] = n
    return out


def ensure(job):
    """任务还没按现在的每条字数拆过时拆一遍，返回有没有改动。"""
    kind = subtitles.split_key(job)
    if job.get("split") == kind:
        return False
    job["segments"] = resplit(job["segments"], subtitles.line_max(job))
    job["split"] = kind
    return True


# ---------- 校对页手动改断句：合并两条、把一条拆成两条 ----------
# 同一句拆出来的几条（src 相同、相邻）算一组，组就是一句话。合并跨两组时两句并成一句；
# 拆开一条时，这一句在拆开处断成两句。改完整个任务按位置重新编号（renumber）。

def renumber(segs):
    for n, s in enumerate(segs, 1):
        s["id"] = n


def _group_at(segs, i):
    """第 i 条所在那组在 segs 里的 [起, 止)。"""
    a = b = i
    src = segs[i].get("src")
    if src:
        while a > 0 and segs[a - 1].get("src") == src:
            a -= 1
        while b + 1 < len(segs) and segs[b + 1].get("src") == src:
            b += 1
    return a, b + 1


def _full_of(group):
    """一组里各模型的整句写法：拆开前存在第一条的 full 里，没有就把各条拼起来。"""
    full = group[0].get("full")
    if full and len(group) > 1:
        return {f: full.get(f, "") for f in sentences.OTHERS}
    return {f: "".join(x.get(f, "") for x in group) for f in sentences.OTHERS}


def _seal(group, src=None):
    """给一组定好 src 和第一条的 full（只有一条时去掉，各模型写法就在这条上）。"""
    if len(group) == 1:
        for k in ("src", "full", "tr_whole"):
            group[0].pop(k, None)
        return
    src = src or uuid.uuid4().hex[:8]
    for x in group:
        x["src"] = src
        x.pop("full", None)
    group[0]["full"] = {f: t for f, t in {f: "".join(x.get(f, "") for x in group) for f in sentences.OTHERS}.items() if t}


def _join_text(a, b):
    """两段文字接起来：英文单词、数字之间加一个空格，中日文直接相连。"""
    a, b = a.rstrip(), b.lstrip()
    if a and b and a[-1].isascii() and a[-1].isalnum() and b[0].isascii() and b[0].isalnum():
        return a + " " + b
    return a + b


def _tr_info(group):
    """一组原来的译文情况。"""
    return {"has": translate.has_tr(group), "keep": group[0].get("tr_st") == "keep",
            "stale": translate.stale(group), "whole": bool(group[0].get("tr_whole")) and len(group) > 1,
            "full": translate.full_tr(group), "src": group[0].get("tr_src"),
            "st": [x.get("tr_st") for x in group], "by": group[0].get("tr_by"),
            "why": [x.get("tr_why") for x in group if x.get("tr_why")]}


def _set_tr(group, info, parts, whole, extra_why=""):
    """改断句后给新的一组放译文。info 是原来几组的情况（列表），parts 是每条的译文（对不上时为 None）。"""
    if not any(i["has"] for i in info):
        translate.clear(group)
        return
    if all(i["keep"] for i in info):
        translate.keep_original(group)
        return
    translate.place(group, whole, parts)
    sts = [st for i in info for st in i["st"] if st]
    why = list(dict.fromkeys([w for i in info for w in i["why"]] + ([extra_why] if extra_why else [])))
    st = "ask" if extra_why or "ask" in sts else "user" if "user" in sts else next((i["st"][0] for i in info if i["has"]), "ok")
    stale = any(i["stale"] for i in info)
    by = next((i["by"] for i in info if i["has"] and i["by"] != "keep"), None) or "user"
    for x in group:
        x.update(tr_by=by, tr_st=st, tr_why="；".join(why),
                 # 原来就需要重翻的，改完照样需要重翻：留一个对不上的指纹
                 tr_src=next(i["src"] for i in info if i["stale"]) if stale else translate.fp(translate.full_text(group)))


def join(segs, i):
    """把第 i 条和第 i+1 条合成一条，返回 (起, 原来那几条, 新的几条)：segs[起:起+len(新的几条)] 是改过的部分。"""
    if not 0 <= i < len(segs) - 1:
        raise ValueError("后面没有可以合并的字幕")
    a0, a1 = _group_at(segs, i)
    b0, b1 = _group_at(segs, i + 1)
    old = [dict(x) for x in segs[a0:b1]]
    groups = [segs[a0:a1]] + ([segs[b0:b1]] if b0 != a0 else [])
    info = [_tr_info(g) for g in groups]
    fulls = [_full_of(g) for g in groups]
    A, B = segs[i], segs[i + 1]
    m = dict(A)
    m.update(text=_join_text(A.get("text", ""), B.get("text", "")), qwen=A.get("qwen", "") + B.get("qwen", ""), b=B["b"])
    if A.get("ct") or B.get("ct"):
        m["ct"] = _ct(A) + _ct(B)
    for f in sentences.OTHERS:
        m[f] = _join_text(A.get(f, ""), B.get(f, ""))
    alts = (A.get("alts") or []) + (B.get("alts") or [])
    if alts:
        m["alts"] = alts
    m["status"] = min((A.get("status", "raw"), B.get("status", "raw")), key=_rank)
    m["why"] = "；".join(dict.fromkeys(x["why"] for x in (A, B) if x.get("why")))
    if not (A.get("extra") and B.get("extra")):
        m.pop("extra", None)
    # 每条的译文：都是按条分好的就接起来，整句挂在第一条上的交给 place 重新分
    trs = None if any(x["whole"] for x in info) else [x.get("tr", "") for x in segs[a0:i]] + [A.get("tr", "") + B.get("tr", "")] + [x.get("tr", "") for x in segs[i + 2:b1]]
    group = segs[a0:i] + [m] + segs[i + 2:b1]
    _seal(group, A.get("src"))
    if len(group) > 1:  # 整句写法用拆开前存下的，不用各条拼起来的
        group[0]["full"] = {f: t for f, t in {f: _join_text(*(fl[f] for fl in fulls)) if len(fulls) > 1 else fulls[0][f] for f in sentences.OTHERS}.items() if t}
    else:
        for f in sentences.OTHERS:
            m[f] = _join_text(*(fl[f] for fl in fulls)) if len(fulls) > 1 else fulls[0][f]
    whole = "".join(i_["full"] if not i_["keep"] else translate.full_text(g) for i_, g in zip(info, [old[: a1 - a0], old[b0 - a0:]] if len(info) > 1 else [old]))
    missing = "合并进来的一句还没有翻译" if any(i_["has"] for i_ in info) and not all(i_["has"] for i_ in info) else ""
    _set_tr(group, info, trs, whole, missing)
    segs[a0:b1] = group
    renumber(segs)
    return a0, old, group


def cut(segs, i, k):
    """在第 i 条文字的第 k 个字前面拆开，这句话在这里断成两句。返回值和 join 一样。"""
    s = segs[i]
    text = s.get("text", "")
    while 0 < k < len(text) and text[k] in translate.CUT_AFTER:  # 拆开处的标点、右括号留在前一条，不放在下一条开头
        k += 1
    if not 0 < k < len(text) or not text[:k].strip() or not text[k:].strip():
        raise ValueError("光标要放在文字中间，前后都要有字")
    if s["b"] - s["a"] < 0.4:
        raise ValueError("这一条太短，拆不开（每条至少 0.2 秒）")
    g0, g1 = _group_at(segs, i)
    old = [dict(x) for x in segs[g0:g1]]
    group = segs[g0:g1]
    info = _tr_info(group)
    qwen = s.get("qwen", "")
    q = _qpos(text, qwen)[k] if qwen else 0
    # 拆开处的时间：这个字的开始时间，对不上时按字数分摊
    times = subtitles.char_times(text, qwen, s.get("ct"))
    t = times[k] if times[k] is not None else s["a"] + (s["b"] - s["a"]) * k / len(text)
    t = round(min(max(t, s["a"] + 0.2), s["b"] - 0.2), 3)
    la, lb = dict(s), dict(s)
    la.update(text=text[:k].rstrip(), qwen=qwen[:q], b=t)
    lb.update(text=text[k:].lstrip(), qwen=qwen[q:], a=t)
    lb.pop("alts", None)
    if s.get("ct"):
        ct = _ct(s)
        la["ct"], lb["ct"] = ct[:q], ct[q:]
    j = i - g0
    for f in sentences.OTHERS:
        # 只有一条的句子，整句写法就是这条的；拆成两句后各自在 qwen 的切点处切开
        t_ = s.get(f, "")
        got = sentences.cut_at([(0, q), (q, len(qwen))], qwen, t_) if qwen and t_ else []
        la[f], lb[f] = got if any(got) else (t_, "")
    # 译文：这条自己的那段在标点处按字数切开，切不开就硬切，再不行留在前一条
    parts = None
    tr = s.get("tr", "")
    w = [len(translate.plain(la["text"])), len(translate.plain(lb["text"]))]
    if info["has"] and not info["keep"] and not info["whole"] and translate.plain(tr):
        parts = translate.split_parts(tr, w) or translate.force_parts(tr, w) or [tr, ""]
        la["tr"], lb["tr"] = parts[0].strip(), parts[1].strip()
    g1_, g2_ = group[:j] + [la], [lb] + group[j + 1:]
    _seal(g1_, s.get("src"))
    _seal(g2_)
    why = "断句改了，译文按字数分开，请检查" if info["has"] and not info["keep"] and (translate.plain(tr) or info["whole"]) else ""
    if info["whole"]:  # 整句译文挂在第一条上：先在两句之间分开
        tw = [len(translate.plain(translate.full_text(g))) for g in (g1_, g2_)]
        halves = translate.split_parts(info["full"], tw) or translate.force_parts(info["full"], tw) or [info["full"], ""]
        _set_tr(g1_, [info], None, halves[0].strip(), why)
        _set_tr(g2_, [info], None, halves[1].strip(), why)
    else:
        for g in (g1_, g2_):
            ps = [x.get("tr", "") for x in g]
            _set_tr(g, [info], ps, "".join(ps), why)
    new = g1_ + g2_
    segs[g0:g1] = new
    renumber(segs)
    return g0, old, new
