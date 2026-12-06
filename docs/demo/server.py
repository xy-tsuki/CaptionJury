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
from core import store, translate  # noqa: E402
import script  # noqa: E402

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


# 演的进度：各步骤按顺序跑，权重是大致的用时比例
LANES = [("extract", "提取音频", 1), ("vad", "语音检测", 1), ("qwen", "Qwen3-ASR", 6), ("mimo", "MiMo-V2.5-ASR", 4),
         ("whisper", "Whisper large-v3", 3), ("qwen2", "Qwen3-ASR 复核", 4), ("deepseek", "AI 校对", 4)]
FAKE_TOTAL = 96  # 演的总用时（秒）


class DemoApi(app.Api):
    p = None  # None 还没开始；0–1 转写中；≥1 转写完

    def demo_progress(self, p):
        self.p = p
        return {}

    def config(self):
        c = super().config()
        c.update(has_key=True, proof_mode="api", proof_provider="deepseek", mode="accurate", lang="mix",
                 formats=["SRT"], diarize=False, backups_active={"zh": ["MiMo"], "ja": ["Whisper"]},
                 backups_keys={"zh": ["mimo"], "ja": ["whisper"]},
                 speed={"extract": 0.01, "vad": 0.01, "qwen": 0.25, "mimo": 0.4, "whisper": 0.3, "qwen2": 0.25, "deepseek": 0.3})
        for x in c.get("choices", []) + c.get("apis", []):  # 演示里校对 AI 当作已经填好密钥
            if x.get("id") in ("api:a1", "a1"):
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

    def translate_start(self, jid, target, only="new", ids=None, engine=None):
        self.trp, self.tr_target = 0, target
        return {}

    def demo_tr_progress(self, p):
        """录制脚本推翻译进度；到 1 时把 script.py 里的译文按句写进任务（字段和真翻译一样）。"""
        if p >= 1 and (self.trp or 0) < 1:
            job = store.load_job(JID)
            gs = translate.groups(job["segments"])  # 每句一组，顺序和 script.LINES 一样（单条的句子拆条后不带 src）
            assert len(gs) == len(script.LINES), "示例对话的句子被拆开或合并了，译文对不上"
            for g, ln in zip(gs, script.LINES):
                translate.set_result(g, ln["tr"], "ai")
            job["tr_lang"] = self.tr_target
            store.save_job(job)
        self.trp = p
        return {}

    def translate_status(self):
        if self.trp is None:
            return super().translate_status()
        n = len(script.LINES)
        s = {"running": self.trp < 1, "jid": JID, "done": min(n, int(self.trp * n)), "total": n,
             "engine": "DeepSeek · deepseek-flash", "error": None, "result": None}
        if self.trp >= 1:
            s["result"] = {"done": n, "ask": 0, "keep": 0, "failed": 0}
        return s

    def export(self, jid, formats, content=None):
        """照常导出到临时目录，但给界面看的路径换成通用的，动画里不露出本机目录。"""
        out = super().export(jid, formats, content)
        return out if isinstance(out, dict) else ["D:\\视频\\" + Path(f).name for f in out]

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
        total = sum(w for *_, w in LANES)
        done, lanes, at = self.p * total, [], None
        for key, name, w in LANES:
            pct = max(0.0, min(1.0, done / w)) * 100
            done -= w
            if 0 < pct < 100 and at is None:
                at = key
            lanes.append({"key": key, "name": name, "pct": pct, "state": "完成" if pct >= 100 else "等待" if pct <= 0 else f"{int(pct)}%"})
        segs = job["segments"]
        q = next(x for x in lanes if x["key"] == "qwen")["pct"] / 100
        heard = [x for x in segs if x["b"] <= q * job["duration"] + 0.5][-6:]
        s.update(running=True, finished=None, index=0, total=1, queue_pct=self.p * 100, current={
            "id": JID, "name": script.NAME, "lang": "mix", "opt": True, "compare": True, "diarize": False,
            "pct": self.p * 100, "elapsed": self.p * FAKE_TOTAL, "remaining": (1 - self.p) * FAKE_TOTAL,
            "duration": job["duration"], "device": job["device"], "lanes": lanes,
            "stream": [{"t": x["a"], "text": x["qwen"]} for x in heard], "stream_name": "Qwen3-ASR"})
        return s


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
    store.save_config({"ffmpeg": FFMPEG, "lang": "mix", "mode": "accurate", "formats": ["SRT"], "diarize": False})
    make_job()
    app.TOKEN = "t"
    api = DemoApi()
    print(f"http://127.0.0.1:{PORT}/t/", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
