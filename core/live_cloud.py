"""实时转写的云端识别：录音不经过本机模型，直接流式推给云端，边说边回文字。

三家（2026-12-02 用名言集实测，见 decisions）：
- ElevenLabs Scribe v3 Live：0.22 美元/小时，带词库再 0.05（2026-12-02 价格页核实），按推上去的音频时长计费，静音也算钱；
  词库给 keyterms；回来的定稿带逐字时间。
- 阿里云百炼 qwen3-asr-flash-realtime：北京地域 0.00033 元/秒（约 1.2 元/小时）；
  不返回逐字时间，只有服务端断句给的起止时间；词库放 corpus.text（文档没写，接口收下了，效果不明显）。
- xAI Grok Voice Transcribe 2.0：流式 0.20 美元/小时（批量的两倍）；音频走二进制帧（不用 base64），
  要等服务端回 transcript.created 再推；词库给 keyterm（可重复）；带逐词时间。名言集 9.31%，不如前两家。

都用服务端的人声检测断句（不用本机的 Segmenter）：说完一句回一条定稿，说的过程中不断回草稿。
密钥和云端转写备用模型共用（keys\\elevenlabs.key、keys\\qwen.key、keys\\xai.key）。
连接中途断了（网络、会话超时）自动重连，重连期间的录音排着队，连上后接着推。
"""
import base64
import json
import queue
import threading
import time
from urllib.parse import urlencode, urlsplit

from . import cloud_asr, store, ws
from .live_audio import RATE

# 编号 -> 给界面看的名字、密钥文件名（和 cloud_asr 共用）、计费用的模型名
ENGINES = {
    "scribe": {"label": "ElevenLabs Scribe v3 Live", "short": "Scribe v3", "key": "elevenlabs", "model": "scribe_v3_live",
               "price": "约 2 元/小时"},
    "bailian": {"label": "阿里云百炼 qwen3-asr-flash-realtime", "short": "百炼", "key": "qwen", "model": "qwen3-asr-flash-realtime",
                "price": "约 1.2 元/小时"},
    "grok": {"label": "xAI Grok Voice Transcribe 2.0", "short": "Grok", "key": "xai", "model": "grok-voice-stream",
             "price": "约 1.4 元/小时，准确度不如前两家"},
}
GROK_MODEL = "grok-voice-transcribe-2.0"
CHUNK = RATE // 10 * 2  # 每次推 0.1 秒（3200 字节）
RECONNECT = 5  # 连续重连失败这么多次就报错
FINISH_WAIT = 15  # 结束时最多等这么多秒拿最后一句
SCRIBE_PAUSE = 0.5  # Scribe 停顿多少秒算一句说完（服务端断句）
SCRIBE_MODEL = "scribe_v3_live"  # 名言集 6.03%（v2 Realtime 10.35%），见 decisions


def ready(name):
    return bool(store.get_key(ENGINES[name]["key"]))


def describe(name):
    return f"云端 · {ENGINES[name]['label']}"


