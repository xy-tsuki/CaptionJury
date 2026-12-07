"""README 演示动画用的假数据服务：真界面 + 假任务，不需要模型、显卡和网络。

第一次运行时用 Windows 自带的语音合成把 script.py 里的对话读出来，做成一段示例视频，
再按对话写好一个"已经转写完"的任务（各模型的写法是编的）。数据放在临时目录，不碰本机的数据目录。
转写和翻译过程是演的：录制脚本调 demo_progress(p) / demo_tr_progress(p) 推进度，status() 按 p 编出界面要的状态，
翻完时把 script.py 里写好的译文存进任务。

用法：PY docs/demo/server.py [--fresh]（--fresh 重新合成语音和视频）。录制见 record.py。
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
HOME = Path(os.environ.get("DEMO_HOME") or Path(tempfile.gettempdir()) / "captionjury-demo")
os.environ["CAPTIONJURY_HOME"] = str(HOME / "data")  # 必须在 import app 之前设好
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import app  # noqa: E402
from core import deepseek, engines, store, translate  # noqa: E402
import script  # noqa: E402
import live_script  # noqa: E402

PORT = 8766
JID = "de0c0ffee001"
MEDIA = HOME / "media"
VIDEO = MEDIA / script.NAME
RATE = 16000
LEAD, GAP = 0.8, 0.5  # 开头留白、句间停顿（秒）
VOICES = {"zh": "Microsoft Huihui Desktop", "ja": "Microsoft Haruka Desktop"}
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TTS = r"""
Add-Type -AssemblyName System.Speech
$items = Get-Content -Raw -Encoding UTF8 $args[0] | ConvertFrom-Json
foreach ($it in $items) {
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $s.SelectVoice($it.voice)
  $s.Rate = 1
  $fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
  $s.SetOutputToWaveFile($it.out, $fmt)
  $s.Speak($it.text)
  $s.Dispose()
}
"""


def synth():
    """逐句合成语音，拼成一条 16 kHz 单声道录音，返回每句的起止时间。"""
    tmp = HOME / "tts"
    tmp.mkdir(parents=True, exist_ok=True)
    items = [{"voice": VOICES[ln["lang"]], "text": ln["text"], "out": str(tmp / f"{i}.wav")} for i, ln in enumerate(script.LINES)]
    (tmp / "items.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    (tmp / "tts.ps1").write_text(TTS, encoding="utf-8-sig")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp / "tts.ps1"), str(tmp / "items.json")], check=True)
    pcm, times = bytearray(b"\0\0" * int(LEAD * RATE)), []
    for it in items:
        with wave.open(it["out"]) as w:
            data = w.readframes(w.getnframes())
        a = len(pcm) / 2 / RATE
        pcm += data
        times.append((round(a, 3), round(len(pcm) / 2 / RATE, 3)))
        pcm += b"\0\0" * int(GAP * RATE)
    pcm += b"\0\0" * int(1.0 * RATE)
    MEDIA.mkdir(parents=True, exist_ok=True)
    with wave.open(str(MEDIA / "audio.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(bytes(pcm))
    (MEDIA / "times.json").write_text(json.dumps(times), encoding="utf-8")


def scene():
    """示例视频的画面：scene.html 截成一张图，配上录音做成 mp4。"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        pg = b.new_page(viewport={"width": 1280, "height": 720})
        pg.goto((HERE / "scene.html").as_uri())
        pg.screenshot(path=str(MEDIA / "scene.png"))
        b.close()
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-loop", "1", "-framerate", "2", "-i", str(MEDIA / "scene.png"),
                    "-i", str(MEDIA / "audio.wav"), "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(VIDEO)], check=True)


