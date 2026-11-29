"""悬浮字幕窗的手动检查（需要图形界面，不需要模型）：用假的实时状态打开悬浮窗，读窗口里的字幕和样式，几秒后关掉。

用法：PY tests/overlay_check.py。悬浮窗会在屏幕下方出现约 5 秒。用临时数据目录。
"""
import http.server
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

import webview  # noqa: E402

import app  # noqa: E402

api = app.Api()
api._live.state.update(phase="live", items=[{"text": "大家好，今天我们开组会。"}, {"text": "先看一下上周的实验结果。"}],
                       draft={"a": 1, "b": 2, "text": "最近的中国の若者って"})
api.live_style({"size": 36, "opacity": 0.4})
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
api._url = f"http://127.0.0.1:{server.server_port}/{app.TOKEN}/"
main = webview.create_window("检查", api._url + "overlay.html", hidden=True)
result = {}


def check():
    api.live_overlay(True)
    w = api._overlay
    time.sleep(4)
    result["lines"] = w.evaluate_js("[...document.querySelectorAll('.l')].map(e => e.className + '|' + e.textContent)")
    result["size"] = w.evaluate_js("getComputedStyle(document.querySelector('.l.draft')).fontSize")
    result["bg"] = w.evaluate_js("getComputedStyle(document.getElementById('cap')).backgroundColor")
    result["body"] = w.evaluate_js("getComputedStyle(document.body).backgroundColor")
    result["on_top"] = w.on_top
    api.live_overlay(False)
    result["closed"] = api._overlay is None
    main.destroy()


webview.start(check)
print(result)
assert result["lines"] == ["l old|先看一下上周的实验结果。", "l draft|最近的中国の若者って"], result
assert result["size"] == "36px" and "0.4" in result["bg"] and result["closed"], result
print("overlay_check: 通过")
