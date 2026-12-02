"""悬浮窗的位置：直接用 Windows 的物理像素摆放，不经过 pywebview 的“逻辑像素”换算。

主屏 150%、副屏 100% 这类混合缩放下，pywebview 建窗和 moved 事件按不同屏幕的缩放换算，
悬浮窗会落到屏幕外面（2026-11-30 实测存下来的位置是 y=1920，主屏逻辑高度只有 1440），只在任务栏里能看到。
所以位置一律用 GetWindowRect / SetWindowPos 的物理像素，摆之前按各显示器的工作区（不含任务栏）校正。
place() 是纯函数，单元测试直接用；其余函数调 Windows 接口。
"""
import ctypes
from ctypes import wintypes

SIZE = (960, 240)  # 第一次打开时的大小（放得下两句加译文、再加正在说的那行）（按 100% 缩放算，乘上所在屏幕的缩放）
BOTTOM = 60  # 第一次打开时离任务栏多远


def place(saved, monitors, size=SIZE):
    """算悬浮窗该放在哪：返回 (left, top, right, bottom) 物理像素。

    saved 是上次存的矩形（物理像素）或 None；monitors 是 [(工作区矩形, 缩放, 是否主屏)]。
    上次的矩形有一半以上（窗口比屏幕大时按屏幕面积的一半）落在某块屏幕的工作区里，就挪进那块屏幕的工作区（尺寸太大时缩到工作区大小）；
    否则放在主屏工作区的下方正中。
    """
    if not monitors:
        return tuple(saved) if saved else (0, 0, size[0], size[1])
    if saved and len(saved) == 4:
        l, t, r, b = saved
        area = max(1, (r - l) * (b - t))
        for (wl, wt, wr, wb), _, _ in monitors:
            ix = max(0, min(r, wr) - max(l, wl))
            iy = max(0, min(b, wb) - max(t, wt))
            if ix * iy * 2 >= min(area, (wr - wl) * (wb - wt)):  # 窗口比屏幕还大时按屏幕面积算
                w, h = min(r - l, wr - wl), min(b - t, wb - wt)
                x = min(max(l, wl), wr - w)
                y = min(max(t, wt), wb - h)
                return (x, y, x + w, y + h)
    (wl, wt, wr, wb), scale, _ = next((m for m in monitors if m[2]), monitors[0])
    w, h = min(int(size[0] * scale), wr - wl), min(int(size[1] * scale), wb - wt)
    x = wl + (wr - wl - w) // 2
    y = max(wt, wb - h - int(BOTTOM * scale))
    return (x, y, x + w, y + h)


def monitors():
    """各显示器的工作区（物理像素）、缩放和是否主屏。"""
    import win32api
    out = []
    for h, _, _ in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(h)
        dx, dy = ctypes.c_uint(), ctypes.c_uint()
        try:
            ctypes.windll.shcore.GetDpiForMonitor(int(h), 0, ctypes.byref(dx), ctypes.byref(dy))
            scale = dx.value / 96 or 1.0
        except OSError:
            scale = 1.0
        out.append((tuple(info["Work"]), scale, bool(info["Flags"] & 1)))
    return out


def get_rect(hwnd):
    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def set_rect(hwnd, rect):
    l, t, r, b = rect
    SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
    ctypes.windll.user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, SWP_NOZORDER | SWP_NOACTIVATE)


HT = {"move": 2, "size": 17}  # HTCAPTION、HTBOTTOMRIGHT


def grab(hwnd, kind="move"):
    """按住悬浮窗时交给 Windows 自己拖动（move）或从右下角改大小（size），等松开鼠标才返回。
    以前用 pywebview 的拖动区域和脚本改大小：鼠标每动一下都经过页面和程序之间的接口调一次，拖起来一顿一顿的，
    混合缩放的多屏下坐标换算还会跳（2026-12-03 用户反馈）。系统自己的拖动是平滑的，坐标也按物理像素。"""
    user32 = ctypes.windll.user32
    user32.ReleaseCapture()
    user32.SendMessageW(hwnd, 0x00A1, HT[kind], 0)  # WM_NCLBUTTONDOWN：当作按在标题栏 / 右下角上


def reshow(hwnd):
    """改完大小后让透明窗口重新透明：pywebview 的透明窗口一改大小，窗体会画上自己的灰色底，整块变成不透明
    （2026-12-02 用户反馈；读像素确认：改大小后各点都变成红色叠灰底的同一个颜色）。隐藏再不激活地显示一次就恢复，
    不抢焦点、置顶不变（试过把窗体底色设成透明、在界面线程里 Hide/Show，前者没用，后者会激活窗口）。"""
    ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    ctypes.windll.user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
