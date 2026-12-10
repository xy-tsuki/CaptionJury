"""实时转写：边录边出字幕（issue #8）。

每个模型起一个 crispasr --server 常驻进程（只听 127.0.0.1），模型只加载一次；录音按停顿切成 3–8 秒一段，
一段一段发过去识别。调查数据和方案取舍见 docs/decisions.md「实时转写用 crispasr --server 常驻，切段自己做」。

结束后把录音存成文件、文字稿存成普通任务，可以进校对页修改，也可以从历史里重新转写跑完整流程。
"""
import difflib
import io
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
import wave
from array import array
from pathlib import Path

import httpx

from . import deepseek, lines, live_ai, live_cloud, models, platform, runtime, sensevoice, sentences, store, subtitles, translate
from .live_audio import RATE, Capture, Segmenter, devices  # noqa: F401  devices 给 app.live_devices 用
from .pipeline import _echoes, _hint

READY_TIMEOUT = 180  # 秒；模型第一次加载可能很慢（Qwen 0.6B 实测第一次要近 2 分钟）
REC_DIR = store.REC_DIR
STYLE = {"size": 30, "opacity": 0.6, "lines": 2, "tr": True, "tr_scale": 0.8}  # 悬浮窗的默认字号（像素）、背景不透明度、显示几条定下来的句子（1–3）、有译文时显示译文、译文字号是原文的几倍


def style(cfg):
    """悬浮窗的字号和透明度：设置里存的，缺的用默认值。"""
    return STYLE | ((cfg.get("live") or {}).get("style") or {})


def wav_bytes(pcm):
    """16 kHz 单声道 16 位 PCM 包成 WAV 文件内容。"""
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return f.getvalue()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AsrServer:
    """一个常驻的 crispasr --server 进程。

    词库提示只能在启动时用 --context 给（请求里的 prompt 对应 --prompt，对 Qwen 无效）。
    自动模式下运行库起不来（初始化失败、显存不足、缺 DLL）时换下一个，和流水线的规则一样。
    """

    def __init__(self, cfg, key, lang, context="", align=False):
        self.cfg, self.key, self.lang, self.context = cfg, key, lang, context
        self.align = align and Path(cfg.get("aligner_model", "")).is_file()
        self.proc = None
        self.rt = None
        self.url = ""
        self.client = httpx.Client(timeout=60)
        self.log = []

    def _cmd(self, rt, port):
        cmd = [str(runtime.exe(self.cfg, rt["key"])), "--gpu-backend", rt["backend"]]
        if rt["device"] is not None:
            cmd += ["-dev", str(rt["device"])]
        if not rt["gpu"]:
            cmd += ["-t", str(runtime.threads())]
        cmd += models.args(self.cfg, self.key) + ["-l", self.lang, "--server", "--host", "127.0.0.1", "--port", str(port)]
        if self.align:
            cmd += ["-am", self.cfg["aligner_model"]]
        if self.context:
            cmd += ["--context", self.context]
        return cmd

    def start(self, stopped=lambda: False):
        failed = {}
        while True:
            self.rt = runtime.pick(self.cfg, failed, self.key)
            why = self._launch(stopped)
            if why is None:
                return
            if self.cfg.get("gpu_backend", "auto") != "auto":
                raise RuntimeError(f"{models.MODELS[self.key]['label']} 启动失败：{self.rt['label']} {why}")
            failed[self.rt["key"]] = why

    def _launch(self, stopped):
        """启动进程等它就绪；成功返回 None，运行库的问题返回原因，其他错误直接抛出。"""
        port = _free_port()
        self.url = f"http://127.0.0.1:{port}"
        self.log = []
        self.proc = subprocess.Popen(self._cmd(self.rt, port), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     **platform.SUBPROCESS_KW)
        threading.Thread(target=self._read_log, args=(self.proc,), daemon=True).start()
        t0 = time.time()
        while time.time() - t0 < READY_TIMEOUT:
            if stopped():
                self.stop()
                raise RuntimeError("已取消")
            if self.proc.poll() is not None:
                code = self.proc.returncode
                why = runtime.failure(code, self.log)
                if why:
                    return why
                raise RuntimeError(f"{models.MODELS[self.key]['label']} 启动失败（{code}）：" + " / ".join(self.log[-3:])[:300])
            try:
                if self.client.get(self.url + "/health", timeout=1).status_code == 200:
                    return None
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        self.stop()
        raise RuntimeError(f"{models.MODELS[self.key]['label']} 加载超时")

    def _read_log(self, proc):
        for raw in iter(proc.stdout.readline, b""):
            self.log.append(raw.decode("utf-8", "replace").rstrip())
            del self.log[:-40]

    def transcribe(self, pcm, offset=0.0):
        """识别一段音频，返回 (文字, 逐字时间)。逐字时间是 sentences.char_times 认的格式（厘秒，从录音开头算）。"""
        if len(pcm) < RATE // 5:  # 不到 0.1 秒，服务端会拒绝
            return "", []
        files = {"file": ("seg.wav", wav_bytes(pcm), "audio/wav")}
        if not self.align:
            r = self.client.post(self.url + "/inference", files=files, data={"language": self.lang})
            r.raise_for_status()
            return r.json().get("text", "").strip(), []
        # 只有 OpenAI 兼容的接口在 verbose_json 里带逐字时间
        r = self.client.post(self.url + "/v1/audio/transcriptions", files=files,
                             data={"language": self.lang, "response_format": "verbose_json"})
        r.raise_for_status()
        j = r.json()
        words = [{"text": w["word"], "t0": round((offset + w["start"]) * 100), "t1": round((offset + w["end"]) * 100)}
                 for s in j.get("segments", []) for w in s.get("words", [])]
        return j.get("text", "").strip(), words

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


