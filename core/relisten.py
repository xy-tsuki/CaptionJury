"""局部重听（issue #24）：只把选中的几条字幕或一段时间重新识别一遍，结果作为候选保存，用户比对后再决定是否采用。

- 范围：几条相邻字幕（按编号），或一段时间（波形上框选）。按时间选时，和范围重叠超过自己一半的字幕算选中。
- 模型：本机装好的识别模型（Qwen 1.7B / 0.6B、SenseVoice、MiMo、Whisper）或填了密钥的云端转写。
  有逐字时间的模型（Qwen 带对齐、SenseVoice）前后各多听 pad 秒当上下文，识别完按时间只留范围内的字；
  没有逐字时间的只听范围本身（多听的部分剪不掉）。
- 候选存在任务的 relisten 列表里（关掉、重新打开任务照样能比对），记着范围、模型、识别结果、当时的原稿。
- 采用：只改选中的那几条的文字（时间不动，所以手调过的时间点不受影响），选中范围外的字幕一条都不碰；
  范围里没有字幕（主模型漏听的一段）时插一条新的，时间夹在前后两条之间。原文变了，译文的过期标记照旧（translate.stale）。
"""
import difflib
import io
import json
import subprocess
import time
import uuid
import wave
from pathlib import Path

from . import deepseek, lines, models, platform, runtime, sentences, store, translate, usage

LOCAL = ("qwen", "qwen06", "sensevoice", "mimo", "whisper")
PAD = 1.0  # 默认前后各多听几秒
PAD_MAX = 5.0
SPAN_MAX = 120.0  # 一次最多重听多长（秒）
COVER = 0.5  # 按时间选时，和范围重叠超过自己这么多的字幕算选中
NEW_GAP = 0.8  # 识别出的字离所有选中的字幕都这么远时，算作主模型漏掉的一段，插成新的一条
WHY = "局部重听（{}）"
BREAKS = set(sentences.ENDS + sentences.CLOSERS + sentences.COMMAS + "?!.,。 　")


class Cancelled(Exception):
    pass


def label(name):
    m = models.MODELS[name]
    return m.get("short", m["label"])


def choices(cfg):
    """能用来重听的模型：本机装好的和填了密钥的云端转写。"""
    out = []
    for name in dict.fromkeys(LOCAL + models.BACKUPS):
        if name not in models.MODELS:
            continue
        if name == "sensevoice":
            from . import sensevoice
            ok = models.installed(cfg, name) and sensevoice.available()
        else:
            ok = models.installed(cfg, name)
        if ok:
            out.append({"key": name, "label": models.MODELS[name]["label"], "short": label(name),
                        "cloud": bool(models.MODELS[name].get("cloud")), "timed": timed(cfg, name)})
    return out


def timed(cfg, name):
    """这个模型给不给逐字时间（给的才能多听前后文再剪掉）。"""
    if name == "sensevoice":
        return True
    return name in ("qwen", "qwen06") and Path(cfg.get("aligner_model") or "").is_file()


# ---------- 范围 ----------
def covered(segs, a, b):
    """和 [a, b] 重叠超过自己一半的字幕在 segs 里的下标（连续的一段）。"""
    out = []
    for i, s in enumerate(segs):
        lap = min(b, s["b"]) - max(a, s["a"])
        if lap > 0 and lap >= COVER * max(s["b"] - s["a"], 0.01):
            out.append(i)
    return out


def plan(job, ids=None, t0=None, t1=None):
    """定好重听的范围：返回 {"a", "b", "ids"}。ids 是几条相邻字幕的编号；否则用 t0、t1（秒）。不合理时抛 ValueError。"""
    segs = job["segments"]
    dur = job.get("duration") or (segs[-1]["b"] if segs else 0)
    if ids:
        ids = sorted({int(i) for i in ids})
        pos = {s["id"]: k for k, s in enumerate(segs)}
        missing = [i for i in ids if i not in pos]
        if missing:
            raise ValueError(f"找不到第 {missing[0]} 条字幕")
        ks = [pos[i] for i in ids]
        if ks != list(range(ks[0], ks[-1] + 1)):
            raise ValueError("只能选相邻的几条字幕")
        a, b = segs[ks[0]]["a"], segs[ks[-1]]["b"]
    else:
        if t0 is None or t1 is None:
            raise ValueError("要给字幕编号或起止时间")
        a, b = max(0.0, float(t0)), min(float(t1), dur or float(t1))
        if b - a < 0.2:
            raise ValueError("选的时间太短")
        ids = [segs[k]["id"] for k in covered(segs, a, b)]
    if b - a > SPAN_MAX:
        raise ValueError(f"一次最多重听 {int(SPAN_MAX)} 秒，请选短一点")
    return {"a": round(a, 3), "b": round(b, 3), "ids": ids}


