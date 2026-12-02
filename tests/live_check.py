"""实时转写的手动检查（需要本机模型，不进 CI）：把一个音频文件按实时速度当成录音喂进去，跑完存成任务。

用法：PY tests/live_check.py 音频 [zh|ja|mix] [倍速]；环境变量 ENGINE=scribe 或 bailian 改用云端识别。
用临时数据目录，模型路径沿用本机设置（tests/local_models.py）。打印每段从切下到出字的延迟和最后的任务。
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

import local_models  # noqa: E402
from core import live, store  # noqa: E402

local_models.use()  # 沿用本机设置里的模型和运行库路径


class FileCapture:
    """代替 live_audio.Capture：用 ffmpeg 把文件转成 16 kHz 单声道，按倍速每 100 毫秒送一块。"""

    def __init__(self, indexes, on_pcm, on_error=None):
        self.on_pcm, self.stop_flag = on_pcm, threading.Event()

    def start(self):
        cfg = store.load_config()
        self.pcm = subprocess.run([cfg["ffmpeg"], "-v", "error", "-i", SRC, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                                  capture_output=True, check=True).stdout
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        step, t0 = 3200, time.perf_counter()
        for i in range(0, len(self.pcm), step):
            if self.stop_flag.is_set():
                return
            self.on_pcm(self.pcm[i:i + step])
            d = t0 + (i + step) / 32000 / SPEED - time.perf_counter()
            if d > 0:
                time.sleep(d)
        self.done = True

    def close(self):
        self.stop_flag.set()


SRC = sys.argv[1]
LANG = sys.argv[2] if len(sys.argv) > 2 else "mix"
SPEED = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
live.Capture = FileCapture

s = live.Session()
s.start([0], LANG, engine=os.environ.get("ENGINE", "local"))  # ENGINE=scribe / bailian 走云端识别（临时数据目录里要有密钥）
t0 = time.time()
seen, rev, shown = 0, None, {}
while s.state["phase"] in ("loading", "live", "saving"):
    st = s.status(seen, rev)
    if st["reset"]:  # 第二遍定稿替换了暂定段：只打印新出现的定稿
        seen = 0
    for it in st["items"]:
        key = (it["a"], it["text"])
        if key not in shown:
            shown[key] = 1
            tag = "定稿" if it["st"] == "final" else "暂定"
            print(f"[{it['a']:7.2f}–{it['b']:7.2f}] {tag} 延迟 {st['lag']}s  {it['text']}")
    seen, rev = st["total"], st["rev"]
    if st["phase"] == "live" and s.cap and getattr(s.cap, "done", False):
        s.stop()
    if st["phase"] == "error":
        break
    time.sleep(0.2)
while s.state["phase"] == "saving":
    time.sleep(0.2)
print("结束：", s.state["phase"], s.state["error"], "设备", s.state["device"], "警告", s.state.get("warnings"))
if s.state["job"]:
    j = store.load_job(s.state["job"])
    print("任务", j["id"], j["name"], f"{j['duration']:.1f}s", len(j["segments"]), "条")
    for seg in j["segments"][:8]:
        print("  ", seg["a"], seg["b"], seg["text"])