class SenseVoiceServer:
    """设置里本机主模型是 SenseVoice（统一内存小的 Mac）时的本机识别：在本进程里跑，接口和 AsrServer 一样。

    没有词库提示（SenseVoice 不认）；逐词时间是它自己给的，和 CrispASR 的 words 同一格式。
    """

    def __init__(self, cfg, lang):
        self.cfg, self.lang = cfg, lang  # lang 用 zh / ja / mix：mix 时让它自己判断语言
        self.rec = None
        self.rt = None
        self.align = False
        self.lock = threading.Lock()

    def start(self, stopped=lambda: False):
        self.rec = sensevoice.Recognizer(self.cfg["sensevoice_model"], self.cfg["sensevoice_tokens"], runtime.threads(), self.lang)

    def transcribe(self, pcm, offset=0.0):
        if len(pcm) < RATE // 5 or self.rec is None:
            return "", []
        data = array("h")
        data.frombytes(pcm[:len(pcm) // 2 * 2])
        with self.lock:  # 正式段和草稿可能从两个线程来
            return self.rec.transcribe([x / 32768 for x in data], offset, offset + len(data) / RATE)

    def stop(self):
        self.rec = None


def make_server(cfg, lang, asr_lang, context="", align=False):
    """本机识别服务：设置里主模型是 SenseVoice 就用它，否则起 crispasr --server 跑 Qwen 1.7B。"""
    if models.sensevoice_main(cfg):
        return SenseVoiceServer(cfg, lang)
    return AsrServer(cfg, "qwen", asr_lang, context, align)


def describe(srv):
    return "CPU · SenseVoiceSmall" if isinstance(srv, SenseVoiceServer) else runtime.describe(srv.rt)


def to_job(items, lang, duration, source, terms=(), device="", line_max="wide"):
    """把实时识别出的一段段文字整理成普通任务（校对页、导出都能直接用）。

    items 是 [{"a", "b", "text", "words"}]，按时间排好；全文按标点和停顿重新断句（sentences.build），
    没有逐字时间的字按字数在段里分摊。
    """
    slices = [(it["a"], it["b"], {}) for it in items]
    texts = {i: it["text"] for i, it in enumerate(items)}
    words = {i: it.get("words") or [] for i, it in enumerate(items)}
    segs = sentences.build(sentences.stitch(slices, texts, words), lang)
    segs = [s for s in segs if s["text"]]
    tr_lang = attach_tr(segs, items)
    for n, s in enumerate(segs, 1):
        s["id"] = n
        s["ct"] = [round(t[0], 2) if t else None for t in s.pop("times", None) or []]
        s.pop("spoken_end", None)
    src = Path(source)
    job = {
        "source": str(src), "name": src.name, "created": time.time(), "state": "done", "live": True,
        # 从历史里「重新转写」时照这些参数放进新建页
        "params": {"lang": lang, "opt": False, "formats": ["SRT"], "diarize": False, "compare": False,
                   "terms": list(terms), "rest": [], "light": False},
        "light": False, "lang": lang, "opt": False, "compare": False, "terms": list(terms), "duration": duration,
        "segments": segs, "warnings": [], "speakers": {}, "speaker_tags": False, "no_punct": False,
        "line_max": line_max, "device": device, "written": [],
    }
    if tr_lang:
        job["tr_lang"] = tr_lang
    if not any(words.values()):
        job["warnings"].append("实时转写没有逐字时间，字幕时间是按字数估算的；需要准确时间可以在历史里重新转写")
    lines.ensure(job)
    return job



def attach_tr(segs, items):
    """把实时翻译的译文写进重新断好的句子（还没拆条，一句一组），字段和校对页的翻译一样（translate.set_result）。

    各段的字按文字对到句子上（difflib），一段落在一句里就整段译文给这句；一段跨了几句，按字数比例在译文的标点处
    分开（translate.split_parts），分不开就整段给占字最多的那句，标成存疑。没来得及按定稿重翻的（tr_tmp）、
    原文后来改了的、有一部分没翻的也标存疑。返回目标语言；没有译文或目标语言不是中日时返回 None（校对页只做中日互译）。
    """
    langs = {it.get("tr_lang") for it in items if it.get("tr")}
    if len(langs) != 1 or not langs <= set(translate.LANG_NAME):
        return None
    lang = langs.pop()
    owner, sent_of = [], []
    for i, it in enumerate(items):
        owner += [i] * len(translate.plain(it["text"]))
    for j, s in enumerate(segs):
        sent_of += [j] * len(translate.plain(s["text"]))
    a = "".join(translate.plain(it["text"]) for it in items)
    b = "".join(translate.plain(s["text"]) for s in segs)
    cover = [{} for _ in items]  # 第 i 段的字落在哪几句上：{句: 字数}
    for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(m.size):
            i, j = owner[m.a + k], sent_of[m.b + k]
            cover[i][j] = cover[i].get(j, 0) + 1
    parts = [[] for _ in segs]
    why = [[] for _ in segs]
    bys = [[] for _ in segs]
    for i, it in enumerate(items):
        js = sorted(cover[i])
        if not js:
            continue
        tr = (it.get("tr") or "").strip()
        bad = ""
        if it.get("tr_lang") != lang or not tr and translate.plain(it.get("tr_src") or "") != translate.plain(it["text"]):
            tr, bad = "", "有一段实时没翻到"
        elif it.get("tr_tmp") or translate.plain(it.get("tr_src") or "") != translate.plain(it["text"]):
            bad = "实时转写结束前没来得及按改过的原文重翻"
        pieces = [tr]
        if len(js) > 1:
            pieces = translate.split_parts(tr, [cover[i][j] for j in js]) if tr else [""] * len(js)
            if pieces is None:
                most = max(js, key=lambda j: cover[i][j])
                pieces = [tr if j == most else "" for j in js]
                bad = bad or "实时翻译时这句和前后句连在一起翻，分不开"
        for j, p in zip(js, pieces):
            parts[j].append(p.strip())
            if bad:
                why[j].append(bad)
            if tr:
                bys[j].append(it.get("tr_by") or "ai")
    for j, s in enumerate(segs):
        full = "".join(parts[j])
        group = [s]
        if not translate.plain(full):
            if parts[j] and translate.lang_of(group) == lang and not why[j]:
                translate.keep_original(group)  # 本来就是目标语言，实时没出译文
            continue
        reasons = list(dict.fromkeys(why[j]))
        by = max(set(bys[j]), key=bys[j].count) if bys[j] else "ai"
        translate.set_result(group, full, by, status="ask" if reasons else "ok", why="；".join(reasons))
    return lang


# 第二遍识别（定稿）：短段上下文太少，日语同音词、句尾常错（2026-11-30 实测 3–8 秒一段写错的
# 「認知症は」「ジャーナル」，换成 15–28 秒一段都写对了）。所以暂定的段攒够 P2_MIN 秒、识别线程空闲时，
# 把这段时间的音频整段再识别一遍替换掉；一直忙也最晚在 P2_MAX 秒时做；停下来 P2_IDLE 秒也做。
P2_MIN = 12.0
P2_MAX = 25.0
P2_IDLE = 1.5
P2_KEEP = 0.6  # 第二遍的字数不到第一遍的这个比例时，多半是整段漏听，保留第一遍
# 暂定段整句重识别：连续说话时（和前一条暂定段只隔 UTT_GAP 秒以内），新切下的段不单独识别，
# 而是从这句开头到现在整段再识别一遍，替换掉前一条（悬浮窗上同一行原地变长）。3–8 秒的短段常把一句话
# 切成两半、各自缺上下文；2026-12-01 用直播录音重放，暂定段读音字错率从 10.2% 降到 8.3%（定稿 7.1%）。
UTT_MAX = 12.0  # 一句最长重识别这么多秒，再长就另起一行（识别一次 12 秒在 RTX 3060 上约 1 秒）
UTT_GAP = 0.5
# 悬浮窗只显示「定下来」的句子（不再变），正在说的那句放在最下面一行灰色显示（2026-12-02 用户实测：一行还没看完就变、
# 合并、拆开，没法看）。定下来的时机：这句不再变长（下一段另起一行、或停了 IDLE_COMMIT 秒）；或者句中已经有说完的一句
# （句号、问号结尾），并且后来更长的那次识别开头也一样（两遍一致），这半句先定下来，后半句接着变长。翻译只翻定下来的，翻一次。
IDLE_COMMIT = 1.0
_END_MARK = "。！？!?"
_NONWORD = re.compile(r"[\W_]+")
_SENT_END = re.compile(r"[^。！？!?]+[。！？!?]*")
# 碎片不单独成句（2026-12-02 用户实测：句首句尾的语气词、一个「だから」也单独成一句，比转播间的字幕散得多）：
# 去掉标点后不到 SHORT 个字、或者只有语气词的，句中的并进后一句（句首的语气词），最后一截先留着（held），
# 等下一句定下来时接在它开头；停了 HOLD_MAX 秒还没有下一句才单独定下来。
SHORT = 6
HOLD_MAX = 3.0


def short(text):
    return len(_NONWORD.sub("", text or "")) < SHORT or sentences.is_filler(text or "")


# 双识别（云端识别时本机 Qwen 对照）：云端每回一句定稿，本机 Qwen 把同一段音频（前后各留一点）再识别一遍，
# 写法交给定稿线对照（core/live_ai.py 的 other）。两份出错的地方常常不同，像文件转写的多模型对照一样互相纠错。
# 不做时间对齐：直接按云端这句的起止取音频。录音只留最近 REF_KEEP 秒给它用。
REF_KEEP = 90
REF_PAD = (0.3, 0.4)  # 往前、往后多取几秒，云端给的起止常常卡在字上
# 相邻的几句加起来不超过 PACK_CHARS 字就放在同一条里（2026-12-03 用户反馈：云端回来的是一整段连着说的话，
# 按每个句号拆开后上面的字幕碎成一串两三秒的短句，比云端原本的分段还碎）。一条大约悬浮窗一行
PACK_CHARS = 28
LINE_CHARS = 30  # 定稿每条最多这么多字：日语长段常常整段只有逗号没有句号，不拆的话一条几百字，悬浮窗只显示得下开头


def revise(text, a, b, keep_tail=False):
    """把第二遍识别的整段文字按句末标点拆成一条条，太长的再按逗号、词的分界拆，相邻的短句再装回一条（PACK_CHARS），
    时间在 [a, b] 里按字数分摊。
    碎片（short）并进后一条；最后一截是碎片时并进前一条，keep_tail 时留着单独一条（交给调用的地方接到下一句开头）。"""
    raw = []
    for p in _SENT_END.findall(text):
        p = p.strip()
        if p:
            raw += [p[i:j] for i, j in subtitles.split_line(p, [None] * len(p), LINE_CHARS)]
    parts = []
    for p in raw:
        if parts and short(parts[-1]):
            parts[-1] += p
        else:
            parts.append(p)
    if len(parts) > 1 and short(parts[-1]) and not keep_tail:
        last = parts.pop()
        parts[-1] += last
    tail = parts.pop() if keep_tail and len(parts) > 1 and short(parts[-1]) else None
    packed = []
    for p in parts:  # 短句往一条里装，装到 PACK_CHARS 字
        if packed and len(packed[-1]) + len(p) <= PACK_CHARS:
            packed[-1] += p
        else:
            packed.append(p)
    parts = packed + ([tail] if tail else [])
    total = sum(len(p) for p in parts) or 1
    out, t = [], a
    for p in parts:
        t2 = t + (b - a) * len(p) / total
        out.append({"a": round(t, 2), "b": round(t2, 2), "text": p, "words": [], "st": "final"})
        t = t2
    return out


def split_timed(text, a, b, words, keep_tail=False):
    """云端定稿按句末标点拆成一条条（同 revise）；逐字时间和文字一个字一个字对得上时，每条用自己的字的时间。"""
    out = revise(text, a, b, keep_tail)
    chars = [(c, w["t0"], w["t1"]) for w in words or [] for c in w["text"]]
    flat = text.replace(" ", "")
    if not chars or "".join(c for c, _, _ in chars) != flat:
        return out
    i = 0
    for x in out:
        t = x["text"].replace(" ", "")
        part = chars[i:i + len(t)]
        if part and flat[i:i + len(t)] == t:
            x.update(a=round(part[0][1] / 100, 2), b=round(part[-1][2] / 100, 2),
                     words=[{"text": c, "t0": t0, "t1": t1} for c, t0, t1 in part])
        i += len(t)
    return out


def stable_end(hist, text):
    """整句重识别时，找能先定下来的半句：以前某次识别到的文字以句末标点结尾、至少 4 个字，
    这次更长的识别开头和它一样、后面还有别的字。返回那次的记录（hist 里的一条），没有返回 None。"""
    now = _NONWORD.sub("", text)
    for h in reversed(hist[:-1]):
        t = h["text"].strip()
        head = _NONWORD.sub("", t)
        if t and t[-1] in _END_MARK and len(head) >= 4 and len(now) > len(head) and now.startswith(head):
            return h
    return None


def after(text, head):
    """text 去掉开头和 head 一样的那部分（只比字，不比标点、空格），剩下的去掉开头的标点。"""
    n, seen, i = len(_NONWORD.sub("", head)), 0, 0
    while i < len(text) and seen < n:
        if _NONWORD.sub("", text[i]):
            seen += 1
        i += 1
    return text[i:].lstrip(" 、，,。！？!?")


def p2_due(span, idle, busy):
    """该不该做第二遍：span 是暂定段覆盖的秒数，idle 是停下来多久了，busy 是还有没有段在排队。"""
    if span >= P2_MAX:
        return True
    if busy:
        return False
    return span >= P2_MIN or (idle >= P2_IDLE and span > 0)


class Session:
    """一次实时转写：录音 → 切段 → Qwen 识别 → 显示；结束后存成任务。

    state 给界面轮询：phase 是 idle / loading / live / saving / done / error；
    items 是已识别的段：st 为 "tent" 是第一遍的暂定结果，"final" 是第二遍整段重识别后的定稿；
    第二遍会替换掉一串暂定段，每替换一次 rev 加一，界面据此整页重取。draft 是正在说的这段的草稿。
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.switch = threading.Lock()  # 换音源和结束不能同时进行
        self.state = {"phase": "idle", "error": "", "items": [], "cap": [], "draft": None, "elapsed": 0, "device": "",
                      "lag": None, "job": None, "level": 0, "rev": 0}
        self.cap = None
        self.servers = {}
        self.stopping = threading.Event()
        self.q = queue.Queue()
        self.draft_job = None  # 只留最新的草稿请求，处理不过来时旧草稿直接作废
        self.revlock = threading.Lock()
        self.ai = None
        self.terms = []
        self.info = ""  # 背景信息（谁的直播、标题、出场的人），交给 AI 层当前提，转写中也能改
        self.utt = None
        self.held, self.held_at = None, 0.0
        self.hlock = threading.RLock()
        self.engine = "local"  # 识别引擎：local 本机 Qwen，或 live_cloud.ENGINES 里的云端
        self.dual = False  # 云端识别时本机 Qwen 也跟着识别同样的段（见 REF_KEEP）
        self.ref_pending = set()
        self.refq = queue.Queue()
        self.stream = None
        self.n = 0  # 已录的样本数

    def bump(self):
        """条目内容变了（第二遍替换、AI 修正或翻译），界面整份重取。识别线程和 AI 线程都会调。"""
        with self.revlock:
            self.state["rev"] += 1

    def set_ai(self, conf):
        """转写中也能开关 AI 修正、摘要、翻译。"""
        if self.ai:
            self.ai.set_conf(conf)

    # ---------- 开始 ----------
    def gpu_busy(self):
        """正在用本机显卡（本机识别、或云端加本机对照时和文件转写、测速互斥；只用云端识别不占显卡）。"""
        return self.busy() and (self.engine == "local" or self.dual)

    def start(self, sources, lang, terms=(), align=False, engine="local", info="", dual=False):
        if self.state["phase"] in ("loading", "live", "saving"):
            raise RuntimeError("实时转写已经在运行")
        if not sources:
            raise RuntimeError("请至少选一个音源")
        cfg = store.load_config()
        if engine not in live_cloud.ENGINES:
            engine = "local"
        sv = models.sensevoice_main(cfg)  # 小内存 Mac：本机识别和本机对照都用 SenseVoice
        if engine == "local" and not sv and not models.installed(cfg, "qwen"):
            raise RuntimeError("找不到 Qwen3-ASR 1.7B 模型，请在设置里检查路径")
        if engine != "local" and not live_cloud.ready(engine):
            raise RuntimeError(f"没有保存 {live_cloud.ENGINES[engine]['short']} 的密钥，请先在 设置 → API 接口 → 云端转写 里填好")
        self.dual = engine != "local" and bool(dual)
        if self.dual and not sv and not models.installed(cfg, "qwen"):
            raise RuntimeError("本机对照要用 Qwen3-ASR 1.7B，找不到模型，请在设置里检查路径，或者关掉「本机 Qwen 对照」")
        self.engine = engine
        self.stream = None
        self.n = 0
        self.cfg = cfg
        self.lang = lang
        self.asr_lang = {"zh": "zh", "ja": "ja", "mix": "zh"}[lang]  # 和流水线一样：mix 用 zh，两种语言照说的写
        self.terms = list(dict.fromkeys(deepseek.glossary(cfg) + list(terms)))
        self.context = _hint(self.terms)
        self.info = info or ""
        self.align = align
        self.sources = list(sources)
        self.stopping.clear()
        self.q = queue.Queue()
        self.draft_job = None
        self.pending = []  # 已切下、还没识别完的段的起点（样本），这些音频不能从缓冲里丢
        self.tent = None  # 还没定稿的暂定段覆盖的 [起点, 终点]（样本），第二遍要用这段音频
        self.utt = None  # 悬浮窗正在变长的这一句：{"it": 暂定条目, "s0": 句首样本}
        self.held, self.held_at = None, 0.0  # 留着等下一句的碎片（见 SHORT）
        self.hlock = threading.RLock()  # 云端时碎片由收结果的线程和录音线程两边动
        self.last_seg = 0.0  # 最近一段识别完的时刻，判断停下来多久了
        self.k = 0  # 定稿的编号（不随列表重排变），AI 修正、翻译按它对回
        self.refq = queue.Queue()  # 本机对照要识别的 (组号, 起, 止)
        self.ref_pending = set()  # 还在等本机对照的组号（定稿线等一会儿再交）
        self.g = 0  # 第二遍的组号
        self.state.update(phase="loading", error="", items=[], cap=[], draft=None, elapsed=0, lag=None, job=None, level=0,
                          device="", warnings=[], rev=self.state.get("rev", 0) + 1, view="")
        self.ai = live_ai.LiveAI(self)
        self.ai.set_conf(live_ai.conf(cfg))
        threading.Thread(target=self._boot, daemon=True).start()

    def _boot(self):
        try:
            if self.engine == "local":
                srv = make_server(self.cfg, self.lang, self.asr_lang, self.context, self.align)
                self.servers["qwen"] = srv
                srv.start(self.stopping.is_set)
                self.state["device"] = describe(srv)
            else:
                if self.dual:  # 先把本机模型加载好再连云端，不然加载的这几秒里云端的句子没人对照
                    srv = make_server(self.cfg, self.lang, self.asr_lang, self.context)
                    self.servers["qwen"] = srv
                    srv.start(self.stopping.is_set)
                self.stream = live_cloud.Stream(self.cfg, self.engine, self.lang, self.terms,
                                                self._on_partial, self._on_final, self._on_cloud_error)
                self.stream.start()
                self.state["device"] = live_cloud.describe(self.engine) + (
                    f" + 本机对照（{describe(self.servers['qwen'])}）" if self.dual else "")
            if self.stopping.is_set():
                raise RuntimeError("已取消")
            REC_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d %H%M%S")
            self.rec_path = REC_DIR / f"实时 {stamp}.wav"
            self.rec = wave.open(str(self.rec_path), "wb")
            self.rec.setnchannels(1)
            self.rec.setsampwidth(2)
            self.rec.setframerate(RATE)
            self.seg = Segmenter()
            self.buf = bytearray()  # 还要用到的录音（最早一段还没识别的起点之后）
            self.buf0 = 0  # buf 第一个样本在录音里的位置
            self.peaks = []
            self.t_start = time.time()
            self.worker = threading.Thread(target=self._work, daemon=True)
            if self.engine == "local":
                self.worker.start()
            elif self.dual:
                self.ref_worker = threading.Thread(target=self._ref_work, daemon=True)
                self.ref_worker.start()
            self.cap = Capture(self.sources, self._on_pcm, self._on_error)
            self.cap.start()
            self.state["phase"] = "live"
            self.ai.start()
        except Exception as e:
            self._fail(e)

    def _fail(self, e):
        self.state.update(phase="error", error=str(e) or e.__class__.__name__)
        self._teardown()

    def _on_error(self, e):
        self.state.update(phase="error", error=f"录音出错：{e}")
        threading.Thread(target=self._teardown, daemon=True).start()

    def set_sources(self, sources):
        """转写中换音源：关掉旧的录音、按关掉花的时间补静音（时间轴和录音文件对得上），再开新的。
        新音源打不开时换回原来的。切段和识别不受影响，接着往下走。"""
        sources = list(sources)
        if not sources:
            raise RuntimeError("至少留一个音源")
        with self.switch:
            if self.state["phase"] != "live" or not self.cap:
                raise RuntimeError("实时转写没有在运行")
            if sources == self.sources:
                return
            t0 = time.perf_counter()
            self.cap.close()
            self.cap = None
            self._on_pcm(b"\0\0" * int((time.perf_counter() - t0) * RATE))
            try:
                cap = Capture(sources, self._on_pcm, self._on_error)
                cap.start()
            except Exception as e:
                self.cap = Capture(self.sources, self._on_pcm, self._on_error)
                self.cap.start()
                raise RuntimeError(f"打不开这个音源，已换回原来的：{e}") from e
            self.cap, self.sources = cap, sources

    # ---------- 录音线程 ----------
    def _on_pcm(self, pcm):
        self.rec.writeframes(pcm)
        self.n += len(pcm) // 2
        a = memoryview(pcm).cast("h")
        for i in range(0, len(a), 800):  # 每秒 20 个波形峰值，给校对页
            part = a[i:i + 800]
            self.peaks.append(min(100, max(max(part), -min(part)) * 100 // 16000))
        self.state["level"] = self.peaks[-1] if self.peaks else 0
        if self.stream:  # 云端识别：原样推上去，断句和识别都在服务端
            self.stream.feed(pcm)
            if self.dual:  # 本机对照要用最近一段录音
                with self.lock:
                    self.buf += pcm
                    drop = len(self.buf) // 2 - REF_KEEP * RATE
                    if drop > RATE:
                        del self.buf[:drop * 2]
                        self.buf0 += drop
            self.state["elapsed"] = self.n / RATE
            if self.held:
                self._flush_held()
            return
        with self.lock:
            self.buf += pcm
            # 先把切下的段放进队列再裁剪缓冲，不然段的音频可能在排队前就被丢掉
            for kind, s0, s1 in self.seg.feed(pcm):
                if kind == "seg":
                    self.pending.append(s0)
                    self.q.put((s0, s1, time.time()))
                else:
                    self.draft_job = (s0, s1)
                    self.q.put(None)  # 叫醒识别线程
            self._trim()
        self.state["elapsed"] = self.n / RATE

    def _trim(self):
        """丢掉不会再用到的录音：最早一个排队的段、正在说的段（含前面留的余量）之前的部分。"""
        keep = self.seg.start if self.seg.start is not None else self.seg.n - self.seg.pad
        keep = min([keep] + self.pending + ([self.tent[0]] if self.tent else []))
        drop = max(0, keep - self.buf0)
        if drop > RATE:  # 攒够一秒再丢，少做几次拷贝
            del self.buf[:drop * 2]
            self.buf0 += drop

    def _pcm(self, s0, s1):
        with self.lock:
            a = max(0, s0 - self.buf0) * 2
            return bytes(self.buf[a:max(a, (s1 - self.buf0) * 2)])

    # ---------- 识别线程 ----------
    def _work(self):
        srv = self.servers["qwen"]
        while True:
            try:
                item = self.q.get(timeout=0.5)
            except queue.Empty:  # 没有新段：停下来够久就把剩下的暂定段定稿
                self._idle_commit()
                self._maybe_p2(srv)
                continue
            if item == "end":
                if self.utt:
                    self._commit(self.utt["it"], force=True)
                    self.utt = None
                self._flush_held(now=True)
                self._maybe_p2(srv, final=True)
                return
            if item is None:  # 草稿：只在没有正式段排队时做
                self._idle_commit()
                d, self.draft_job = self.draft_job, None
                if d and self.q.empty():
                    self._draft(srv, d)
                continue
            s0, s1, t_cut = item
            with self.lock:  # 先记进暂定范围再从 pending 去掉，音频才不会被裁掉
                self.tent = [self.tent[0] if self.tent else s0, s1]
                self.pending.remove(s0)
            prev = self.utt and self.utt["it"]
            # 接着上一条说的：从这句开头整段重识别（上一条已被第二遍换掉、隔得久或太长时另起一行）
            near = (prev is not None and prev in self.state["items"] and prev["st"] == "tent"
                    and s0 / RATE - prev["b"] <= UTT_GAP)
            grow = near and (s1 - self.utt["s0"]) / RATE <= UTT_MAX
            cut = self._cut_at(s0, s1) if near and not grow else None  # 太长要另起一行：切在停顿最长处
            a0 = self.utt["s0"] if grow else cut["s1"] if cut else s0
            text, words = self._asr(srv, self._pcm(a0, s1), a0)
            d = self.state["draft"]
            if d and d["a"] < s1 / RATE:  # 这段的草稿作废
                self.state["draft"] = None
            if prev is not None and not grow:  # 上一句不再变长：定下来（太长另起一行时先退回到切点的文字）
                if cut:
                    prev.update(text=cut["text"], words=cut["words"], b=round(cut["s1"] / RATE, 2))
                    self.bump()
                self._commit(prev)
                self.utt = None
            if text and not sentences.is_filler(text):
                self.k += 1  # 暂定段也有编号：翻译跟着暂定段走，按编号对回
                it = {"i": 0, "k": self.k, "a": round(a0 / RATE, 2),
                      "b": round(s1 / RATE, 2), "text": text, "words": words, "st": "tent"}
                items = [x for x in self.state["items"] if x is not prev] if grow else self.state["items"]
                hist = self.utt["hist"] if grow else []
                if hist:
                    hist[-1]["gap"] = (s0 - hist[-1]["s1"]) / RATE
                hist = hist + [{"s1": s1, "text": text, "words": words, "gap": 0.0}]
                h = stable_end(hist, text) if grow else None
                new = [it]
                if h:  # 前面已经说完一句、两遍识别一致：这半句定下来，后半句接着变长
                    rest = after(text, h["text"])
                    it.update(text=h["text"].strip(), words=[], b=round(h["s1"] / RATE, 2))
                    self.k += 1
                    tail = {"i": 0, "k": self.k, "a": it["b"], "b": round(s1 / RATE, 2), "text": rest, "words": [], "st": "tent"}
                    new.append(tail)
                    hist = [{"s1": s1, "text": rest, "words": [], "gap": 0.0}]
                    a0 = h["s1"]
                for x in new:
                    x["i"] = len(items)
                    items = items + [x]
                self.state["items"] = items
                if h:
                    self._commit(it)
                    self.utt = {"it": tail, "s0": a0, "hist": hist}
                else:
                    self.utt = {"it": it, "s0": a0, "hist": hist}
                if grow or h:
                    self.bump()
            elif not grow:
                self.utt = None
            self.state["lag"] = round(time.time() - t_cut, 2)
            self.last_seg = time.time()
            self._maybe_p2(srv)

    def _take_held(self, it):
        """留着的碎片接到这句开头（文字稿里两条并成一条）。"""
        h, self.held = self.held, None
        items = self.state["items"]
        if h is None or h is it or h not in items or h.get("ov"):
            return
        it.update(text=h["text"] + it["text"], a=h["a"], words=[])
        items = [x for x in items if x is not h]
        for n, x in enumerate(items):
            x["i"] = n
        self.state["items"] = items
        self.bump()

    def _hold(self, it):
        self.held = it
        self.held_at = self.n / RATE

    def _commit(self, it, force=False):
        """这句定下来了：进悬浮窗的字幕流（只追加，之后不再变），叫翻译线来翻（只翻一次）。
        一次定下来的常是连着说的两三句（实测最长 70 多字），按句末标点拆成一条条（太长的再拆，同 revise），
        在文字稿里也换成拆开的几条，每条各自翻译，悬浮窗一块一句。碎片先留着接到下一句开头（见 SHORT）；
        force 时不再留（停了 HOLD_MAX 秒、或结束）。"""
        if it.get("ov") or not it.get("text"):
            return
        self._take_held(it)
        if not force and short(it["text"]):
            self._hold(it)
            return
        parts = revise(it["text"], it["a"], it["b"], keep_tail=not force)
        tail = parts.pop() if not force and len(parts) > 1 and short(parts[-1]["text"]) else None
        if (len(parts) > 1 or tail) and it in self.state["items"]:
            i = self.state["items"].index(it)
            new = []
            for n, x in enumerate(parts):
                if n:
                    self.k += 1
                    x = dict(x, k=self.k, st="tent")
                else:
                    it.update(text=x["text"], b=x["b"], words=[])
                    x = it
                new.append(x)
            rest = []
            if tail:
                self.k += 1
                rest = [dict(tail, k=self.k, st="tent", g=it.get("g"))]
                self._hold(rest[0])
            items = self.state["items"][:i] + new + rest + self.state["items"][i + 1:]
            for n, x in enumerate(items):
                x["i"] = n
            self.state["items"] = items
            self.bump()
        else:
            new = [it]
        for x in new:
            x["ov"] = True
        self.state["cap"] = (self.state["cap"] + new)[-20:]
        if self.ai:
            self.ai.wakes["tr"].set()

    def _idle_commit(self):
        """停下来 IDLE_COMMIT 秒、没有排队的段：正在变长的这句定下来（之后再说就另起一行）。
        留着的碎片停了 HOLD_MAX 秒还没有下一句，单独定下来。"""
        u = self.utt
        if u and self.q.empty() and not self.pending and self.n / RATE - u["it"]["b"] >= IDLE_COMMIT:
            self._commit(u["it"])
            self.utt = None
        self._flush_held()

    def _flush_held(self, now=False):
        with self.hlock:
            self._flush_held_locked(now)

    def _flush_held_locked(self, now):
        h = self.held
        if h and (now or (not self.utt and self.n / RATE - max(h["b"], self.held_at) >= HOLD_MAX)):
            self._commit(h, force=True)

    def open_text(self):
        """悬浮窗最下面灰色的那行：还没定下来的这句加上正在说的草稿。"""
        u, d = self.utt, self.state["draft"]
        h = self.held
        parts = [h["text"]] if h and not h.get("ov") and not (u and u["it"] is h) else []
        parts += [u["it"]["text"]] if u and not u["it"].get("ov") else []
        if d and d.get("text"):
            parts.append(d["text"])
        return "".join(parts)

    # ---------- 云端识别的回调（在连接的接收线程里） ----------
    def _on_partial(self, text, a):
        d = self.state["draft"]
        a = a if a is not None else (d or {}).get("a", self.n / RATE)
        self.state["draft"] = {"a": round(a, 2), "b": round(self.n / RATE, 2), "text": text}
        if self.held and text:
            # 还在说（服务端在回草稿）：留着的碎片接着等。云端一句说完才回定稿，下一句的定稿常在 3 秒以后才到，
            # 只按 HOLD_MAX 计时会把「ね。」「これ。」单独放出来（2026-12-02 Scribe 实测）
            self.held_at = self.n / RATE

    def _on_cloud_error(self, e):
        """云端连接断了、重连也不行：不丢已经转写的，按正常结束存成任务，原因写进警告。"""
        self.state["warnings"].append(f"云端识别中断，已自动结束：{e}")
        if self.state["phase"] == "live":
            threading.Thread(target=self.stop, daemon=True).start()

    def _on_final(self, text, a, b, words):
        """服务端说完一句：按句末标点拆开直接定稿（云端模型本身带上下文，不做第二遍）。"""
        if sentences.is_filler(text):
            return
        with self.hlock:
            self._final_locked(text, a, b, words)

    def _final_locked(self, text, a, b, words):
        self.state["draft"] = None
        h, self.held = self.held, None
        items = self.state["items"]
        if h is not None and h in items and not h.get("ov"):  # 上一句留下的碎片接在开头（逐字时间对不上了，按字数分）
            text, a, words = h["text"] + text, h["a"], None
            items = [x for x in items if x is not h]
        new = split_timed(text, a, b, words, keep_tail=True)
        tail = new.pop() if short(new[-1]["text"]) else None
        self.g += 1
        for x in new + ([tail] if tail else []):
            self.k += 1
            x.update(k=self.k, g=self.g, ov=x is not tail)  # 服务端说完的一句就是定下来的（碎片除外）
            items = items + [x]
        for n, x in enumerate(items):
            x["i"] = n
        self.state["items"] = items
        if tail:
            tail["st"] = "tent"
            self._hold(tail)
        self.bump()
        self.state["cap"] = (self.state["cap"] + new)[-20:]
        self.state["lag"] = round(max(0.0, self.n / RATE - b), 2)
        if self.dual:
            span = new + ([tail] if tail else [])
            self.ref_pending.add(self.g)
            self.refq.put((self.g, min(x["a"] for x in span), max(x["b"] for x in span)))
        if self.ai:
            self.ai.wakes["tr"].set()

    def _ref_work(self):
        """本机对照线程：云端每回一句，按它的起止把这段录音交给本机 Qwen 识别，写法记在 ai.alt 和这组条目的 ref 上。"""
        srv = self.servers.get("qwen")
        while True:
            job = self.refq.get()
            if job is None or srv is None:
                return
            g, a, b = job
            s0, s1 = max(0, int((a - REF_PAD[0]) * RATE)), int((b + REF_PAD[1]) * RATE)
            text, _ = self._asr(srv, self._pcm(s0, s1), s0)
            if self.ai:
                self.ai.alt[g] = text
            for x in self.state["items"]:
                if x.get("g") == g:
                    x["ref"] = text
            self.ref_pending.discard(g)
            if self.ai:
                self.ai.wakes["fix"].set()

    def _cut_at(self, s0, s1):
        """连续说话太长、要另起一行时挑切点。这句里每个切点都记着当时识别到那里的文字（utt["hist"]），
        在新一行不超过 UTT_MAX 的切点里挑停顿最长的（停顿长多半是一句说完；一直不停时分段器硬切的切点停顿是 0）。
        最新的切点停顿最长时返回 None（照旧从新段开始）；否则返回挑中的切点：上一行退回当时识别到那里的文字，新一行从那里识别。"""
        hist = self.utt["hist"]
        if not hist:
            return None
        hist[-1]["gap"] = (s0 - hist[-1]["s1"]) / RATE
        ok = [h for h in hist[:-1] if (s1 - h["s1"]) / RATE <= UTT_MAX and (h["s1"] - self.utt["s0"]) / RATE >= 2.0]
        # 停得最久的切点；当时识别到那里正好是一句说完（句末标点）的优先，免得上一行停在词中间（「チートを使って｜てる」）
        ends = [h for h in ok if h["text"].strip()[-1:] in _END_MARK]
        best = max(ends or ok, key=lambda h: h["gap"], default=None)
        last_end = hist[-1]["text"].strip()[-1:] in _END_MARK
        if ends and best and not (last_end and hist[-1]["gap"] >= best["gap"]):
            return best
        return best if best and best["gap"] > hist[-1]["gap"] else None

    def _asr(self, srv, pcm, s0):
        try:
            text, words = srv.transcribe(pcm, s0 / RATE)
        except (httpx.HTTPError, ValueError) as e:
            self.state["warnings"].append(f"一段识别失败：{e}".splitlines()[0][:200])
            return "", []
        if self.context and _echoes(text, self.context):  # 近乎静音时 Qwen 会把提示读出来
            return "", []
        return text, words

    def _maybe_p2(self, srv, final=False):
        """到时候了就把暂定段覆盖的整段音频再识别一遍，用结果替换这些暂定段。"""
        if not self.tent:
            return
        s0, s1 = self.tent
        span = (s1 - s0) / RATE
        opened = self.seg.start is not None  # 还在说：别在半句话上定稿
        idle = 0 if opened else time.time() - self.last_seg
        if not final and not p2_due(span, idle, not self.q.empty()):
            return
        items = self.state["items"]
        old = [x for x in items if x["st"] == "tent" and x["a"] >= s0 / RATE - 0.01]
        if self.ai and self.ai.acc_on():
            # 开了定稿 AI 时不做第二遍：AI 每来一句就结合上下文改上一句，比第二遍（晚 12–25 秒）快得多；
            # 第二遍换掉条目会和 AI 正在改的那几句冲突。定下来的就地标成定稿，不换条目、不重新编号
            for x in old:
                if x.get("ov"):
                    x["st"] = "final"
            with self.lock:
                self.tent = None
            self.bump()
            return
        keep = [x for x in items if x not in old]
        if len(old) <= 1:  # 只有一段：第二遍和第一遍听的是同一段音频，直接定稿
            text = None
        else:
            text, _ = self._asr(srv, self._pcm(s0, s1), s0)
            if sentences.is_filler(text) or len(text) < P2_KEEP * sum(len(x["text"]) for x in old):
                text = None  # 长段整段漏听时保留第一遍
        new = revise(text, s0 / RATE, s1 / RATE) if text else [x | {"st": "final"} for x in old]
        if text:
            live_ai.carry_tr(old, new)  # 先沿用暂定段的译文，定稿线翻好后换上准的
        self.g += 1
        for x in new:
            self.k += 1
            x.update(k=self.k, g=self.g)
        if text and self.ai:  # 第一遍的写法留给 AI 修正时对照
            self.ai.p1[self.g] = "".join(x["text"] for x in old)
        merged = sorted(keep + new, key=lambda x: x["a"])
        for i, x in enumerate(merged):
            x["i"] = i
        with self.lock:  # tent 只在识别线程里改，这期间不会有新段并进来
            self.tent = None
        self.state["items"] = merged
        self.bump()

    def _draft(self, srv, d):
        s0, s1 = d
        try:
            text, _ = srv.transcribe(self._pcm(s0, s1), s0 / RATE)
        except (httpx.HTTPError, ValueError):
            return
        if text and not (self.context and _echoes(text, self.context)):
            new = {"a": round(s0 / RATE, 2), "b": round(s1 / RATE, 2), "text": text}
            self.state["draft"] = new

    def busy(self):
        return self.state["phase"] in ("loading", "live", "saving")

    # ---------- 结束 ----------
    def stop(self, save=True, wait=False):
        """结束录音，识别完排队的段后存成任务。wait 为 True 时等存完再返回（关窗口时用，不然进程退出会丢结果）。"""
        if self.state["phase"] == "loading":
            self.stopping.set()
            return
        if self.state["phase"] == "live":
            self.state["phase"] = "saving"
            self.finisher = threading.Thread(target=self._finish, args=(save,), daemon=True)
            self.finisher.start()
        t = getattr(self, "finisher", None)
        if wait and t and self.state["phase"] == "saving":
            # 已经点过结束、正在存时关窗口也要等它存完（收尾线程是 daemon，进程一退出整段就丢了）。
            # 识别收尾最多 120 秒、AI 收尾最多 90 秒，再留一点余量
            t.join(240)

    def _finish(self, save):
        try:
            with self.switch:  # 正在换音源时等它换完再关
                if self.cap:
                    self.cap.close()
                    self.cap = None
            if self.stream:  # 云端：把排着的录音推完，等最后一句回来
                self.stream.finish()
                if self.ai:
                    e = live_cloud.ENGINES[self.engine]
                    self.ai.meter.add_audio(e["key"], e["model"], "asr", self.stream.seconds(), {})
                self._flush_held(now=True)
                if self.dual:  # 本机对照把最后几句识别完，定稿线才好收尾
                    self.refq.put(None)
                    self.ref_worker.join(30)
            else:
                with self.lock:
                    for kind, s0, s1 in self.seg.flush():
                        self.pending.append(s0)
                        self.q.put((s0, s1, time.time()))
                self.q.put("end")
                self.worker.join(120)
            self.state["draft"] = None
            if self.ai:  # AI 把最后几句修正、翻译完，摘要更新到最后
                self.ai.finish(90)
            self.rec.close()
            if save and self.state["items"]:
                self.state["job"] = self._save()
            elif not self.state["items"]:
                self.rec_path.unlink(missing_ok=True)  # 一句话都没听到，不留空录音
            self.state["phase"] = "done"
        except Exception as e:
            self._fail(e)
        finally:
            self._teardown()

    def _save(self):
        duration = self.n / RATE
        job = to_job(sorted(self.state["items"], key=lambda x: x["a"]), self.lang, duration, self.rec_path,
                     self.terms, self.state["device"], self.cfg.get("line_max", "wide"))
        job.update(line_zh=self.cfg.get("line_zh"), line_ja=self.cfg.get("line_ja"), live_info=self.info)
        jid, d = store.new_job_dir()
        job["id"] = jid
        try:  # 校对页从任务目录里的 audio.wav 播放；同一个盘上硬链接，不占双份空间
            os.link(self.rec_path, d / "audio.wav")
        except OSError:
            shutil.copyfile(self.rec_path, d / "audio.wav")
        (d / "peaks.json").write_text(json.dumps(self.peaks), encoding="utf-8")
        (d / "live.json").write_text(json.dumps(self.state["items"], ensure_ascii=False), encoding="utf-8")
        if self.state.get("summary"):
            job["live_summary"] = self.state["summary"]
            (d / "summary.md").write_text(live_ai.summary_md(self.state["summary"], self.rec_path.stem), encoding="utf-8")
            if self.state["summary"].get("map"):
                (d / "mindmap.md").write_text(self.state["summary"]["map"] + "\n", encoding="utf-8")
        if self.ai and self.ai.meter.rows:  # 这次实时转写的 AI 用量（各条线的 token 和估算的钱）
            job["usage"] = self.ai.meter.summary()
        if self.state.get("ai", {}).get("fixed"):
            job["warnings"].append(f"实时 AI 修正了 {self.state['ai']['fixed']} 句，原来的识别结果存在任务目录的 live.json 里")
        store.save_job(job)
        return jid

    def _teardown(self):
        if self.ai:
            self.ai.ending.set()
            self.ai.wake()
        if self.cap:
            self.cap.close()
            self.cap = None
        if self.stream:
            self.stream.close()
        for s in self.servers.values():
            s.stop()
        self.servers = {}

    def load(self, jid):
        """历史页「在实时页查看」：把存好的实时转写放回实时页（文字稿、纪要和导图），只看，不能接着转写。
        返回当时的背景信息和词库，界面填回输入框。"""
        if self.state["phase"] in ("loading", "live", "saving"):
            raise RuntimeError("正在实时转写，结束后再打开")
        job = store.load_job(jid)
        if not job or not job.get("live"):
            raise RuntimeError("这条记录不是实时转写")
        p = store.JOBS / jid / "live.json"
        try:
            items = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # 没有 live.json（老任务）：用断好句的字幕
            items = [{"k": n + 1, "a": s["a"], "b": s["b"], "text": s["text"], "st": "final", "tr": s.get("tr", "")}
                     for n, s in enumerate(job.get("segments") or [])]
        for n, x in enumerate(items):
            x["i"] = n
        self.state.update(phase="done", error="", items=items, cap=[], draft=None, elapsed=job.get("duration") or 0, lag=None,
                          job=jid, level=0, device=job.get("device", ""), warnings=[], rev=self.state.get("rev", 0) + 1,
                          summary=job.get("live_summary"), srev=self.state.get("srev", 0) + 1, view=job.get("name", ""))
        return {"info": job.get("live_info", ""), "terms": job.get("terms") or [], "name": job.get("name", ""), "lang": job.get("lang")}

    def status(self, since=0, rev=None, srev=None):
        """给界面轮询。since 是界面已有几条；rev 和现在的对不上（第二遍替换、AI 改过、或者新开了一次）时整份重给，reset 为 True。
        srev 是界面手上摘要的版本，对不上才带摘要。"""
        s = self.state
        items, reset = s["items"], rev != s["rev"]
        if reset:
            since = 0
        return {"phase": s["phase"], "error": s["error"], "items": [{k: v for k, v in x.items() if k != "words"} for x in items[since:]],
                "total": len(items), "rev": s["rev"], "reset": reset, "draft": s["draft"], "elapsed": s["elapsed"], "device": s["device"],
                "lag": s["lag"], "job": s["job"], "level": s["level"], "warnings": s.get("warnings", [])[-3:],
                "ai": s.get("ai"), "srev": s.get("srev", 0), "view": s.get("view", ""),
                "summary": s.get("summary") if srev != s.get("srev", 0) else None}