def lang_of(job, segs):
    """这段用什么语言识别：选中的句子都是一种语言时用它；混说时 Qwen 用 zh（和流水线一样），其他模型自己判断。"""
    langs = {s.get("lang") for s in segs} - {None, ""}
    if len(langs) == 1:
        return langs.pop()
    return {"zh": "zh", "ja": "ja"}.get(job.get("lang"), "mix")


# ---------- 识别 ----------
def _wav_bytes(path, a, b):
    with wave.open(str(path)) as w:
        sr = w.getframerate()
        w.setpos(min(int(a * sr), w.getnframes()))
        frames = w.readframes(max(0, int((b - a) * sr)))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as o:
            o.setnchannels(w.getnchannels())
            o.setsampwidth(w.getsampwidth())
            o.setframerate(sr)
            o.writeframes(frames)
    return buf.getvalue()


def trim(text, words, a, b):
    """只留时间在 [a, b) 里的字（words 是绝对时间，单位百分之一秒）。没有时间的字（标点）跟着前一个字，
    开头的跟着后面第一个有时间的字。返回 (文字, 每个字的开始时间或 None)。"""
    times = sentences.char_times(text, words)
    inside = [None if t is None else a - 0.05 <= t[0] < b for t in times]
    nxt = None
    for i in range(len(inside) - 1, -1, -1):  # 先从后往前填：开头的标点看后面
        if inside[i] is None:
            inside[i] = nxt
        else:
            nxt = inside[i]
    prev = None
    keep, ct = [], []
    for i, (c, t) in enumerate(zip(text, times)):
        if times[i] is None and prev is not None:
            ok = prev  # 标点跟着前一个字
        else:
            ok = inside[i]
        if times[i] is not None:
            prev = inside[i]
        if ok or ok is None and not words:
            keep.append(c)
            ct.append(round(t[0], 2) if t is not None else None)
    joined = "".join(keep)
    out = joined.strip()
    lead = len(joined) - len(joined.lstrip())
    return out, ct[lead:lead + len(out)]


