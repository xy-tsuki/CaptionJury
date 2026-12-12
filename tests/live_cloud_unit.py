"""实时转写的云端识别：WebSocket 帧、两家服务端消息的解析、定稿拆条和挂进会话。不联网、不要密钥。"""
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import live, live_cloud, ws  # noqa: E402
from core.live_audio import RATE  # noqa: E402

live.PACK_CHARS = 0  # 拆句和逐字时间的用例不装回一条（装回一条在 live_unit 里测）

# ---------- WebSocket 帧：客户端发的带掩码，收的时候能拆分片、自动回 pong ----------
assert ws._mask(ws._mask(b"hello world" * 50, b"abcd"), b"abcd") == b"hello world" * 50


def server_frame(op, data, fin=True):
    head = bytes([(0x80 if fin else 0) | op])
    n = len(data)
    head += bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big") if n < 65536 else bytes([127]) + n.to_bytes(8, "big")
    return head + data


def read_client_frame(sock):
    b1, b2 = sock.recv(1)[0], sock.recv(1)[0]
    n = b2 & 0x7F
    if n == 126:
        n = int.from_bytes(sock.recv(2), "big")
    elif n == 127:
        n = int.from_bytes(sock.recv(8), "big")
    mask = sock.recv(4)
    data = b""
    while len(data) < n:
        data += sock.recv(n - len(data))
    return b1 & 0x0F, ws._mask(data, mask)


a, b = socket.socketpair()
c = ws.Conn(a)
big = "长" * 70000  # 超过 65535 字节，走 8 字节长度
# 在后台线程里发：Mac 上 socketpair 的缓冲区只有几 KB，同一线程先发完再读会卡死
sender = threading.Thread(target=c.send, args=(big,))
sender.start()
op, data = read_client_frame(b)
sender.join()
assert op == 1 and data.decode() == big
# 服务端：ping、分成两片的文本、关闭
b.sendall(server_frame(0x9, b"hi") + server_frame(0x1, "分".encode(), fin=False) + server_frame(0x0, "片".encode())
          + server_frame(0x8, (1000).to_bytes(2, "big") + b"bye"))
assert c.recv() == "分片"
assert read_client_frame(b) == (0xA, b"hi")  # 自动回了 pong
try:
    c.recv()
    raise AssertionError("应该抛 Closed")
except ws.Closed as e:
    assert e.code == 1000 and e.reason == "bye"
b.close()

# 握手：非 101 时带上状态码
srv = socket.socket()
srv.bind(("127.0.0.1", 0))
srv.listen(1)


def answer():
    s, _ = srv.accept()
    s.recv(4096)
    s.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 9\r\n\r\nbad key!!")
    s.close()


threading.Thread(target=answer, daemon=True).start()
try:
    ws.connect(f"ws://127.0.0.1:{srv.getsockname()[1]}/x", {"xi-api-key": "k"})
    raise AssertionError("应该握手失败")
except ws.HandshakeError as e:
    assert e.status == 401, e.status
srv.close()

# ---------- 服务端消息的解析 ----------
got = {"p": [], "f": []}


def stream(name):
    s = live_cloud.Stream.__new__(live_cloud.Stream)
    s.name, s.ending, s.end_sent, s.last_b, s.items, s.sent, s.base, s.stopped = name, False, False, 0.0, {}, 0, 0, False
    s.done, s.created, s.acc, s.acc_words = threading.Event(), threading.Event(), [], []
    s.on_partial = lambda t, a: got["p"].append((t, a))
    s.on_final = lambda t, a, b, w: got["f"].append((t, a, b, w))
    s.on_error = lambda e: got.setdefault("e", []).append(str(e))
    return s


# Scribe：草稿起点用上一句的终点；定稿时间按逐字时间加上这条连接开始时已推的秒数
s = stream("scribe")
s._handle({"message_type": "partial_transcript", "text": "その涙は"}, 100.0)
w = [{"text": "そ", "start": 1.0, "end": 1.1, "type": "word"}, {"text": " ", "start": 1.1, "end": 1.1, "type": "spacing"},
     {"text": "う。", "start": 1.2, "end": 1.5, "type": "word"}]
s._handle({"message_type": "committed_transcript", "text": "そう。"}, 100.0)  # 没时间的那条不处理（避免同一句两次）
s._handle({"message_type": "committed_transcript_with_timestamps", "text": "そう。", "words": w}, 100.0)
s._handle({"message_type": "committed_transcript_with_timestamps", "text": "", "words": None}, 100.0)
assert got["p"] == [("その涙は", 0.0)], got
assert len(got["f"]) == 1 and got["f"][0][:3] == ("そう。", 101.0, 101.5), got["f"]
assert got["f"][0][3] == [{"text": "そ", "t0": 10100, "t1": 10110}, {"text": "う。", "t0": 10120, "t1": 10150}]
assert s.last_b == 101.5 and not s.done.is_set()
s.end_sent = True  # 推了结束块以后回来的定稿算最后一句
s._handle({"message_type": "committed_transcript_with_timestamps", "text": "", "words": None}, 100.0)
assert s.done.is_set()
s._handle({"message_type": "auth_error", "error": "invalid api key"}, 0)
assert got["e"] and s.stopped

