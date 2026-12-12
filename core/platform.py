"""Windows 和 macOS 的差异都收在这里：数据目录、子进程参数、密钥保存、打开文件夹和链接、可执行文件名、暂停进程。

其他模块只调这里的函数，不再自己判断 sys.platform。Mac 版只支持苹果芯片（见 docs/mac-port.md）。
"""
import ctypes
import os
import signal
import subprocess
import sys
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# 传给 subprocess 的额外参数：Windows 上不弹黑窗口（CREATE_NO_WINDOW）；其他系统 creationflags 必须是 0
SUBPROCESS_KW = {"creationflags": 0x08000000} if IS_WIN else {}

# CrispASR 可执行文件名
EXE = "crispasr.exe" if IS_WIN else "crispasr"


def data_home(real=False):
    """数据目录：Windows 是 %LOCALAPPDATA%\\CaptionJury，Mac 是 ~/Library/Application Support/CaptionJury。
    设了 CAPTIONJURY_HOME 时用它（测试用）；real=True 时不管它，返回本机真实的数据目录。"""
    if os.environ.get("CAPTIONJURY_HOME") and not real:
        return Path(os.environ["CAPTIONJURY_HOME"])
    if IS_WIN:
        return Path(os.environ["LOCALAPPDATA"]) / "CaptionJury"
    return Path.home() / "Library" / "Application Support" / "CaptionJury"


def old_home():
    """改名前（Tingxie）的数据目录，只有 Windows 上有；Mac 版从一开始就叫 CaptionJury。"""
    return Path(os.environ["LOCALAPPDATA"]) / "Tingxie" if IS_WIN and os.environ.get("LOCALAPPDATA") else None


def memory_gb():
    """本机内存（苹果芯片是 CPU 和 GPU 共用的统一内存），单位 GB；查不到时返回 None。只在 Mac 上查。"""
    if not IS_MAC:
        return None
    try:
        r = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
        return round(int(r.stdout.strip()) / 1024 ** 3)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def bundled_ffmpeg():
    """安装版自带的 ffmpeg：Windows 在 exe 旁边的 ffmpeg 文件夹，Mac 在 .app 的 Contents/MacOS/ffmpeg 文件夹。"""
    return Path(sys.executable).parent / "ffmpeg" / ("ffmpeg.exe" if IS_WIN else "ffmpeg")


def default_ffmpeg():
    """设置里 ffmpeg 的默认值。Mac 上从访达打开的程序 PATH 里没有 Homebrew 目录，先找常见位置。"""
    if IS_MAC:
        for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
            if Path(p).is_file():
                return p
    return "ffmpeg"


# ---------- 密钥 ----------
# Windows：DPAPI 加密后存进密钥文件，只有当前 Windows 账户能解开。
# Mac：密钥存进登录钥匙串（服务名 CaptionJury，账户名是密钥文件名，比如 deepseek.key），
# 密钥文件里只写一个占位，用来判断「有没有保存密钥」，其他代码不用改。
KEYCHAIN_SERVICE = "CaptionJury"
KEYCHAIN_MARK = b"keychain\n"
_memory = None  # 单元测试用：不为 None 时密钥存在这个字典里，不碰真的钥匙串（memory_secrets）


def memory_secrets():
    """单元测试调用：之后 Mac 上的密钥只存在内存里。"""
    global _memory
    _memory = {}


def save_secret(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if IS_WIN:
        import win32crypt
        path.write_bytes(win32crypt.CryptProtectData(text.encode("utf-8"), "CaptionJury API key", None, None, None, 0))
        return
    if _memory is not None:
        _memory[path.name] = text
    else:
        import keyring
        keyring.set_password(KEYCHAIN_SERVICE, path.name, text)
    path.write_bytes(KEYCHAIN_MARK)


def load_secret(path):
    path = Path(path)
    if not path.exists():
        return None
    if IS_WIN:
        import win32crypt
        return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1].decode("utf-8")
    if _memory is not None:
        return _memory.get(path.name)
    import keyring
    return keyring.get_password(KEYCHAIN_SERVICE, path.name)


def delete_secret(path):
    path = Path(path)
    if _memory is not None:
        _memory.pop(path.name, None)
    elif not IS_WIN:
        import keyring
        from keyring.errors import PasswordDeleteError
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, path.name)
        except PasswordDeleteError:  # 钥匙串里本来就没有
            pass
    path.unlink(missing_ok=True)