class Runner:
    """跑一次重听。cancel() 可以从别的线程调。"""

    def __init__(self):
        self.proc = None
        self.stopped = False

    def cancel(self):
        self.stopped = True
        p = self.proc
        if p and p.poll() is None:
            p.kill()

    def _check(self):
        if self.stopped:
            raise Cancelled()

    def run(self, cfg, job, name, a, b, pad=PAD):
        """识别 [a, b]，返回 {"text", "ct", "pad", "usage"}。"""
        if name not in models.MODELS:
            raise ValueError(f"没有这个模型：{name}")
        if not any(c["key"] == name for c in choices(cfg)):
            raise ValueError(f"{models.MODELS[name]['label']} 没有安装（云端的要先在设置里填密钥）")
        d = store.JOBS / job["id"]
        audio = d / "audio.wav"
        if not audio.is_file():
            raise ValueError("这个任务的音频不在了，没法重听")
        segs = [s for s in job["segments"] if min(b, s["b"]) - max(a, s["a"]) > 0]
        lang = lang_of(job, segs)
        has_t = timed(cfg, name)
        pad = min(max(float(pad or 0), 0.0), PAD_MAX) if has_t else 0.0
        dur = job.get("duration") or b
        p0, p1 = max(0.0, a - pad), min(dur, b + pad)
        terms = list(dict.fromkeys(deepseek.glossary(cfg) + list(job.get("terms") or [])))
        self._check()
        used = None
        if models.MODELS[name].get("cloud"):
            text, words, used = self._cloud(cfg, job, name, audio, p0, p1, terms)
        elif name == "sensevoice":
            text, words = self._sensevoice(cfg, audio, p0, p1, lang)
        else:
            text, words = self._crispasr(cfg, d, name, audio, p0, p1, lang, terms, has_t)
        self._check()
        if has_t and words:
            text, ct = trim(text, words, a, b)
        else:
            text, ct = text.strip(), []
        return {"text": text, "ct": ct, "pad": pad if has_t and words else 0.0, "lang": lang, "usage": used}

    def _crispasr(self, cfg, d, name, audio, p0, p1, lang, terms, has_t):
        from .pipeline import _echoes, _hint  # 流水线里给 Qwen 的提示写法和回声过滤
        rt = runtime.pick(cfg, None, name)
        tag = uuid.uuid4().hex[:6]
        wav, out = d / f"relisten_{tag}.wav", d / f"relisten_{tag}"
        wav.write_bytes(_wav_bytes(audio, p0, p1))
        cmd = [str(runtime.exe(cfg, rt["key"])), "--gpu-backend", rt["backend"]]
        if rt["device"] is not None:
            cmd += ["-dev", str(rt["device"])]
        if not rt["gpu"]:
            cmd += ["-t", str(runtime.threads())]
        qwen = name in ("qwen", "qwen06")
        crisp_lang = lang if lang in ("zh", "ja") else ("zh" if qwen else "auto")
        cmd += models.args(cfg, name) + ["-f", wav.name, "-l", crisp_lang, "-ojf", "-of", out.name]
        hint = _hint(terms) if qwen else ""
        if qwen and has_t:
            cmd += ["-am", cfg["aligner_model"]]
        if hint:
            cmd += ["--context", hint]
        try:
            self._check()
            self.proc = subprocess.Popen(cmd, cwd=d, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **platform.SUBPROCESS_KW)
            _, err = self.proc.communicate()
            code = self.proc.returncode
            self.proc = None
            self._check()
            if code:
                tail = err.decode("utf-8", "replace").splitlines()[-40:]
                why = runtime.failure(code, tail)
                raise RuntimeError(f"重听失败（{code}）：" + (f"{rt['label']} {why}" if why else " / ".join(x for x in tail[-3:] if x)[:300]))
            res = json.loads((d / (out.name + ".json")).read_text(encoding="utf-8"))["transcription"]
        finally:
            wav.unlink(missing_ok=True)
            (d / (out.name + ".json")).unlink(missing_ok=True)
        text, words = "", []
        for r in res:
            if hint and _echoes(r["text"], hint):  # 近乎静音时 Qwen 会把提示读出来
                continue
            text += r["text"] if qwen else sentences.squash_repeats(r["text"])
            # 切出来的这段从 0 秒算起，换成整段录音里的时间
            words += [dict(w, t0=w["t0"] + round(p0 * 100), t1=w["t1"] + round(p0 * 100)) for w in r.get("words", [])
                      if w.get("t0", -1) >= 0]
        return text, words

    def _sensevoice(self, cfg, audio, p0, p1, lang):
        from . import sensevoice
        rec = sensevoice.Recognizer(cfg["sensevoice_model"], cfg["sensevoice_tokens"], runtime.threads(), lang)
        data = sensevoice.read_wav(audio)
        return rec.transcribe(sensevoice.piece(data, p0, p1), p0, p1)

    def _cloud(self, cfg, job, name, audio, p0, p1, terms):
        from . import cloud_asr
        svc = models.MODELS[name]["cloud"]
        with cloud_asr.client() as c:
            text, use = cloud_asr.transcribe(c, cfg, svc, _wav_bytes(audio, p0, p1), terms, Path(job["name"]).stem)
        prov, model, _ = cloud_asr.SERVICES[svc]
        meter = usage.Meter(prices=cfg.get("prices"))
        meter.add_audio(prov, model, "asr", p1 - p0, use)
        return text, [], meter.summary()