# 百炼：起止时间来自服务端断句，草稿是 text + stash
got = {"p": [], "f": []}
s = stream("bailian")
s._handle({"type": "input_audio_buffer.speech_started", "audio_start_ms": 11448, "item_id": "x"}, 10.0)
s._handle({"type": "conversation.item.input_audio_transcription.text", "item_id": "x", "text": "", "stash": "。"}, 10.0)
s._handle({"type": "conversation.item.input_audio_transcription.text", "item_id": "x", "text": "私で", "stash": "隠さ"}, 10.0)
s._handle({"type": "input_audio_buffer.speech_stopped", "audio_end_ms": 13900, "item_id": "x"}, 10.0)
s._handle({"type": "conversation.item.input_audio_transcription.completed", "item_id": "x", "transcript": "私で隠さなきゃ。"}, 10.0)
assert got["p"] == [("私で隠さ", 21.448)], got["p"]  # 只有句号的草稿不显示
assert got["f"] == [("私で隠さなきゃ。", 21.448, 23.9, [])], got["f"]
s._handle({"type": "session.finished"}, 0)
assert s.done.is_set()

# Grok：草稿把已定下的小段接上正在变的那段；一句说完用整句的 text，逐词时间合起来去重
got = {"p": [], "f": []}
s = stream("grok")
s._handle({"type": "transcript.created", "id": "x"}, 0)
assert s.created.is_set()
s._handle({"type": "transcript.partial", "text": "な、その", "words": [], "is_final": False, "speech_final": False, "start": 4.5}, 10.0)
w1 = [{"text": "な、", "start": 4.5, "end": 4.8}, {"text": "その", "start": 4.9, "end": 5.2}]
s._handle({"type": "transcript.partial", "text": "な、その", "words": w1, "is_final": True, "speech_final": False}, 10.0)
s._handle({"type": "transcript.partial", "text": "涙は", "words": [], "is_final": False, "speech_final": False, "start": 5.3}, 10.0)
w2 = [{"text": "涙は", "start": 5.3, "end": 5.8}, {"text": "さ。", "start": 5.9, "end": 6.2}]
s._handle({"type": "transcript.partial", "text": "な、その涙はさ。", "words": w1[1:] + w2, "is_final": True, "speech_final": True,
           "start": 4.5, "duration": 1.7}, 10.0)
assert got["p"] == [("な、その", 14.5), ("な、その", 14.5), ("な、その涙は", 14.5)], got["p"]
t, a, b, cs = got["f"][0]
assert (t, a, b) == ("な、その涙はさ。", 14.5, 16.2) and [c["text"] for c in cs] == ["な、", "その", "涙は", "さ。"], got["f"]
assert s.acc == [] and s.acc_words == []
parts = live.split_timed(t, a, b, cs)  # 多字的词也能对上逐字时间
assert parts[0]["words"] and parts[0]["words"][2] == {"text": "そ", "t0": 1490, "t1": 1520}, parts
s._handle({"type": "transcript.done", "text": ""}, 0)
assert s.done.is_set()

# ---------- 定稿拆条：逐字时间对得上时每条用自己的时间 ----------
text = "もうちょっと落ち着きなって。富樫は頑張ってる。"
words = [{"text": ch, "t0": 1000 + 10 * i, "t1": 1005 + 10 * i} for i, ch in enumerate(text)]
parts = live.split_timed(text, 10.0, 12.3, words)
assert [p["text"] for p in parts] == ["もうちょっと落ち着きなって。", "富樫は頑張ってる。"], parts
assert parts[0]["a"] == 10.0 and parts[1]["a"] == round((1000 + 10 * 14) / 100, 2), parts
assert len(parts[1]["words"]) == len(parts[1]["text"])
# 对不上（比如逐字时间缺了几个字）时退回按字数分
parts = live.split_timed(text, 10.0, 12.3, words[:-3])
assert parts[0]["a"] == 10.0 and parts[-1]["b"] == 12.3 and not parts[0]["words"]