def copy_secret(src, dst):
    """把一份密钥复制到另一个文件名下（旧版自定义接口的密钥迁移用）。"""
    if IS_WIN:  # DPAPI 加密的内容和文件名无关，直接复制
        import shutil
        shutil.copyfile(src, dst)
        return
    text = load_secret(src)
    if text:
        save_secret(dst, text)


# ---------- 系统外壳 ----------
def reveal(path):
    """在资源管理器 / 访达里选中这个文件。"""
    if IS_WIN:
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        subprocess.Popen(["open", "-R", str(path)])


def open_url(url):
    """用系统默认浏览器打开链接（调用方先检查过只放行 https）。"""
    if IS_WIN:
        os.startfile(url)
    else:
        subprocess.Popen(["open", url])


def make_executable(path):
    """解压出来的可执行文件：Mac 上补上执行权限，去掉从网上下载带的隔离属性（不然 Gatekeeper 会拦）。"""
    if IS_WIN:
        return
    path = Path(path)
    path.chmod(path.stat().st_mode | 0o755)
    subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(path.parent)], capture_output=True)


def suspend(proc, on):
    """暂停 / 继续一个子进程。"""
    if IS_WIN:
        ntdll = ctypes.WinDLL("ntdll")
        handle = int(proc._handle)
        (ntdll.NtSuspendProcess if on else ntdll.NtResumeProcess)(ctypes.c_void_p(handle))
    else:
        os.kill(proc.pid, signal.SIGSTOP if on else signal.SIGCONT)


# ---------- 显卡锁：桌面端和命令行（cli.py）是两个进程，同一时间只让一边用显卡 ----------
class GpuLock:
    """跨进程的显卡锁：锁住数据目录里的 gpu.lock 文件（Windows 用 msvcrt.locking，Mac 用 fcntl.flock）。

    同一个进程里可以重复 acquire（计数），最后一次 release 才放开。进程退出（包括被强行结束）时系统自动放开，
    所以不会留下锁死的文件。谁拿着锁写在旁边的 gpu.owner 里（锁住的字节在 Windows 上别的进程读不了）。
    """

    def __init__(self, path):
        import threading
        self.path = Path(path)
        self.n = 0
        self.f = None
        self.mu = threading.Lock()

    def _try(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")
        try:
            if IS_WIN:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return None
        return f

    def acquire(self, owner="", wait=False, poll=1.0, stop=lambda: False):
        """拿到锁返回 True。wait 为 False 时拿不到马上返回 False；为 True 时一直等（stop() 为真时放弃，返回 False）。"""
        import time
        while True:
            with self.mu:
                if self.n:
                    self.n += 1
                    return True
                f = self._try()
                if f:
                    self.f, self.n = f, 1
                    try:
                        self.path.with_name("gpu.owner").write_text(f"{owner}\n{os.getpid()}", encoding="utf-8")
                    except OSError:
                        pass
                    return True
            if not wait or stop():
                return False
            time.sleep(poll)

    def release(self):
        with self.mu:
            if not self.n:
                return
            self.n -= 1
            if self.n:
                return
            f, self.f = self.f, None
            self._close(f)

    def mine(self):
        return self.n > 0

    def other(self):
        """别的进程拿着锁时返回它写的说明（例如「命令行转写」），没人拿着或是本进程拿着时返回 None。"""
        if self.n:
            return None
        with self.mu:
            f = self._try()
            if f:
                self._close(f)
                return None
        try:
            return self.path.with_name("gpu.owner").read_text(encoding="utf-8").splitlines()[0] or "另一个程序"
        except (OSError, IndexError):
            return "另一个程序"

    @staticmethod
    def _close(f):
        """放开锁、关掉文件（Mac 上关掉文件就放开了 flock）。"""
        if IS_WIN:
            import msvcrt
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        f.close()


def spawn_detached(cmd, log=None):
    """在后台起一个和当前进程无关的子进程（命令行提交任务后马上返回，转写在它里面跑）。返回进程号。"""
    out = open(log, "ab") if log else subprocess.DEVNULL
    kw = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": out, "close_fds": True}
    if IS_WIN:
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW：关掉命令行窗口也不会把它带走
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        kw["start_new_session"] = True
    p = subprocess.Popen(cmd, **kw)
    if log:
        out.close()
    return p.pid


def pid_alive(pid):
    """这个进程还在不在。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WIN:
        k = ctypes.WinDLL("kernel32")
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