class Stream:
    """一条流式识别连接。feed 推录音（16 kHz 单声道 16 位），回调：
    on_partial(文字, 起点秒)：正在说的这句的草稿；起点不知道时为 None；
    on_final(文字, 起点秒, 终点秒, 逐字时间)：说完的一句；逐字时间是 [{"text","t0","t1"}]（厘秒，从录音开头算），没有时为 []；
    on_error(异常)：重连也连不上，转写没法继续。
    时间都从录音开头算：连接建立时记下已推的样本数，服务端给的时间加上它。
    """

    def __init__(self, cfg, name, lang, terms, on_partial, on_final, on_error):
        self.cfg, self.name, self.lang = cfg, name, lang
        self.terms = [t for t in terms if t]
        self.on_partial, self.on_final, self.on_error = on_partial, on_final, on_error
        self.key = store.get_key(ENGINES[name]["key"])
        self.q = queue.Queue()
        self.sent = 0  # 已推上去的样本数（= 从录音开头算的时间）
        self.base = 0  # 当前这条连接的第一个样本在录音里的位置
        self.conn = None
        self.ending = False
        self.done = threading.Event()  # 结束时最后一句回来了（或者连接关了）
        self.stopped = False
        self.end_sent = False  # 结束的那一块已经推上去了：之后回来的定稿就是最后一句
        self.last_b = 0.0  # 最近一条定稿的终点，Scribe 草稿的起点用它估
        self.items = {}  # 百炼：item_id -> 起点毫秒、终点毫秒
        self.created = threading.Event()  # Grok：会话已建立
        self.acc, self.acc_words = [], []  # Grok：这句里已经定下的几小段（is_final）和它们的逐词时间

    # ---------- 连接 ----------
    def _url(self):
        if self.name == "scribe":
            q = [("model_id", SCRIBE_MODEL), ("audio_format", "pcm_16000"), ("commit_strategy", "vad"),
                 ("include_timestamps", "true"), ("vad_silence_threshold_secs", str(SCRIBE_PAUSE))]
            if self.lang in ("zh", "ja"):  # 中日混说不指定，自动识别
                q.append(("language_code", self.lang))
            q += [("keyterms", t) for t in self.terms[:100] if len(t) <= 50]
            return "wss://api.elevenlabs.io/v1/speech-to-text/realtime?" + urlencode(q), {"xi-api-key": self.key}
        if self.name == "grok":
            q = [("model", GROK_MODEL), ("sample_rate", str(RATE)), ("encoding", "pcm"), ("interim_results", "true")]
            if self.lang in ("zh", "ja"):
                q.append(("language", self.lang))
            q += [("keyterm", t) for t in self.terms[:100] if len(t) <= 50]
            return "wss://api.x.ai/v1/stt?" + urlencode(q), {"Authorization": f"Bearer {self.key}"}
        # 百炼：设置里加过百炼接口（比如国际站）时用那个接口的域名
        host = urlsplit(cloud_asr.base_url(self.cfg, "bailian")).hostname or "dashscope.aliyuncs.com"
        return (f"wss://{host}/api-ws/v1/realtime?model=qwen3-asr-flash-realtime",
                {"Authorization": f"Bearer {self.key}", "OpenAI-Beta": "realtime=v1"})

    def _connect(self):
        url, headers = self._url()
        try:
            conn = ws.connect(url, headers)
        except ws.HandshakeError as e:
            if e.status in (401, 403):
                hint = "：ElevenLabs 的密钥要开 Speech to Text 权限" if self.name == "scribe" else ""
                raise RuntimeError(f"{ENGINES[self.name]['short']} 密钥不对或没有权限{hint}") from e
            raise RuntimeError(f"{ENGINES[self.name]['short']} 连不上：{e}") from e
        if self.name == "bailian":
            tr = {"language": self.lang} if self.lang in ("zh", "ja") else {}
            if self.terms:
                tr["corpus"] = {"text": "、".join(self.terms[:100])}
            conn.send(json.dumps({"type": "session.update", "session": {
                "input_audio_format": "pcm", "sample_rate": RATE, "input_audio_transcription": tr,
                "turn_detection": {"type": "server_vad", "threshold": 0.0, "silence_duration_ms": 500}}}))
        self.base = self.sent
        self.items = {}
        self.acc, self.acc_words = [], []
        self.created.clear()
        self.conn = conn
        threading.Thread(target=self._recv, args=(conn,), daemon=True).start()
        if self.name == "grok" and not self.created.wait(10):  # Grok 要等 transcript.created 才能推音频
            conn.close()
            raise RuntimeError("Grok 连上了但服务端没有开始会话")

    def start(self):
        """连上服务端（密钥不对等错误直接抛出），之后在后台线程里推录音。"""
        self._connect()
        threading.Thread(target=self._send_loop, daemon=True).start()

    def feed(self, pcm):
        if not self.ending:
            self.q.put(pcm)

    def _msg(self, pcm):
        b64 = base64.b64encode(pcm).decode()
        if self.name == "scribe":
            return json.dumps({"message_type": "input_audio_chunk", "audio_base_64": b64, "commit": False, "sample_rate": RATE})
        return json.dumps({"type": "input_audio_buffer.append", "audio": b64})

    def _send_loop(self):
        buf = bytearray()
        fails = 0
        while not self.stopped:
            try:
                item = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:  # 结束：把剩下的推完，再叫服务端把最后一句给出来
                self._send_end(bytes(buf))
                return
            buf += item
            while len(buf) >= CHUNK:
                part = bytes(buf[:CHUNK])
                try:
                    if self.conn is None or self.conn.closed:
                        raise ws.Closed(None, "断线")
                    if self.name == "grok":  # Grok 收原始 PCM 二进制帧
                        self.conn.send_bytes(part)
                    else:
                        self.conn.send(self._msg(part))
                except (OSError, ws.Closed):
                    # 断线：重连（这一块没推上去，留着连上后再推）；连续失败太多次就报错
                    fails += 1
                    if fails > RECONNECT:
                        self.stopped = True
                        self.on_error(RuntimeError(f"{ENGINES[self.name]['short']} 连接断了，重连 {RECONNECT} 次都没成功"))
                        return
                    time.sleep(min(8, fails))
                    try:
                        self._connect()
                    except Exception:  # noqa: BLE001  下一轮再试
                        pass
                    break
                fails = 0
                del buf[:CHUNK]
                self.sent += CHUNK // 2

    def _send_end(self, rest):
        try:
            if self.name == "scribe":
                # 最后一块带 commit：服务端把还没定稿的话作为定稿发回来
                pad = rest + b"\0\0" * (RATE // 10)
                self.conn.send(json.dumps({"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(pad).decode(),
                                           "commit": True, "sample_rate": RATE}))
            elif self.name == "grok":
                if rest:
                    self.conn.send_bytes(rest)
                self.conn.send(json.dumps({"type": "audio.done"}))
            else:
                if rest:
                    self.conn.send(self._msg(rest))
                self.conn.send(json.dumps({"type": "session.finish"}))
            self.sent += len(rest) // 2
            self.end_sent = True
        except (OSError, ws.Closed, AttributeError):
            self.done.set()

    # ---------- 收 ----------
    def _recv(self, conn):
        base = self.base / RATE
        try:
            while True:
                m = json.loads(conn.recv())
                self._handle(m, base)
                if self.done.is_set():
                    break
        except (OSError, ws.Closed, ValueError):
            pass
        if self.ending:
            self.done.set()

    def _handle(self, m, base):
        t = m.get("message_type") or m.get("type") or ""
        if t == "partial_transcript":
            if m.get("text"):
                self.on_partial(m["text"], self.last_b)
        elif t == "committed_transcript_with_timestamps":
            text = (m.get("text") or "").strip()
            words = [w for w in m.get("words") or [] if w.get("type") != "spacing" and w.get("text", "").strip()]
            if text:
                a = base + words[0]["start"] if words else self.last_b
                b = base + words[-1]["end"] if words else base + self.sent / RATE - self.base / RATE
                cs = [{"text": w["text"], "t0": round((base + w["start"]) * 100), "t1": round((base + w["end"]) * 100)} for w in words]
                self.last_b = b
                self.on_final(text, a, b, cs)
            if self.end_sent:
                self.done.set()
        elif t == "input_audio_buffer.speech_started":
            self.items[m.get("item_id")] = [m.get("audio_start_ms", 0), None]
        elif t == "input_audio_buffer.speech_stopped":
            self.items.setdefault(m.get("item_id"), [None, None])[1] = m.get("audio_end_ms")
        elif t == "conversation.item.input_audio_transcription.text":
            text = (m.get("text") or "") + (m.get("stash") or "")
            s0 = (self.items.get(m.get("item_id")) or [None])[0]
            if text.strip(" 。"):
                self.on_partial(text, base + s0 / 1000 if s0 is not None else self.last_b)
        elif t == "conversation.item.input_audio_transcription.completed":
            text = (m.get("transcript") or "").strip()
            s0, s1 = self.items.pop(m.get("item_id"), None) or [None, None]
            a = base + s0 / 1000 if s0 is not None else self.last_b
            b = base + s1 / 1000 if s1 is not None else self.sent / RATE
            if text.strip(" 。"):
                self.last_b = b
                self.on_final(text, a, b, [])
        elif t == "transcript.created":
            self.created.set()
        elif t == "transcript.partial":
            self._grok(m, base)
        elif t in ("session.finished", "transcript.done"):
            self.done.set()
        elif t in ("error", "auth_error", "quota_exceeded", "unaccepted_terms", "resource_exhausted", "transcriber_error",
                   "input_error", "invalid_request", "session_time_limit_exceeded", "rate_limited"):
            err = m.get("error")
            msg = (err.get("message") if isinstance(err, dict) else err) or m.get("message")
            if t in ("auth_error", "quota_exceeded", "unaccepted_terms") or "auth" in str(msg).lower():
                self.stopped = True
                self.on_error(RuntimeError(f"{ENGINES[self.name]['short']} 出错（{t}）：{msg}"))

    def _grok(self, m, base):
        """Grok 的 transcript.partial 有三种：is_final 假是还在变的草稿；is_final 真是这一小段定下了（一句话可能有好几段）；
        speech_final 真是一句说完，text 是整句（前面几段连起来）。逐词时间从会话开头算，词可能是好几个字（「ラーメン」）或标点。"""
        text = (m.get("text") or "").strip()
        words = [w for w in m.get("words") or [] if (w.get("text") or "").strip()]
        if not m.get("is_final"):
            if text:
                a = self._acc_a(base) if self.acc_words or "start" not in m else base + m["start"]
                self.on_partial("".join(self.acc) + text, a)
            return
        if not m.get("speech_final"):
            if text:
                self.acc.append(text)
                self.acc_words += words
                self.on_partial("".join(self.acc), self._acc_a(base))
            return
        # 一句说完：整句的文字在 text 里；逐词时间把前面几段的和这一条的合起来、去掉重复的
        seen, ws_ = set(), []
        for w in self.acc_words + words:
            k = (round(w.get("start", 0), 2), w["text"])
            if k not in seen:
                seen.add(k)
                ws_.append(w)
        ws_.sort(key=lambda w: w.get("start", 0))
        if not text:
            text = "".join(self.acc)
        self.acc, self.acc_words = [], []
        if not text.strip(" 。"):
            return
        if ws_:
            a, b = base + ws_[0]["start"], base + ws_[-1]["end"]
        else:
            a = base + m.get("start", 0)
            b = a + m.get("duration", 0)
        cs = [{"text": w["text"], "t0": round((base + w["start"]) * 100), "t1": round((base + w["end"]) * 100)} for w in ws_]
        self.last_b = b
        self.on_final(text, a, b, cs)

    def _acc_a(self, base):
        return base + self.acc_words[0]["start"] if self.acc_words else self.last_b

    # ---------- 结束 ----------
    def finish(self, timeout=FINISH_WAIT):
        """不再推新录音，把排着的推完，等最后一句回来。"""
        self.ending = True
        self.q.put(None)
        self.done.wait(timeout)
        self.close()

    def close(self):
        self.stopped = True
        if self.conn:
            self.conn.close()

    def seconds(self):
        return self.sent / RATE