# ---------- 挂进会话：直接定稿、进悬浮窗字幕流（定下来的），草稿清掉；草稿不翻 ----------
sess = live.Session()
sess.k = sess.g = 0
sess.n = 30 * RATE
sess.state.update(items=[], cap=[], draft=None)
sess._on_partial("今日は", 20.0)
assert sess.state["draft"]["text"] == "今日は" and sess.state["draft"]["a"] == 20.0
sess._on_partial("今日はいい天気", None)  # 起点不知道时沿用上一版草稿的
assert sess.state["draft"]["a"] == 20.0 and sess.open_text() == "今日はいい天気"
sess._on_final("今日はいい天気ですね。", 20.0, 22.0, [])
sess._on_final("うん", 22.5, 22.8, [])  # 语气词不要
items = sess.state["items"]
assert len(items) == 1 and items[0]["st"] == "final" and items[0]["k"] == 1 and items[0]["g"] == 1, items
assert items[0]["ov"] and "tr" not in items[0]
assert sess.state["cap"] == items and sess.state["draft"] is None and sess.open_text() == ""
assert sess.state["lag"] == 8.0
# 碎片不单独成句：「だから」先留着（不进悬浮窗、不翻），接到下一句开头；停了 HOLD_MAX 秒没有下一句才单独定下来
sess._on_final("だから", 23.0, 23.5, [])
assert sess.held and not sess.held.get("ov") and len(sess.state["cap"]) == 1 and sess.open_text() == "だから"
sess._on_final("明日は休みにしよう。", 23.6, 25.0, [])
assert sess.held is None and sess.state["items"][-1]["text"] == "だから明日は休みにしよう。" and sess.state["items"][-1]["a"] == 23.0
assert sess.state["cap"][-1] is sess.state["items"][-1] and len(sess.state["items"]) == 2
sess._on_final("そう。じゃあね", 26.0, 27.0, [])  # 最后一截是碎片：前面的定下来，「じゃあね」留着
assert [x["text"] for x in sess.state["items"]] == ["今日はいい天気ですね。", "だから明日は休みにしよう。", "そう。じゃあね"] or sess.held
sess.n = int(40 * RATE)
sess._on_final("ね。", 39.0, 39.3, [])
assert sess.held is not None
sess.n = int(43 * RATE)
sess._on_partial("それでさ", 40.0)  # 停了 3 秒多，但服务端还在回草稿（还在说）：留着的碎片接着等
sess._flush_held()
assert sess.held is not None
sess.state["draft"] = None
sess.n = int(47 * RATE)  # 草稿停了 3 秒多：放出来
sess._flush_held()
assert sess.held is None and all(x.get("ov") for x in sess.state["items"]), sess.state["items"]
sess.state.update(items=[items[0]], cap=[items[0]])
assert not sess.gpu_busy()

# ---------- 本机对照：云端每回一句，按它的起止（前后多留一点）把录音交给本机 Qwen，写法记在 ai.alt 和条目的 ref ----------
class FakeSrv:
    def __init__(self):
        self.got = []

    def transcribe(self, pcm, offset=0.0):
        self.got.append((len(pcm) // 2, offset))
        return "ペアしてきて", []


class FakeAI:
    def __init__(self):
        import threading
        self.alt, self.wakes = {}, {"fix": threading.Event(), "tr": threading.Event()}


sess = live.Session()
sess.k = sess.g = 0
sess.dual, sess.context, sess.stream = True, "", True
sess.ai = FakeAI()
sess.buf, sess.buf0 = bytearray(b"\0\0" * 60 * RATE), 0
sess.state.update(items=[], cap=[], draft=None, warnings=[])
sess.n = 60 * RATE
srv = FakeSrv()
sess.servers = {"qwen": srv}
sess._on_final("で、勝手にめあがピアしてきて。", 20.0, 23.0, [])
assert sess.ref_pending == {1} and sess.refq.qsize() == 1
assert sess.gpu_busy() is False  # 没在运行
sess.refq.put(None)
sess._ref_work()
assert sess.ai.alt == {1: "ペアしてきて"} and sess.state["items"][0]["ref"] == "ペアしてきて" and not sess.ref_pending
n, off = srv.got[0]
assert abs(off - (20.0 - live.REF_PAD[0])) < 0.01 and n == int((23.0 + live.REF_PAD[1]) * RATE) - int((20.0 - live.REF_PAD[0]) * RATE), srv.got
assert sess.ai.wakes["fix"].is_set()
# 录音缓冲只留最近 REF_KEEP 秒
sess.buf, sess.buf0, sess.rec = bytearray(), 0, type("R", (), {"writeframes": lambda self, b: None})()
sess.stream = type("S", (), {"feed": lambda self, b: None})()
sess.peaks, sess.held = [], None
for _ in range(live.REF_KEEP + 5):
    sess._on_pcm(b"\0\0" * RATE)
assert len(sess.buf) // 2 <= (live.REF_KEEP + 1) * RATE and sess.buf0 > 0

print("live_cloud_unit: 全部通过")