# ---------- 候选 ----------
def add(job, rng, name, got):
    """把识别结果作为候选存进任务（job["relisten"]），返回这条候选。"""
    segs = [s for s in job["segments"] if s["id"] in set(rng["ids"])]
    cand = {
        "id": uuid.uuid4().hex[:8], "a": rng["a"], "b": rng["b"], "ids": list(rng["ids"]),
        "model": name, "label": label(name), "text": got["text"], "ct": got.get("ct") or [], "pad": got.get("pad", 0.0),
        "lang": got.get("lang"), "orig": "".join(s["text"] for s in segs), "created": time.time(), "state": "new",
    }
    job.setdefault("relisten", []).append(cand)
    if got.get("usage"):
        job["usage"] = usage.merge(job.get("usage"), got["usage"])
    return cand


def find(job, cid):
    c = next((x for x in job.get("relisten") or [] if x["id"] == cid), None)
    if c is None:
        raise ValueError(f"找不到这条重听结果：{cid}")
    return c


def view(job, c):
    """给界面和命令行看的一条候选：附上现在的原稿（采用前可能被用户改过），和这段现在对应哪几条。"""
    segs = job["segments"]
    ks = covered(segs, c["a"], c["b"])
    return {k: v for k, v in c.items() if k != "ct"} | {
        "now": "".join(segs[k]["text"] for k in ks), "now_ids": [segs[k]["id"] for k in ks]}


