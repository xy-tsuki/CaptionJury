"""实时转写的音频部分：录麦克风和系统声音，按停顿切段。

切段（Segmenter）只处理 16 kHz 单声道 16 位 PCM，不依赖录音库，单元测试直接喂数据。
录音（Capture）：Windows 用 PyAudioWPatch（带 WASAPI loopback 的 PyAudio 分支），只在开始实时转写时才导入；
Mac 每个音源起一个 audiocap 子进程（native/mac/audiocap.swift，麦克风和 Process Tap 录系统声音），读它的 stdout。
"""
import array
import audioop  # Python 3.11 还有（3.13 才去掉），重采样和混音用它比纯 Python 快得多
import json
import math
import subprocess
import threading
import time

from . import platform

RATE = 16000
FRAME = 480  # 30 毫秒一帧，按帧判断有没有人声
MIN_RMS = 120  # 低于这个音量一律算静音（约 -49 dBFS）
LOUD = 3.0  # 比环境噪声响这么多倍算人声


def rms(pcm):
    """一段 16 位 PCM 的均方根音量。"""
    a = array.array("h", pcm)
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a))


class Segmenter:
    """按音量做人声检测，在停顿处把音频切成 3–8 秒一段。

    feed() 每次喂一块 PCM，返回这块里产生的事件（样本编号都从录音开头算）：
    - ("seg", 起点, 终点)：切下来的一段，交给模型识别；
    - ("draft", 起点, 终点)：一段说了 draft_after 秒还没切下来时，每隔 draft_every 秒出一次，让界面先看到草稿。
    """

    def __init__(self, min_len=3.0, max_len=8.0, pause=0.3, end_pause=0.7, pad=0.2, min_speech=0.25,
                 draft_after=2.0, draft_every=1.5, gap=3.0):
        r = RATE
        self.gap = int(gap * r)
        self.min_len, self.max_len = int(min_len * r), int(max_len * r)
        self.pause, self.end_pause, self.pad = int(pause * r), int(end_pause * r), int(pad * r)
        self.min_speech = int(min_speech * r)
        self.draft_after, self.draft_every = int(draft_after * r), int(draft_every * r)
        self.n = 0  # 已经处理过的样本数
        self.rest = b""  # 不够一帧的尾巴，留到下次
        self.floor = None  # 环境噪声音量，随时更新
        self.start = None  # 正在说的这段从哪个样本开始；None 表示现在没有打开的段
        self.last_voice = 0  # 最近一帧人声的结束位置
        self.voiced = 0  # 这段里有人声的样本数
        self.frames = []  # 这段里每帧的 (结束位置, 音量, 是不是人声)，太长时找最安静的地方下刀
        self.last_draft = 0
        self.cut_floor = 0  # 下一段最早从哪里开始（不和上一段重叠）

    def threshold(self):
        return max(MIN_RMS, (self.floor or 0) * LOUD)

    def _noise(self, level):
        # 最小值跟踪：比当前噪声低时很快跟下去，否则不管这一帧多响，都只极慢地往上爬（约 20 秒翻一倍）。
        # 以前把低于门限的帧都当噪声、按 2% 往上调，连续讲话时字和字之间的弱音也算进去，
        # 几秒内噪声就涨到讲话音量的一半，门限超过大部分人声，整段被当成静音丢掉。
        if self.floor is None:
            self.floor = max(level, 1.0)
        elif level < self.floor:
            self.floor = self.floor * 0.7 + level * 0.3
        else:
            self.floor *= 1.0011

    def _open(self, frame_start):
        # 和上一段隔得不远（GAP 秒内）就从上一段的终点接着切，中间的音频不丢：
        # 停顿里常有轻声的字尾、换气后的弱音，交给模型判断比按音量扔掉稳妥
        if self.cut_floor and frame_start - self.cut_floor <= self.gap:
            self.start = self.cut_floor
        else:
            self.start = max(self.cut_floor, frame_start - self.pad)
        self.voiced = 0
        self.frames = []
        self.last_draft = 0

    def _close(self, end):
        """切下 [start, end)，返回事件；不够 min_speech 秒人声的（咳嗽、敲桌子）直接丢掉。"""
        ev = [("seg", self.start, end)] if self.voiced >= self.min_speech else []
        self.cut_floor = end
        self.start = None
        self.frames = []
        return ev

    def feed(self, pcm):
        data = self.rest + pcm
        size = FRAME * 2
        whole = len(data) - len(data) % size
        self.rest = data[whole:]
        out = []
        for i in range(0, whole, size):
            out += self._frame(data[i:i + size])
        return out

    def _frame(self, pcm):
        begin = self.n
        self.n += FRAME
        end = self.n
        level = rms(pcm)
        voice = level > self.threshold()
        self._noise(level)
        if self.start is None:
            if not voice:
                return []
            self._open(begin)
        self.frames.append((end, level, voice))
        if voice:
            self.last_voice = end
            self.voiced += FRAME
        silence = end - max(self.last_voice, self.start)
        length = end - self.start
        if silence >= self.end_pause:  # 一句话说完了
            return self._close(min(end, self.last_voice + self.pad))
        if silence >= self.pause and length >= self.min_len:  # 够长了，又碰上停顿：在停顿中间切
            return self._close(self.last_voice + silence // 2)
        if length >= self.max_len:  # 一直没停：在后半段最安静的一帧中间切，剩下的接着算下一段
            return self._force_cut()
        if voice and length >= self.draft_after and end - self.last_draft >= self.draft_every:
            self.last_draft = end
            return [("draft", self.start, end)]
        return []

    def _force_cut(self):
        lo = self.start + self.min_len
        cands = [f for f in self.frames if f[0] >= lo] or self.frames
        quiet = min(cands, key=lambda f: f[1])
        cut = quiet[0] - FRAME // 2
        ev = [("seg", self.start, cut)] if self.voiced >= self.min_speech else []
        left = [f for f in self.frames if f[0] > cut]
        self.start = cut
        self.cut_floor = cut
        self.frames = left
        self.voiced = sum(FRAME for f in left if f[2])
        self.last_draft = 0
        return ev

    def flush(self):
        """录音结束：把还没切下来的那段切掉。"""
        if self.start is None:
            return []
        return self._close(min(self.n, self.last_voice + self.pad))


def devices():
    """可选的音源：麦克风和系统声音（各输出设备的 loopback），默认设备排第一。

    index 在 Windows 上是 PyAudio 的设备编号（整数），Mac 上是设备 UID（字符串，系统声音是 "system"）。"""
    if platform.IS_MAC:
        r = subprocess.run([str(platform.audiocap()), "list"], capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise RuntimeError(r.stderr.strip().removeprefix("error ") or "列出音源失败")
        return json.loads(r.stdout)
    import pyaudiowpatch as pa
    p = pa.PyAudio()
    try:
        wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
        default_in = wasapi["defaultInputDevice"]
        try:
            default_loop = p.get_default_wasapi_loopback()["index"]
        except (OSError, LookupError):
            default_loop = None
        mics, loops = [], []
        for d in p.get_device_info_generator_by_host_api(host_api_index=wasapi["index"]):
            if d["maxInputChannels"] < 1:
                continue
            item = {"index": d["index"], "name": d["name"].replace(" [Loopback]", "")}
            if d.get("isLoopbackDevice"):
                item["default"] = d["index"] == default_loop
                loops.append(item)
            else:
                item["default"] = d["index"] == default_in
                mics.append(item)
        key = lambda x: not x["default"]
        return {"mic": sorted(mics, key=key), "loop": sorted(loops, key=key)}
    finally:
        p.terminate()


class Capture:
    """同时录一个或几个音源，重采样成 16 kHz 单声道，混在一起每 100 毫秒交给 on_pcm 一块。

    WASAPI loopback 在没有声音播放时不送数据，所以按真实时间补静音，几个音源才对得齐；
    某个音源积压超过半秒就丢掉最旧的，不让延迟越攒越大。
    """

    BLOCK = 0.1

    def __init__(self, indexes, on_pcm, on_error=None):
        self.indexes = list(indexes)
        self.on_pcm = on_pcm
        self.on_error = on_error
        self.bufs = [bytearray() for _ in self.indexes]
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.pa = None
        self.streams = []
        self.procs = []  # Mac：各音源的 audiocap 子进程
        self.thread = None

    def start(self):
        if platform.IS_MAC:
            return self._start_mac()
        import pyaudiowpatch as pa
        self.pa = pa.PyAudio()
        try:
            for k, idx in enumerate(self.indexes):
                info = self.pa.get_device_info_by_index(idx)
                ch = min(2, int(info["maxInputChannels"]))
                rate = int(info["defaultSampleRate"])
                self.streams.append(self.pa.open(
                    format=pa.paInt16, channels=ch, rate=rate, input=True, input_device_index=idx,
                    frames_per_buffer=int(rate * 0.05), stream_callback=self._callback(k, ch, rate, pa.paContinue)))
        except Exception:
            self.close()
            raise
        self.thread = threading.Thread(target=self._mix, daemon=True)
        self.thread.start()

    def _start_mac(self):
        """每个音源一个 audiocap 子进程：stderr 第一行报采样率，之后 stdout 是单声道 16 位 PCM。"""
        exe = str(platform.audiocap())
        try:
            for k, idx in enumerate(self.indexes):
                args = ["system"] if idx == "system" else ["mic", str(idx)]
                p = subprocess.Popen([exe] + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.procs.append(p)
                line = p.stderr.readline().decode("utf-8", "replace").strip()  # 等授权框时会停在这里
                if not line.startswith("rate "):
                    p.wait(5)
                    raise RuntimeError(line.removeprefix("error ") or f"录音程序退出（{p.returncode}）")
                rate = int(line.split()[1])
                cb = self._callback(k, 1, rate, None)
                threading.Thread(target=self._read_mac, args=(p, cb), daemon=True).start()
        except Exception:
            self.close()
            raise
        self.thread = threading.Thread(target=self._mix, daemon=True)
        self.thread.start()

    def _read_mac(self, p, cb):
        while True:
            data = p.stdout.read1(4096) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
            if not data:
                break
            cb(data[:len(data) // 2 * 2], 0, None, 0)
        if not self.stop_flag.is_set() and self.on_error:  # 录音程序自己退出了（设备拔掉之类）
            err = p.stderr.read().decode("utf-8", "replace").strip().removeprefix("error ")
            self.on_error(RuntimeError(err or f"录音程序退出（{p.poll()}）"))

    def _callback(self, k, ch, rate, cont):
        state = [None]

        def cb(data, frames, info, status):
            if ch == 2:
                data = audioop.tomono(data, 2, 0.5, 0.5)
            if rate != RATE:
                data, state[0] = audioop.ratecv(data, 2, 1, rate, RATE, state[0])
            with self.lock:
                self.bufs[k] += data
            return (None, cont)

        return cb

    def _mix(self):
        t0 = time.perf_counter()
        sent = 0  # 已经交出去的样本数
        need_max = int(RATE * 0.5) * 2
        while not self.stop_flag.wait(self.BLOCK / 2):
            due = int((time.perf_counter() - t0) * RATE) - sent
            if due < RATE * self.BLOCK:
                continue
            nbytes = due * 2
            parts = []
            with self.lock:
                for b in self.bufs:
                    if len(b) > nbytes + need_max:  # 积压太多：丢掉最旧的
                        del b[:len(b) - nbytes]
                    take = bytes(b[:nbytes])
                    del b[:nbytes]
                    parts.append(take + b"\0" * (nbytes - len(take)))
            out = parts[0]
            for p in parts[1:]:
                out = audioop.add(out, p, 2)
            sent += due
            try:
                self.on_pcm(out)
            except Exception as e:  # 处理出错不能让录音线程悄悄死掉
                if self.on_error:
                    self.on_error(e)
                return

    def close(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(2)
        for s in self.streams:
            try:
                s.stop_stream()
                s.close()
            except OSError:
                pass
        self.streams = []
        for p in self.procs:
            try:
                p.stdin.close()  # audiocap 读到 stdin 结尾就清理退出（删掉建的聚合设备）
                p.wait(3)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
        self.procs = []
        if self.pa:
            self.pa.terminate()
            self.pa = None
