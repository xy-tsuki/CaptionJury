"""Mac 上悬浮字幕窗的摆放、拖动和改大小，函数名和 core/winpos.py 一样，app.py 按系统二选一。

坐标统一换成“左上角原点、向下为正”的点（Cocoa 原生是左下角原点），这样 winpos 里的纯函数
（place 算摆放位置、dragged 算拖动后的矩形）两边共用。Mac 没有混合缩放的问题，缩放一律按 1。
pywebview 在 Mac 上的 window.native 就是 NSWindow。
"""
import threading
import time

from . import winpos

SIZE = winpos.SIZE
HT = winpos.HT


def _appkit():
    import AppKit
    return AppKit


def _top():
    """主屏（菜单栏所在的那块）高度：Cocoa 坐标和左上角原点坐标互换用。"""
    return _appkit().NSScreen.screens()[0].frame().size.height


def _on_main(fn):
    """AppKit 的窗口只能在主线程改；js_api 的调用在别的线程，排到主线程跑并等它做完（最多 0.2 秒）。"""
    AppKit = _appkit()
    if AppKit.NSThread.isMainThread():
        fn()
        return
    from PyObjCTools import AppHelper
    done = threading.Event()

    def run():
        try:
            fn()
        finally:
            done.set()
    AppHelper.callAfter(run)
    done.wait(0.2)


def handle(native):
    return native


def monitors():
    """[(工作区矩形 (l, t, r, b), 缩放, 是否主屏)]，工作区去掉了菜单栏和程序坞。"""
    AppKit = _appkit()
    top = _top()
    out = []
    for i, s in enumerate(AppKit.NSScreen.screens()):
        v = s.visibleFrame()
        l, t = int(v.origin.x), int(top - v.origin.y - v.size.height)
        out.append(((l, t, l + int(v.size.width), t + int(v.size.height)), 1.0, i == 0))
    return out


def place(saved, mons, size=SIZE):
    return winpos.place(saved, mons, size)


def setup(win):
    """在所有桌面（含全屏应用的桌面）上都显示，层级高过普通置顶窗口。"""
    AppKit = _appkit()

    def run():
        win.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                   | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                                   | AppKit.NSWindowCollectionBehaviorStationary
                                   | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
        win.setLevel_(AppKit.NSStatusWindowLevel)
    _on_main(run)


def get_rect(win):
    f = win.frame()
    l, t = int(f.origin.x), int(_top() - f.origin.y - f.size.height)
    return (l, t, l + int(f.size.width), t + int(f.size.height))


def set_rect(win, rect):
    AppKit = _appkit()
    l, t, r, b = rect
    frame = AppKit.NSMakeRect(l, _top() - b, r - l, b - t)
    _on_main(lambda: win.setFrame_display_(frame, True))


def _mouse():
    AppKit = _appkit()
    p = AppKit.NSEvent.mouseLocation()
    return p.x, _top() - p.y


def drag(win, kind="move", min_size=(0, 0), step=0.016, limit=600, mouse=None, held=None):
    """跟着光标挪窗口（move）或按左上角不动改大小（size），左键松开才返回 (动过没有, 跨过显示器没有)。

    mouse / held 给检查脚本换成假的光标和按键。Mac 上透明窗口改大小不会变灰，边拖边改。"""
    AppKit = _appkit()
    mouse = mouse or _mouse
    held = held or (lambda: AppKit.NSEvent.pressedMouseButtons() & 1)
    rect0 = get_rect(win)
    x0, y0 = mouse()
    last, t_end = rect0, time.time() + limit
    while held() and time.time() < t_end:
        x, y = mouse()
        rect = winpos.dragged(rect0, int(x - x0), int(y - y0), kind, min_size)
        if rect != last:
            set_rect(win, rect)
            last = rect
        time.sleep(step)
    return last != rect0, False


def reshow(win):
    """Windows 上透明窗口改大小后要重新显示才恢复透明；Mac 不用。"""