def peaks(path):
    """校对页时间轴的波形：每秒 20 个峰值，和流水线的算法一样。"""
    with wave.open(str(path)) as w:
        raw = w.readframes(w.getnframes())
    import array
    x = array.array("h", raw)
    out = []
    for i in range(0, len(x), 800):
        c = x[i:i + 800]
        out.append(min(100, max(max(c), -min(c)) * 100 // 16000))
    return out


def make_job():
    """按对话写一个已经转写完的任务（每次启动都重写，录制时改过的不留）。"""
    times = json.loads((MEDIA / "times.json").read_text(encoding="utf-8"))
    segs = []
    for i, (ln, (a, b)) in enumerate(zip(script.LINES, times), 1):
        q = ln.get("qwen", ln["text"])
        n = len(q)
        s = {"id": i, "a": a, "b": b, "lang": ln["lang"], "qwen": q, "text": ln["text"],
             "status": ln.get("status", "ok"), "why": ln.get("why", ""), "speaker": "", "moss": "",
             "qwen2": ln.get("qwen2", ln["text"]), "src": f"demo{i:04d}",
             "ct": [round(a + (b - a) * k / n, 3) for k in range(n)]}
        if s["status"] == "ask":  # 存疑的 AI 拿不准，最终字幕先用 Qwen 的写法，录制时再采用别的
            s["text"] = q
        if ln["lang"] == "zh":
            s["mimo"] = ln.get("mimo", ln["text"])
        else:
            s["whisper"] = ln.get("whisper", ln["text"])
        segs.append(s)
    dur = round(len(peaks(MEDIA / "audio.wav")) / 20, 2)
    job = {"id": JID, "source": str(VIDEO), "name": script.NAME, "created": time.time(), "state": "done",
           "light": False, "lang": "mix", "opt": True, "compare": True, "terms": ["小林", "清水寺"],
           "duration": dur, "warnings": [], "speakers": {}, "speaker_tags": False, "no_punct": False,
           "line_max": "wide", "device": "CUDA 13 · NVIDIA GPU", "runtime": "cuda", "outline": "",
           "tr_lang": "zh", "tr_export": "orig",  # 事先只翻成中文：API 版录制时点成中日互译（点的按钮事先不能是选中的）
           "exports": {}, "written": [], "segments": segs}
    d = store.JOBS / JID
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    shutil.copy(MEDIA / "audio.wav", d / "audio.wav")
    (d / "peaks.json").write_text(json.dumps(peaks(d / "audio.wav")), encoding="utf-8")
    store.save_job(job)
    for f in MEDIA.glob(f"{script.TITLE}.*.srt"):  # 上次录制导出的字幕
        f.unlink()
    for f in MEDIA.glob(f"{script.TITLE}.srt"):
        f.unlink()
    return job


# 演的进度：各步骤按顺序跑，权重是大致的用时比例。AI 校对一条里有两段（和流水线一样）：大纲占 0–40%，
# Qwen 复核之后逐句校对占 40–100%。走复制给 Agent 时在这两段开头停下等粘贴（录制脚本调 demo_agent(step)）
LANES = [("extract", "提取音频"), ("vad", "语音检测"), ("qwen", "Qwen3-ASR"), ("mimo", "MiMo-V2.5-ASR"),
         ("whisper", "Whisper large-v3"), ("qwen2", "Qwen3-ASR 复核"), ("deepseek", "AI 校对")]
PHASES = [("extract", 1, 0, 100), ("vad", 1, 0, 100), ("qwen", 6, 0, 100), ("mimo", 4, 0, 100), ("whisper", 3, 0, 100),
          ("deepseek", 1, 0, 40), ("qwen2", 4, 0, 100), ("deepseek", 2, 40, 100)]
ASR_END = 15 / 22  # 备用模型跑完（等大纲）
QWEN2_END = 20 / 22  # Qwen 复核跑完（等逐句校对）
APIS = [{"id": "a1", "name": "", "provider": "openai", "url": deepseek.PROVIDERS["openai"][1], "model": "gpt-6-luna", "think": "low"},
        {"id": "a2", "name": "", "provider": "deepseek", "url": deepseek.PROVIDERS["deepseek"][1], "model": "deepseek-flash"}]
KEYED = {"a1", "a2", "api:a1", "api:a2"}  # 演示里当作已经填好密钥的接口
FAKE_TOTAL = 96  # 演的总用时（秒）


class DemoApi(app.Api):
    p = None  # None 还没开始；0–1 转写中；≥1 转写完
    agent = None  # 正在等粘贴哪一步的 Agent 回复：outline / proof

    def demo_reset(self, kind="api"):
        """录制开始前回到初始状态：设置按这份演示（kind：api / agent / live）重写，任务重写一遍，演的进度都清掉。"""
        init_config(kind)
        make_job()
        self.p = self.trp = self.L = self.agent = self.tr_agent = None
        return {}

    def demo_agent(self, step):
        self.agent = step
        return {}

    def agent_prompt(self):
        """和流水线一样的提示词（deepseek.prompt_text），数据是示例任务的各份识别结果。"""
        if not self.agent:
            return None
        segs = store.load_job(JID)["segments"]
        if self.agent == "outline":
            prompt = deepseek.prompt_text(deepseek.OUTLINE_SYSTEM, {"title": script.TITLE, "glossary": ["小林", "清水寺"],
                                                                    "transcript": [deepseek._outline_row(s) for s in segs]})
        else:
            prompt = deepseek.prompt_text(deepseek.PROOF_SYSTEM, {"title": script.TITLE, "outline": script.OUTLINE["outline"],
                                                                  "glossary": ["小林", "清水寺"], "segments": [deepseek._row(s) for s in segs]})
        return {"k": "demo-" + self.agent, "step": self.agent, "prompt": prompt}

    def agent_submit(self, step, text):
        try:
            why = deepseek.check_shape(step, deepseek.parse_reply(text))
        except ValueError as e:
            why = str(e)
        if why:
            return {"error": why}
        self.agent = None
        return {}

    def agent_skip(self):
        self.agent = None

    def demo_progress(self, p):
        self.p = p
        return {}

    def config(self):
        c = super().config()
        c.update(has_key=True, lang="mix",
                 formats=["SRT"], diarize=False, backups_active={"zh": ["MiMo"], "ja": ["Whisper"]},
                 backups_keys={"zh": ["mimo"], "ja": ["whisper"]},
                 speed={"extract": 0.01, "vad": 0.01, "qwen": 0.25, "mimo": 0.4, "whisper": 0.3, "qwen2": 0.25, "deepseek": 0.3})
        for x in c.get("choices", []) + c.get("apis", []):  # 演示里接口当作已经填好密钥
            if x.get("id") in KEYED:
                x["ok"] = x["has_key"] = True
        return c

    def setup_info(self):
        return {"gpu": None, "avx2": True, "recommend": "cuda", "backend": "auto", "ffmpeg": True,
                "runtimes": [{"key": "cuda", "label": "CUDA 13", "desc": "", "size": 0, "installed": True}],
                "models": [{"name": "qwen", "label": "Qwen3-ASR", "size": 0, "installed": True}]}

    def probe(self, paths):
        dur = store.load_job(JID)["duration"]
        return [{"path": p, "name": Path(p).name, "duration": dur, "size": VIDEO.stat().st_size} for p in paths]

    def start(self, paths, *a, **k):
        self.p = 0
        return {}

    trp = None  # 演的翻译进度：None 还没开始；0–1 翻译中；≥1 翻完
    tr_agent = None  # 翻译走复制给 Agent 时等粘贴：{"k"}

    def translate_start(self, jid, target, only="new", ids=None, engine=None):
        self.trp, self.tr_target = 0, target
        cfg = store.load_config()
        if (engine or "proof") == "agent" or ((engine or "proof") == "proof" and cfg.get("proof_engine") == "agent"):
            self.tr_agent = {"k": "demo-tr"}
        return {}

    def _tr_rows(self):
        """要翻的句子（和 translate.pick 一样：已经是目标语言的不送），编号是在全部句子里的位置加一。"""
        gs = translate.groups(store.load_job(JID)["segments"])
        return gs, [i for i, g in enumerate(gs) if translate.lang_of(g) != translate.target_of(g, self.tr_target)]

    def translate_prompt(self):
        """和 app.Translator 一样的提示词（translate.SYSTEM + ai_payload）。"""
        if not self.tr_agent:
            return None
        gs, todo = self._tr_rows()
        base = translate.ai_payload(store.load_job(JID), store.load_config(), todo, gs, self.tr_target)
        rows = base.pop("rows")
        payload = dict(base, context_before=[], segments=rows, context_after=[])
        return {"k": self.tr_agent["k"], "prompt": deepseek.prompt_text(translate.SYSTEM, payload)}

    def translate_submit(self, text):
        try:
            why = translate.check_shape(deepseek.parse_reply(text))
        except ValueError as e:
            why = str(e)
        if why:
            return {"error": why}
        self.tr_agent = None
        self.demo_tr_progress(1)
        return {}

    def demo_tr_progress(self, p):
        """录制脚本推翻译进度；到 1 时把 script.py 里的译文按句写进任务（字段和真翻译一样）。"""
        if p >= 1 and (self.trp or 0) < 1:
            job = store.load_job(JID)
            gs = translate.groups(job["segments"])  # 每句一组，顺序和 script.LINES 一样（单条的句子拆条后不带 src）
            assert len(gs) == len(script.LINES), "示例对话的句子被拆开或合并了，译文对不上"
            for g, ln in zip(gs, script.LINES):
                if translate.lang_of(g) == translate.target_of(g, self.tr_target):
                    translate.keep_original(g)  # 已经是目标语言（翻成中文时的中文句子）
                else:
                    translate.set_result(g, ln["tr"], "agent" if self._via_agent else "ai")
            job["tr_lang"] = self.tr_target
            store.save_job(job)
        self.trp = p
        return {}

    def translate_status(self):
        if self.trp is None:
            return super().translate_status()
        gs, todo = self._tr_rows()
        n = len(todo)
        s = {"running": self.trp < 1, "jid": JID, "done": min(n, int(self.trp * n)), "total": n,
             "engine": "复制给 Agent" if self._via_agent else engines.label(store.load_config(), "api:a1"), "error": None, "result": None}
        if self.tr_agent:
            s["agent"] = dict(self.tr_agent)
        if self.trp >= 1:
            s["result"] = {"done": n, "ask": 0, "keep": len(gs) - n, "failed": 0}
        return s

    @property
    def _via_agent(self):
        return store.load_config().get("proof_engine") == "agent"

    def export(self, jid, formats, content=None):
        """照常导出到临时目录，但给界面看的路径换成通用的，动画里不露出本机目录。"""
        out = super().export(jid, formats, content)
        return out if isinstance(out, dict) else ["D:\\视频\\" + Path(f).name for f in out]

    # ---------- 实时转写（演的）：录制脚本调 demo_live(L) 设直播进行到第几秒，状态按 live_script 编出来 ----------
    L = None  # None 还没开始

    def demo_live(self, L):
        self.L = L
        return {}

    def live_devices(self):
        return {"mic": [{"index": 1, "name": "麦克风（示例设备）", "default": True}],
                "loop": [{"index": 7, "name": "扬声器（示例设备）", "default": True}]}

    def live_ai_get(self):
        r = super().live_ai_get()
        for x in r["choices"]:
            if x["id"] in KEYED:
                x["ok"] = True
        r["engine"], r["qwen"] = "local", True
        return r

    def live_start(self, sources, lang, terms="", engine="local", info="", dual=False):
        self.L = 0.0
        return {}

    def live_stop(self):
        return None

    def live_overlay(self, on):
        return bool(on)  # 悬浮窗由 frame.html 用 iframe 画，不开真窗口

    def _live_lines(self):
        """直播进行到 L 秒时：说完的句子（带不带译文、改没改字）和正在说的草稿。"""
        L, out, draft = self.L or 0.0, [], None
        for k, ln in enumerate(live_script.LINES):
            a, b, text, tr = ln[:4]
            asr = ln[4] if len(ln) > 4 else None
            if L < a:
                break
            if L < b:
                n = max(1, int(len(text) * (L - a) / (b - a)))
                draft = {"a": a, "text": (asr or text)[:n]}
                break
            fixed = asr and L >= b + 3.5  # 定稿：下一句出来后 AI 结合前文改字
            it = {"k": k, "a": a, "b": b, "st": "final" if L >= b + 14 else "tent",
                  "text": text if fixed or not asr else asr, "tr": tr if L >= b + 1.2 else ""}
            if fixed:
                it.update(ai="fix", asr=asr, why="按背景信息和前后文改正同音字")
            out.append(it)
        return out, draft

    def _live_summary(self):
        got = [(i + 1, s) for i, s in enumerate(live_script.SUMMARY) if (self.L or 0) >= s[0]]
        if not got:
            return 0, None
        n, (at, md, mp) = got[-1]
        return n, {"md": md, "map": mp, "upto": at}

    def live_status(self, since=0, rev=None, srev=None):
        if self.L is None:
            return {"phase": "idle", "error": None, "items": [], "total": 0, "rev": 0, "reset": rev != 0, "draft": None,
                    "elapsed": 0, "device": "", "lag": None, "job": None, "level": 0, "warnings": [], "ai": None,
                    "srev": 0, "view": "", "summary": None}
        items, draft = self._live_lines()
        n, summ = self._live_summary()
        L = self.L
        speaking = draft is not None
        fixed = sum(1 for x in items if x.get("ai") == "fix")
        return {"phase": "live" if L > 0.3 else "loading", "error": None, "items": items, "total": len(items),
                "rev": f"{L:.2f}", "reset": True, "draft": draft, "elapsed": L, "device": "CUDA 13 · NVIDIA GPU",
                "lag": 0.9, "job": None, "level": (22 + 14 * abs(((L * 7) % 2) - 1)) if speaking else 1, "warnings": [],
                "ai": {"busy": "", "secs": {"tr": 1.2, "fix": 2.6, "sum": 9.4}, "fixed": fixed,
                       "usage": {"in": int(L * 820), "hit": int(L * 610), "out": int(L * 95), "yuan": L * 0.0011, "unknown": False}},
                "srev": n, "view": "", "summary": summ if srev != n else None}

    def live_caption(self):
        items, draft = self._live_lines()
        return {"items": [{"text": x["text"], "tr": x["tr"], "trp": not x["tr"]} for x in items[-8:]],
                "open": draft["text"] if draft else "", "phase": "live" if self.L is not None else "idle",
                "style": {"size": 30, "opacity": 0.6, "lines": 2, "tr": True, "tr_scale": 0.8}}

    def live_overlay_size(self, *a):
        return None

    def live_overlay_size_done(self):
        return None

    def jobs(self):
        js = super().jobs()
        return js if self.p is None or self.p >= 1 else [j for j in js if j["id"] != JID]

    def status(self):
        s = super().status()
        if self.p is None:
            return s
        job = store.load_job(JID)
        if self.p >= 1:
            s.update(running=False, finished=JID, current=None, error=None)
            return s
        total = sum(w for _, w, _, _ in PHASES)
        done, pcts = round(self.p * total, 6), {}  # 取整：停在两段交界时不要显示 99%
        for key, w, a, b in PHASES:
            k = max(0.0, min(1.0, done / w))
            if k > 0 or key not in pcts:
                pcts[key] = a + (b - a) * k
            done -= w
        lanes = []
        for key, name in LANES:
            pct = pcts[key]
            state = "完成" if pct >= 100 else "等待" if pct <= 0 else f"{int(pct)}%"
            if key == "deepseek" and self.agent:  # 等粘贴：大纲时 2%，校对时 40%（和流水线一样）
                pct, state = (2 if self.agent == "outline" else 40), "等待粘贴结果"
            lanes.append({"key": key, "name": name, "pct": pct, "state": state})
        segs = job["segments"]
        q = next(x for x in lanes if x["key"] == "qwen")["pct"] / 100
        heard = [x for x in segs if x["b"] <= q * job["duration"] + 0.5][-6:]
        s.update(running=True, finished=None, index=0, total=1, queue_pct=self.p * 100, current={
            "id": JID, "name": script.NAME, "lang": "mix", "opt": True, "compare": True, "diarize": False,
            "pct": self.p * 100, "elapsed": self.p * FAKE_TOTAL, "remaining": (1 - self.p) * FAKE_TOTAL,
            **({"agent": {"k": "demo-" + self.agent, "step": self.agent}} if self.agent else {}),
            "duration": job["duration"], "device": job["device"], "lanes": lanes,
            "stream": [{"t": x["a"], "text": x["qwen"]} for x in heard], "stream_name": "Qwen3-ASR"})
        return s


def init_config(kind="api"):
    """每份演示开始时的设置。录制时要点的选项事先都不选（点的按钮本来就选中就没必要点），不点的事先设好：
    api：新建页是快速模式（点成精准），校对用 GPT-6 Luna（low），翻译跟着校对 AI；
    agent：精准模式，同样从 GPT-6 Luna 开始，录制时在设置里切成复制给 Agent；
    live：实时页只开麦克风、识别中文、AI 都关（点成系统声音、日语、翻成简体中文、修正字幕和纪要），
    即时译文 DeepSeek、定稿和纪要 GPT-6 Luna 事先选好。"""
    store.save_config({"ffmpeg": FFMPEG, "lang": "mix", "mode": "fast" if kind == "api" else "accurate", "formats": ["SRT"],
                      "diarize": False, "apis": APIS, "proof_engine": "api:a1", "tr_engine": "proof",
                      "live": {"sources": [1], "lang": "zh", "engine": "local", "info": live_script.INFO,
                               "ai": {"fix": False, "summary": False, "tr": "", "fast": "api:a2", "acc": "api:a1",
                                      "sum_eng": "", "tone": "cute"}}})


SHIM = """<script>
window.pywebview = { api: new Proxy({}, { get: (_, name) => async (...args) => {
  const r = await fetch('/rpc/' + name, { method: 'POST', body: JSON.stringify(args) });
  return r.json();
} }) };
</script>"""


class Handler(app.Handler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/t/", "/t"):
            html = (app.UI / "index.html").read_text(encoding="utf-8").replace('<script src="app.js">', SHIM + '<script src="app.js">')
            return self._bytes(html.encode(), "text/html; charset=utf-8")
        if path == "/t/overlay":  # 悬浮字幕窗：同样换成普通请求，并补发 pywebviewready
            html = (app.UI / "overlay.html").read_text(encoding="utf-8").replace("<script>", SHIM + "<script>", 1)
            html = html.replace("</body>", "<script>window.dispatchEvent(new Event('pywebviewready'));</script></body>")
            return self._bytes(html.encode(), "text/html; charset=utf-8")
        if path.startswith("/demo/") and (HERE / path[6:]).is_file() and "/" not in path[6:]:
            return self._send_file(HERE / path[6:])
        super().do_GET()

    def _bytes(self, body, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        name = self.path.rsplit("/", 1)[1]
        args = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._bytes(json.dumps(getattr(api, name)(*args), ensure_ascii=False).encode(), "application/json")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if "--fresh" in sys.argv or not VIDEO.exists():
        synth()
        scene()
    init_config()
    make_job()
    app.TOKEN = "t"
    api = DemoApi()
    print(f"http://127.0.0.1:{PORT}/t/", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