def split_like(parts, text):
    """把 text 按 parts（原来各条的文字）的分界分成同样多段：分界按文字对齐找对应位置，对不上的按字数比例。"""
    if len(parts) <= 1:
        return [text]
    old = "".join(parts)
    bounds, n = [], 0
    for p in parts[:-1]:
        n += len(p)
        bounds.append(n)
    # 原稿的每个下标对到新文字里的下标
    pos = [None] * (len(old) + 1)
    for blk in difflib.SequenceMatcher(None, old, text, autojunk=False).get_matching_blocks():
        for k in range(blk.size + 1):
            if blk.a + k <= len(old) and pos[blk.a + k] is None:  # 两段对上的文字之间插进来的字算前一条的
                pos[blk.a + k] = blk.b + k
    pos[0], pos[len(old)] = 0, len(text)
    cuts, prev = [], 0
    for x in bounds:
        p = pos[x]
        if p is None:  # 对不上：在前后对得上的位置之间按比例
            lo = max((i for i in range(x) if pos[i] is not None), default=0)
            hi = min((i for i in range(x + 1, len(old) + 1) if pos[i] is not None), default=len(old))
            p = pos[lo] + round((pos[hi] - pos[lo]) * (x - lo) / max(hi - lo, 1))
        p = min(max(p, prev), len(text))
        cuts.append(p)
        prev = p
    # 切点挪到附近的标点、空格后面（不在词中间切）
    marks = [i for i in range(1, len(text)) if text[i - 1] in BREAKS]
    w = max(2, len(text) // (len(parts) * 3))
    cuts = [min((m for m in marks if abs(m - p) <= w), key=lambda m: abs(m - p), default=p) for p in cuts]
    edges = [0] + cuts + [len(text)]
    for i in range(1, len(edges)):
        edges[i] = max(edges[i], edges[i - 1])
    out = [text[edges[i]:edges[i + 1]] for i in range(len(parts))]
    for i in range(1, len(out)):  # 段首的标点挪到前一段末尾
        k = 0
        while k < len(out[i]) and out[i][k] in BREAKS:
            k += 1
        if k and i:
            j = i - 1
            while j > 0 and not out[j]:
                j -= 1
            out[j] += out[i][:k]
            out[i] = out[i][k:]
    return out


def _by_time(segs, text, ct):
    """按每个字的时间分给选中的各条；离所有字幕都远的连续几个字单独成段（主模型漏掉的）。
    返回 (各条的文字列表, [(起, 止, 文字)] 新段)。"""
    owner = []
    for c, t in zip(text, ct):
        if t is None:
            owner.append(owner[-1] if owner else None)
            continue
        best = min(range(len(segs)), key=lambda k: max(segs[k]["a"] - t, t - segs[k]["b"], 0))
        far = max(segs[best]["a"] - t, t - segs[best]["b"], 0) >= NEW_GAP
        owner.append(("new", t) if far else best)
    if owner and owner[0] is None:  # 开头的标点跟着后面第一个有主的字
        first = next((o for o in owner if o is not None), 0)
        owner = [first if o is None else o for o in owner]
    texts = [""] * len(segs)
    news, run = [], None
    for c, o, t in zip(text, owner, ct):
        if isinstance(o, tuple):
            if run is None:
                run = [o[1], o[1], ""]
            run[1], run[2] = (t if t is not None else run[1]), run[2] + c
            continue
        if run is not None:
            news.append(tuple(run))
            run = None
        texts[o] += c
    if run is not None:
        news.append(tuple(run))
    return texts, news


def _new_seg(a, b, text, lang, cid, name):
    return {"id": 0, "a": round(a, 3), "b": round(b, 3), "lang": lang or ("ja" if sentences.KANA.search(text) else "zh"),
            "qwen": "", "text": text, "status": "keep", "why": WHY.format(label(name)), "speaker": "", "relisten": cid,
            **dict.fromkeys(sentences.OTHERS, "")}


def apply(job, cid):
    """采用一条候选。只改选中范围里的字幕；返回撤销要用的 {index, count, old, ids}（和校对页合并、拆分一样）。"""
    c = find(job, cid)
    segs = job["segments"]
    ids_before = [s["id"] for s in segs]
    ks = covered(segs, c["a"], c["b"])
    text = c["text"].strip()
    if not text:
        raise ValueError("这次重听没有听到文字，没有可以采用的")
    why = WHY.format(c["label"])
    if ks:
        lo, hi = ks[0], ks[-1] + 1
        old = [json.loads(json.dumps(s)) for s in segs[lo:hi]]
        group = segs[lo:hi]
        news = []
        if c.get("ct") and len(c["ct"]) == len(text):
            parts, news = _by_time(group, text, c["ct"])
        else:
            parts = split_like([s["text"] for s in group], text)
        for s, p in zip(group, parts):
            p = p.strip()
            if not p or p == s["text"]:  # 这条没听到新的（或一样）：不动
                continue
            s["text"] = p
            s["status"] = "keep"  # 用户看过、选了采用，和采用某个写法一样
            s["why"] = why
            s["relisten"] = cid
        new_segs = []
        for a, b, t in news:  # 选中范围里主模型漏掉的段：夹在前后两条之间插进去
            t = t.strip()
            if not t or not sentences.worth_showing(t):
                continue
            prev = max((s for s in group if s["b"] <= a + 0.01), key=lambda s: s["b"], default=None)
            nxt = min((s for s in group if s["a"] >= b - 0.01), key=lambda s: s["a"], default=None)
            a0 = max(a, prev["b"] if prev else c["a"], c["a"])
            b0 = min(max(b + 0.3, a0 + 0.5), nxt["a"] if nxt else c["b"], c["b"])
            if b0 - a0 >= 0.2:
                new_segs.append(_new_seg(a0, b0, t, c.get("lang"), cid, c["model"]))
        block = sorted(group + new_segs, key=lambda s: s["a"])
        segs[lo:hi] = block
        index, count = lo, len(block)
    else:  # 这段原来一条字幕都没有：整段插成新的一条，时间夹在前后两条之间
        lo = next((k for k, s in enumerate(segs) if s["a"] >= c["a"]), len(segs))
        a0 = max(c["a"], segs[lo - 1]["b"] if lo else 0.0)
        b0 = min(c["b"], segs[lo]["a"] if lo < len(segs) else c["b"])
        if b0 - a0 < 0.2:
            raise ValueError("这段时间已经被前后的字幕占满，插不进新的一条")
        old = []
        segs[lo:lo] = [_new_seg(a0, b0, text, c.get("lang"), cid, c["model"])]
        index, count = lo, 1
    lines.renumber(segs)
    c["state"] = "applied"
    c["applied"] = time.time()
    return {"index": index, "count": count, "old": old, "ids": ids_before}


def discard(job, cid):
    """保留原稿：这条候选标成不用（还留在列表里，可以再采用）。"""
    find(job, cid)["state"] = "kept"


def remove(job, cid):
    find(job, cid)
    job["relisten"] = [x for x in job["relisten"] if x["id"] != cid]


def stale_note(job):
    """改过原文的字幕译文要不要重翻，交给 translate.annotate 照常算；这里只给命令行一个计数。"""
    translate.annotate(job["segments"])
    return sum(1 for s in job["segments"] if s.get("tr_stale"))
