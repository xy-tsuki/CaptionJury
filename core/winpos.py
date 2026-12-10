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


def handle(native):
    """pywebview 窗口的 native（WinForms 的 Form）换成 Win32 窗口句柄。"""
    return native.Handle.ToInt32()


def get_rect(hwnd):
    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def set_rect(hwnd, rect):
    l, t, r, b = rect
    SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
    ctypes.windll.user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, SWP_NOZORDER | SWP_NOACTIVATE)


HT = ("move", "size")


def dragged(rect, dx, dy, kind, min_size=(0, 0)):
    """按住鼠标挪了 (dx, dy) 物理像素后窗口的新矩形：move 整体平移，size 左上角不动、右下角跟着走（不小于 min_size）。"""
    l, t, r, b = rect
    if kind == "move":
        return (l + dx, t + dy, r + dx, b + dy)
    return (l, t, l + max(min_size[0], r - l + dx), t + max(min_size[1], b - t + dy))


_U32 = None


def _u32():
    """单独一份 user32，设好参数类型（64 位下窗口句柄不被截断），不影响别处用的 ctypes.windll.user32。"""
    global _U32
    if _U32 is None:
        u = ctypes.WinDLL("user32")
        H, I = wintypes.HWND, ctypes.c_int
        u.CreateWindowExW.restype = H
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, I, I, I, I,
                                      H, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        u.SetWindowPos.argtypes = [H, H, I, I, I, I, wintypes.UINT]
        u.SetLayeredWindowAttributes.argtypes = [H, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
        u.ShowWindow.argtypes = [H, I]
        u.DestroyWindow.argtypes = [H]
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.MonitorFromWindow.argtypes = [H, wintypes.DWORD]
        u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), H, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        _U32 = u
    return _U32


def _ghost(rect):
    """改大小时的预览框：一个半透明的深色矩形（系统自带的 STATIC 控件，SS_BLACKRECT），置顶、鼠标点不到、不抢焦点。"""
    u = _u32()
    l, t, r, b = rect
    ex = 0x00080000 | 0x00000008 | 0x00000020 | 0x00000080 | 0x08000000  # LAYERED、TOPMOST、TRANSPARENT、TOOLWINDOW、NOACTIVATE
    h = u.CreateWindowExW(ex, "STATIC", None, 0x80000000 | 0x4, l, t, r - l, b - t, None, None, None, None)  # WS_POPUP | SS_BLACKRECT
    if h:
        u.SetLayeredWindowAttributes(h, 0, 96, 2)  # LWA_ALPHA：约四成不透明
        u.ShowWindow(h, 4)  # SW_SHOWNOACTIVATE
    return h


def drag(hwnd, kind="move", min_size=(0, 0), step=0.008, limit=600, user32=None):
    """按住悬浮窗时由程序自己跟着鼠标挪窗口（move）或改大小（size），松开鼠标才返回 (动过没有, 是否换过显示器)。
    每 step 秒读一次光标位置（GetCursorPos，物理像素）和左键是否按着（GetAsyncKeyState）。
    试过的两种都不行：pywebview 自带的拖动区每动一下鼠标都经过页面和程序之间的接口调一次，一顿一顿的、混合缩放下还会跳；
    发 WM_NCLBUTTONDOWN 交给系统拖：鼠标在 WebView2 的窗口里被它占着，从别的线程发过去系统的拖动根本不开始，
    完全拖不动（2026-12-03 用户反馈）。这样不依赖页面收鼠标事件，坐标也一直是物理像素。
    改大小时拖动中不改真窗口，只挪一个半透明的预览框（_ghost），松手才一次改好：pywebview 的透明窗口一改大小就整块变成
    灰色不透明（要 reshow 才恢复），网页还要跟着重排，边拖边改又卡又灰（2026-12-03 用户反馈）。"""
    import time
    user32 = user32 or ctypes.windll.user32  # 检查脚本可以换成假的（不动真鼠标）
    u = _u32()
    vk = 0x02 if user32.GetSystemMetrics(23) else 0x01  # 左右键对调过时（SM_SWAPBUTTON）物理右键才是主键
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    x0, y0, rect, last = pt.x, pt.y, get_rect(hwnd), None
    sent, sent_at = None, 0.0  # 上一次让真窗口挪去的位置和时间
    mon, crossed = u.MonitorFromWindow(hwnd, 2), False  # MONITOR_DEFAULTTONEAREST
    ghost = _ghost(rect) if kind == "size" else None
    msg = wintypes.MSG()
    move = 0x0004 | 0x0010 | 0x4000 | 0x0001  # NOZORDER、NOACTIVATE、ASYNCWINDOWPOS、NOSIZE
    end = time.monotonic() + limit
    try:
        while user32.GetAsyncKeyState(vk) & 0x8000 and time.monotonic() < end:
            user32.GetCursorPos(ctypes.byref(pt))
            new = dragged(rect, pt.x - x0, pt.y - y0, kind, min_size)
            if ghost and new != last:
                l, t, r, b = last = new
                u.SetWindowPos(ghost, None, l, t, r - l, b - t, 0x0004 | 0x0010)
            elif not ghost and new != sent:
                # 上一次还没挪到（跨过缩放不同的显示器时界面线程要重排一阵）就先不发，免得排一长串、松手后还在追；
                # 最多等 0.15 秒，到时照发最新的位置
                if sent is None or get_rect(hwnd)[:2] == sent[:2] or time.monotonic() - sent_at > 0.15:
                    l, t, r, b = last = sent = new
                    sent_at = time.monotonic()
                    user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, move)
                    crossed = crossed or u.MonitorFromWindow(hwnd, 2) != mon
            while ghost and u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # 预览框是这个线程建的，要在这里处理它的消息
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            time.sleep(step)
        if ghost and last:
            l, t, r, b = last
            user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, 0x0004 | 0x0010)  # 同步改好再 reshow
        elif sent and get_rect(hwnd)[:2] != sent[:2]:  # 最后一个位置被跳过了：补上
            user32.GetCursorPos(ctypes.byref(pt))
            l, t, r, b = last = dragged(rect, pt.x - x0, pt.y - y0, kind, min_size)
            user32.SetWindowPos(hwnd, None, l, t, r - l, b - t, move)
    finally:
        if ghost:
            u.DestroyWindow(ghost)
    return last is not None, crossed


def reshow(hwnd):
    """改完大小后让透明窗口重新透明：pywebview 的透明窗口一改大小，窗体会画上自己的灰色底，整块变成不透明
    （2026-12-02 用户反馈；读像素确认：改大小后各点都变成红色叠灰底的同一个颜色）。隐藏再不激活地显示一次就恢复，
    不抢焦点、置顶不变（试过把窗体底色设成透明、在界面线程里 Hide/Show，前者没用，后者会激活窗口）。"""
    ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    ctypes.windll.user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
