"""悬浮字幕窗的手动检查（需要图形界面，不需要模型）：用假的实时状态打开悬浮窗，检查字幕、样式、位置、拖动和拉伸。

用法：PY tests/overlay_check.py。会在屏幕上出现一个小的“检查”主窗口（有副屏时放在副屏上，模拟主窗口和悬浮窗
不在同一块屏幕、缩放不同的情况）和悬浮窗，约 10 秒后关掉。用临时数据目录。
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
winpos = app.POS  # Windows 是 core.winpos，Mac 是 core.macwin，函数名一样

api = app.Api()
CAP = [{"text": "大家好，今天我们开组会。"},
       {"text": "先看一下上周的实验结果。", "tr": "先週の実験結果を見ましょう。", "tr_src": "先看一下上周的实验结果。"}]
api._live.state.update(phase="live", items=CAP, cap=CAP,  # 悬浮窗上面是定下来的句子
                       draft={"a": 1, "b": 2, "text": "最近的中国の若者って"})  # 最下面灰色一行是正在说的
api.live_style({"size": 30, "opacity": 0.4})
server = app.Server(("127.0.0.1", 0), app.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
api._url = f"http://127.0.0.1:{server.server_port}/{app.TOKEN}/"
main = webview.create_window("检查", api._url + "overlay.html", width=360, height=200)
result = {}
mons = []  # 窗口起来以后再读：那时进程才设好按显示器的缩放感知，读到的是物理像素


def inside(rect):
    """矩形是否整个落在某块屏幕的工作区里。"""
    return any(w[0] <= rect[0] and w[1] <= rect[1] and rect[2] <= w[2] and rect[3] <= w[3] for w, _, _ in mons)


def wait_open():
    for _ in range(50):
        if api._ov_hwnd:
            return
        time.sleep(0.1)


def fake_drag(dx, dy):
    """Mac：真鼠标没按着，macwin.drag 会立刻返回；换成假的光标，按下后挪 (dx, dy)、按住约 0.3 秒再松开。
    Windows 走页面发的鼠标事件，不用这个。"""
    if not app.platform.IS_MAC:
        return
    calls = {"mouse": 0, "held": 0}

    def mouse():  # 第一次（按下时）在原点，之后都在 (dx, dy)
        calls["mouse"] += 1
        return (0, 0) if calls["mouse"] == 1 else (dx, dy)

    def held():  # 按住 20 个轮询周期再松开
        calls["held"] += 1
        return calls["held"] <= 20
    api._drag_fake = {"mouse": mouse, "held": held}


def check():
    time.sleep(1)
    mons[:] = winpos.monitors()
    result["mons"] = mons
    other = [m for m in mons if not m[2]]
    if other:  # 主窗口放到副屏上
        wl, wt, _, _ = other[0][0]
        winpos.set_rect(winpos.handle(main.native), (wl + 100, wt + 100, wl + 460, wt + 300))
        time.sleep(0.5)
    api.live_overlay(True)
    wait_open()
    time.sleep(2)
    w = api._overlay
    rect = winpos.get_rect(api._ov_hwnd)
    result["first"] = rect
    result["first_ok"] = inside(rect) and rect == winpos.place(None, mons)
    result["lines"] = w.evaluate_js("[...document.querySelectorAll('.blk')].map(e => e.className + '|' + e.querySelector('.l').textContent)")
    result["open"] = w.evaluate_js("document.querySelector('.open').textContent")
    result["tr"] = w.evaluate_js("[...document.querySelectorAll('.tr')].map(e => e.textContent)")
    api.live_style({"tr": False})  # 关掉显示译文
    time.sleep(0.8)
    result["tr_off"] = w.evaluate_js("document.querySelectorAll('.tr').length")
    result["size"] = w.evaluate_js("getComputedStyle(document.querySelector('.l')).fontSize")
    result["bg"] = w.evaluate_js("getComputedStyle(document.getElementById('cap')).backgroundColor")
    result["on_top"] = w.on_top
    if os.environ.get("HOLD"):  # 留着看效果：先截一张，改一次大小，再留一会儿（透明是否还在要人眼看）
        time.sleep(float(os.environ["HOLD"]))
        api.live_overlay_size(w.evaluate_js("window.innerWidth") + 120, w.evaluate_js("window.innerHeight") + 40)
        api.live_overlay_size_done()
        time.sleep(float(os.environ["HOLD"]))
    # 模拟鼠标：右下角手柄拖 (+60, +30) 改大小（CSS 像素）；按住字幕区拖动移动窗口
    before = w.evaluate_js("[window.innerWidth, window.innerHeight]")
    fake_drag(60, 30)
    ev = "(t, x, y) => new MouseEvent(t, {bubbles: true, screenX: x, screenY: y, clientX: 10, clientY: 10})"
    w.evaluate_js(f"const E = {ev}; const g = document.getElementById('grip'); g.dispatchEvent(E('mousedown', 0, 0));"
                  "window.dispatchEvent(E('mousemove', 60, 30)); setTimeout(() => window.dispatchEvent(E('mouseup', 60, 30)), 300); 1")
    time.sleep(1.2)
    after = w.evaluate_js("[window.innerWidth, window.innerHeight]")
    result["grip"] = [after[0] - before[0], after[1] - before[1]]
    r0 = winpos.get_rect(api._ov_hwnd)
    fake_drag(-80, -50)
    w.evaluate_js(f"const E2 = {ev}; const c = document.getElementById('cap'); const sx = window.screenX + 10, sy = window.screenY + 10;"
                  "c.dispatchEvent(E2('mousedown', sx, sy)); window.dispatchEvent(E2('mousemove', sx - 80, sy - 50));"
                  "window.dispatchEvent(E2('mouseup', sx - 80, sy - 50)); 1")
    time.sleep(1.0)
    r1 = winpos.get_rect(api._ov_hwnd)
    result["moved"] = [r1[0] - r0[0], r1[1] - r0[1]]
    api.live_overlay(False)
    result["closed"] = api._overlay is None
    result["saved"] = app.store.load_config()["live"].get("overlay_rect")
    api.live_overlay(True)  # 再开：用上次的位置和大小
    wait_open()
    time.sleep(1.5)
    result["reopen"] = list(winpos.get_rect(api._ov_hwnd))
    api.live_overlay(False)
    result["saved2"] = app.store.load_config()["live"].get("overlay_rect")
    main.destroy()


webview.start(check)
print(result)
assert result["first_ok"], result  # 第一次打开就在屏幕里（主屏下方正中）
assert result["lines"] == ["blk old|大家好，今天我们开组会。", "blk|先看一下上周的实验结果。"], result
assert result["open"] == "最近的中国の若者って", result
assert result["size"] == "30px" and "0.4" in result["bg"] and result["on_top"] and result["closed"], result
assert result["tr"] == ["先週の実験結果を見ましょう。"] and result["tr_off"] == 0, result  # 有译文时跟在原文下面，可以关掉
assert result["grip"] == [60, 30], result  # 手柄拖动改了大小
assert result["moved"][0] < 0 and result["moved"][1] < 0, result  # 拖字幕区把窗口往左上移了
assert result["saved"] and result["reopen"] == result["saved"] == result["saved2"], result  # 重开位置大小不变、不会越开越小
print("overlay_check: 通过")
