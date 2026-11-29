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
    api.live_style({"lines": 3})  # 三行：两条旧的 + 草稿
    time.sleep(0.8)
    result["lines3"] = w.evaluate_js("document.querySelectorAll('.l').length")
    w.move(120, 140)
    api.live_overlay_size(500, 120)
    time.sleep(0.8)
    result["size_now"] = w.evaluate_js("[window.innerWidth, window.innerHeight]")
    # 模拟鼠标：右下角手柄拖 (+60, +30) 改大小；按住字幕区拖动移动窗口
    ev = "(t, x, y) => new MouseEvent(t, {bubbles: true, screenX: x, screenY: y, clientX: 10, clientY: 10})"
    w.evaluate_js(f"const E = {ev}; const g = document.getElementById('grip'); g.dispatchEvent(E('mousedown', 0, 0));"
                  "window.dispatchEvent(E('mousemove', 60, 30)); setTimeout(() => window.dispatchEvent(E('mouseup', 60, 30)), 300); 1")
    time.sleep(1.2)
    result["grip"] = w.evaluate_js("[window.innerWidth, window.innerHeight]")
    w.evaluate_js(f"const E2 = {ev}; document.getElementById('cap').dispatchEvent(E2('mousedown', 0, 0));"
                  "window.dispatchEvent(E2('mousemove', 310, 260)); window.dispatchEvent(E2('mouseup', 310, 260)); 1")
    time.sleep(1.0)
    result["dragged"] = list(api._ov_geom[:2])
    api.live_overlay(False)
    result["closed"] = api._overlay is None
    result["saved"] = app.store.load_config()["live"].get("overlay")
    api.live_overlay(True)  # 再开：用上次的位置和大小
    time.sleep(1.5)
    result["reopen"] = [api._overlay.x, api._overlay.y] + api._overlay.evaluate_js("[window.innerWidth, window.innerHeight]")
    result["geom"] = list(api._ov_geom)
    api.live_overlay(False)
    result["saved2"] = app.store.load_config()["live"].get("overlay")
    main.destroy()


webview.start(check)
print(result)
assert result["lines"] == ["l old|先看一下上周的实验结果。", "l draft|最近的中国の若者って"], result
assert result["size"] == "36px" and "0.4" in result["bg"] and result["closed"], result
assert result["lines3"] == 3, result
assert result["grip"] == [560, 150], result  # 手柄拖动改了大小
assert result["dragged"] == [300, 250], result  # 拖字幕区移动了窗口（鼠标位置减去按下处的 10, 10）
assert result["saved"] == [300, 250, 560, 150], result
assert result["reopen"] == result["saved"] and result["saved2"] == result["saved"], result  # 重开大小不变、不会越开越小
print("overlay_check: 通过")
