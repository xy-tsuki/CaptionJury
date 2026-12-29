"""实时转写的单元测试：按停顿切段、草稿事件、整理成任务。不需要模型、录音设备和网络。"""
import array
import math
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import live, live_audio, pcm16  # noqa: E402
from core.live_audio import RATE, Segmenter  # noqa: E402

PACK = live.PACK_CHARS
live.PACK_CHARS = 0  # 下面的拆句用例先不装回一条；装回一条的规则在文件末尾单独测

rnd = random.Random(1)


def noise(sec, amp=30):
    """环境噪声。"""
    return array.array("h", (rnd.randint(-amp, amp) for _ in range(int(sec * RATE)))).tobytes()


def voice(sec, amp=4000):
    """当成人声的 220 Hz 正弦波，带一点噪声。"""
    n = int(sec * RATE)
    return array.array("h", (int(amp * math.sin(2 * math.pi * 220 * i / RATE)) + rnd.randint(-30, 30) for i in range(n))).tobytes()


def run(pcm, block=0.1, **kw):
    s = Segmenter(**kw)
    step = int(block * RATE) * 2
    ev = []
    for i in range(0, len(pcm), step):
        ev += s.feed(pcm[i:i + step])
    ev += s.flush()
    return s, ev


def segs(ev):
    return [(round(a / RATE, 2), round(b / RATE, 2)) for k, a, b in ev if k == "seg"]


# 一句短话前后都是静音：停顿 0.7 秒后切下来，前后各留 0.2 秒
_, ev = run(noise(1) + voice(1.5) + noise(2))
got = segs(ev)
assert len(got) == 1 and abs(got[0][0] - 0.8) <= 0.03 and abs(got[0][1] - 2.7) <= 0.03, got  # 按 30 毫秒一帧判断

# 只有噪声：不出任何段
_, ev = run(noise(5))
assert ev == []

# 太短的声音（咳嗽、敲桌子）丢掉
_, ev = run(noise(1) + voice(0.15) + noise(2))
assert segs(ev) == [], segs(ev)

# 说满 3 秒以后碰上 0.3 秒的停顿就切，切在停顿中间；不满 3 秒的短停顿不切
pcm = noise(1) + voice(2) + noise(0.4) + voice(2) + noise(0.4) + voice(1) + noise(1.5)
_, ev = run(pcm)
got = segs(ev)
assert len(got) == 2, got
assert 0.75 <= got[0][0] <= 0.85 and 5.4 <= got[0][1] <= 5.6, got  # 第一段跨过了 2 秒处那个短停顿
assert got[1][0] >= got[0][1]  # 前后两段不重叠

# 一直不停顿：最长 8 秒切一刀，切在后半段最安静的地方；段和段首尾相接
pcm = noise(1) + voice(5) + voice(0.06, 300) + voice(10) + noise(1.5)
_, ev = run(pcm)
got = segs(ev)
assert len(got) >= 2, got
assert all(b - a <= 8.01 for a, b in got), got
assert 5.7 <= got[0][1] <= 6.15, got  # 6 秒附近那一小段轻声
assert all(got[i][1] == got[i + 1][0] for i in range(len(got) - 1)), got

# 说了 2 秒还没切下来时出草稿，之后每 1.5 秒一次；草稿都从段的开头算起
_, ev = run(noise(1) + voice(6) + noise(1.5))
drafts = [(round(a / RATE, 2), round(b / RATE, 2)) for k, a, b in ev if k == "draft"]
assert len(drafts) >= 2 and all(a == drafts[0][0] for a, _ in drafts), drafts
assert 2.7 <= drafts[0][1] <= 3.0 and 1.45 <= drafts[1][1] - drafts[0][1] <= 1.55, drafts

# 一次喂多少都一样（录音线程每次给的块大小不固定）
a = run(noise(1) + voice(2) + noise(0.4) + voice(3) + noise(1), block=0.1)[1]
b = run(noise(1) + voice(2) + noise(0.4) + voice(3) + noise(1), block=0.037)[1]
assert a == b

# 环境噪声大时门限跟着升高，噪声本身不算人声
s, ev = run(noise(4, 400) + voice(1.5, 6000) + noise(2, 400))
assert len(segs(ev)) == 1, segs(ev)

# 以下期望值来自 Python 3.11 的标准库。只给回调喂合成样本，不打开录音设备。
def pcm16_bytes(*samples):
    return array.array("h", samples).tobytes()


# 左右声道等权，负数遇到半个采样值向下取整。
cap = live_audio.Capture([0, 1, 2], None)
stereo = cap._callback(0, 2, RATE, 0)
stereo(pcm16_bytes(-32768, 32767, -2, -1, 0, 1, 1, 2, 32767, 32767), 5, None, 0)
assert cap.bufs[0] == pcm16_bytes(-1, -2, 0, 1, 32767)

# 两个音源交替送入不等长的块，升、降采样都要保留各自的插值相位和上一采样值。
down = cap._callback(1, 1, 44100, 0)
up = cap._callback(2, 1, 8000, 0)
down(pcm16_bytes(-32768, -32768, -32768), 3, None, 0)
up(pcm16_bytes(-100), 1, None, 0)
down(pcm16_bytes(32767, 32767, 32767, -33, -33, -33, -33, 20000, 20000, 20000), 10, None, 0)
up(pcm16_bytes(3, -200), 2, None, 0)
assert cap.bufs[1] == pcm16_bytes(-32768, 16792, 15957, -33, 20000)
assert cap.bufs[2] == pcm16_bytes(-100, -49, 3, -99, -200)

# 每叠加一个音源就限幅，不能等最后一次加完才截断。
assert pcm16.mix([pcm16_bytes(16), pcm16_bytes(16)]) == pcm16_bytes(32)
assert pcm16.mix([pcm16_bytes(32766, -32767, -10), pcm16_bytes(20, -20, 30),
                  pcm16_bytes(-10, 10, 40)]) == pcm16_bytes(32757, -32758, 60)

# WAV 打包
w = live.wav_bytes(voice(0.5))
assert w[:4] == b"RIFF" and len(w) == 44 + int(0.5 * RATE) * 2

# 整理成任务：重新断句、按字数估时间、可以直接进校对页
items = [
    {"a": 1.0, "b": 4.0, "text": "大家好，今天我们开会。", "words": []},
    {"a": 4.2, "b": 7.5, "text": "最近的中国の若者って意外とすごいですよね。", "words": []},
    {"a": 8.0, "b": 9.0, "text": "嗯。", "words": []},
]
job = live.to_job(items, "mix", 10.0, Path(tempfile.mkdtemp()) / "实时 测试.wav", ["测试"])
texts = [s["text"] for s in job["segments"]]
assert "".join(texts).startswith("大家好"), texts
assert all(s["text"] != "嗯。" for s in job["segments"])  # 只有语气词的不留
assert job["segments"][0]["a"] >= 1.0 and job["segments"][-1]["b"] <= 9.0
assert {s["lang"] for s in job["segments"]} == {"zh", "ja"}
assert all(s["status"] == "raw" for s in job["segments"])
assert job["live"] and job["state"] == "done" and job["written"] == [] and job["terms"] == ["测试"]
assert job["warnings"] and "按字数" in job["warnings"][0]
assert job["split"] == "wide"  # lines.ensure 已经按每条字数拆好
assert "tr_lang" not in job and not any("tr" in s for s in job["segments"])  # 没开翻译

# 实时译文跟着进任务：字段和校对页的翻译一样，一段跨两句时按标点分开，没按定稿重翻的标存疑
from core import translate  # noqa: E402
items = [
    {"a": 0.0, "b": 3.0, "text": "おはよう。元気？", "words": [], "tr": "早上好。你好吗？", "tr_src": "おはよう。元気？", "tr_lang": "zh", "tr_by": "ai"},
    {"a": 3.5, "b": 6.0, "text": "今日は雨です。", "words": [], "tr": "今天下雨。", "tr_src": "今日は雨でした。", "tr_lang": "zh", "tr_by": "google", "tr_tmp": True},
    {"a": 6.5, "b": 8.0, "text": "好的好的。", "words": [], "tr": "", "tr_src": "好的好的。", "tr_lang": "zh", "tr_by": "ai"},
]
job = live.to_job(items, "mix", 8.0, "x.wav")
gs = translate.groups(job["segments"])
got = [(translate.full_text(g), translate.full_tr(g), g[0]["tr_st"], g[0]["tr_by"]) for g in gs]
assert job["tr_lang"] == "zh", job.get("tr_lang")
assert got == [("おはよう。", "早上好。", "ok", "ai"), ("元気？", "你好吗？", "ok", "ai"),
               ("今日は雨です。", "今天下雨。", "ask", "google"), ("好的好的。", "好的好的。", "keep", "keep")], got
assert "没来得及" in gs[2][0]["tr_why"] and all(not translate.stale(g) for g in gs)
assert live.attach_tr([{"text": "x"}], [{"text": "x", "tr": "y", "tr_lang": "en"}]) is None  # 校对页只做中日互译

# 有逐字时间时用它，不加按字数估算的提醒
items = [{"a": 0.0, "b": 2.0, "text": "你好。", "words": [{"text": "你", "t0": 30, "t1": 50}, {"text": "好", "t0": 60, "t1": 90}]}]
job = live.to_job(items, "zh", 2.0, "x.wav")
assert job["segments"][0]["ct"][:2] == [0.3, 0.6], job["segments"][0]
assert not job["warnings"]

# 连续讲话（字间有弱音、不停顿）：噪声估计不能涨到人声里，整段都要切进去、段间不留空
# （以前噪声每帧涨 2%，几秒后门限高过人声，2–5 秒的话被当成静音丢掉）
talk = b"".join(voice(0.2, rnd.choice([1000, 1500, 2200])) + voice(0.1, 350) for _ in range(100))
s, ev = run(noise(1, 100) + talk + noise(1.5, 100))
got = segs(ev)
assert got and got[0][0] <= 1.0 and got[-1][1] >= 30.9, got
assert all(b == a2 for (_, b), (a2, _) in zip(got, got[1:])), got  # 首尾相接
assert s.threshold() < 1000, s.threshold()

# 两段之间隔得远（超过 gap 秒）时不接着切，长静音不交给模型
got = segs(run(noise(1) + voice(1.5) + noise(5) + voice(1.5) + noise(2))[1])
assert len(got) == 2 and got[1][0] > got[0][1] + 3, got

# ---------- 第二遍识别（定稿） ----------
got = live.revise("今日はいい天気です。散歩に行きましょう！はい", 10.0, 20.0)
assert [x["text"] for x in got] == ["今日はいい天気です。", "散歩に行きましょう！はい"], got  # 碎片并进前一条
got2 = live.revise("今日はいい天気です。散歩に行きましょう！はい", 10.0, 20.0, keep_tail=True)
assert [x["text"] for x in got2] == ["今日はいい天気です。", "散歩に行きましょう！", "はい"], got2  # 留给下一句
assert [x["text"] for x in live.revise("うん。だから、明日は休みにしようと思う。", 0, 5)] == ["うん。だから、明日は休みにしようと思う。"]
assert live.short("だから") and live.short("えっと。") and not live.short("明日は休みにしよう")
assert got[0]["a"] == 10.0 and got[-1]["b"] == 20.0 and all(x["st"] == "final" for x in got)
assert all(a["b"] == b["a"] for a, b in zip(got, got[1:]))  # 按字数分摊，首尾相接

# 只有逗号没有句号的长段（日语常见）也要拆成不超过 LINE_CHARS 字的几条，不然一条几百字
long = "、".join(["今日は本当にありがとうございました"] * 8)
got = live.revise(long, 0.0, 30.0)
assert len(got) > 3 and all(len(x["text"]) <= live.LINE_CHARS for x in got), [x["text"] for x in got]
assert "".join(x["text"] for x in got) == long and got[-1]["b"] == 30.0

assert live.p2_due(26, 0, True)  # 再忙也最晚 P2_MAX 秒做
assert not live.p2_due(13, 0, True)  # 有段在排队：先出第一遍
assert live.p2_due(13, 0, False)
assert not live.p2_due(5, 0.5, False) and live.p2_due(5, 2.0, False)  # 停下来够久才做
assert not live.p2_due(0, 5, False)


class FakeAsr:
    """假的识别服务：短段写「短」，长段（第二遍）写「长」，字数和时长成正比。short_p2 时第二遍只给几个字（模拟整段漏听）。"""

    def __init__(self, short_p2=False):
        self.short_p2, self.calls = short_p2, []

    def transcribe(self, pcm, offset):
        sec = len(pcm) / 2 / RATE
        self.calls.append(round(sec, 1))
        if sec > 9:
            return ("长。" if self.short_p2 else "长" * int(sec * 4) + "。第二句。"), []
        return "短" * int(sec * 4) + "。", []


class Rec:
    def writeframes(self, pcm):
        pass


def live_run(asr, pcm):
    s = live.Session()
    s.lang, s.context, s.q, s.draft_job, s.pending, s.tent, s.last_seg = "ja", "", __import__("queue").Queue(), None, [], None, 0
    s.k = s.g = 0
    s.state.update(items=[], warnings=[], draft=None)
    s.seg, s.buf, s.buf0, s.peaks, s.rec, s.servers = Segmenter(), bytearray(), 0, [], Rec(), {"qwen": asr}
    w = __import__("threading").Thread(target=s._work)
    w.start()
    step = int(0.1 * RATE) * 2
    for i in range(0, len(pcm), step):
        s._on_pcm(pcm[i:i + step])
    for _, a, b in s.seg.flush():
        s.pending.append(a)
        s.q.put((a, b, 0))
    s.q.put("end")
    w.join(10)
    return s


speech = noise(1) + b"".join(voice(2.6) + noise(0.4) for _ in range(12)) + noise(1)  # 约 38 秒，每 3 秒一停
# 假服务按时长分「短」「长」：整句重识别最长 9 秒，才不会被当成第二遍
live.UTT_MAX = 9.0
s = live_run(FakeAsr(), speech)
# 整句重识别：连续说话时新段从句首整段再识别（调用里有 3–8 秒以上、不超过 9 秒的），悬浮窗同一行原地变长、不重叠
calls = s.servers["qwen"].calls
assert any(4.5 < c <= 9.05 for c in calls), calls
cap = s.state["cap"]
assert cap and all(x["b"] <= y["a"] + 0.01 for x, y in zip(cap, cap[1:])), [(x["a"], x["b"]) for x in cap]
assert len({x["k"] for x in cap}) == len(cap)
items = s.state["items"]
assert items and all(x["st"] == "final" for x in items), items
# 中间的段都被第二遍（长段）替换；「短」只能出现在结尾：最后剩下的暂定段不到 9 秒时，假服务第二遍也写「短」
texts = [x["text"] for x in items]
last_long = max(i for i, t in enumerate(texts) if "长" in t)
assert all("短" not in t for t in texts[:last_long]), texts
assert [x["i"] for x in items] == list(range(len(items))) and s.state["rev"] >= 1
assert len({x["k"] for x in items}) == len(items) and all(x["g"] for x in items)  # 定稿编号唯一，AI 按它对回
assert all(a["a"] <= b["a"] for a, b in zip(items, items[1:]))
assert s.tent is None and max(s.servers["qwen"].calls) <= live.P2_MAX + 9, s.servers["qwen"].calls
st = s.status(0, None)
assert st["reset"] and st["total"] == len(items) and not s.status(len(items), st["rev"])["reset"]

# 太长要另起一行时切在停顿最长的切点：上一行退回当时识别到那里的文字（UTT_MAX 此时是 9 秒）
s = live.Session()
R = RATE
s.utt = {"s0": 0, "hist": [{"s1": 3 * R, "text": "一", "words": [], "gap": 0.0},
                           {"s1": 6 * R, "text": "一二。", "words": [], "gap": 0.45},
                           {"s1": 9 * R, "text": "一二。三", "words": [], "gap": 0.0}]}
cut = s._cut_at(9 * R, 14 * R)  # 新段紧接着（停顿 0），到 14 秒：只有 6 秒那个切点合格且停顿更长
assert cut and cut["text"] == "一二。" and cut["s1"] == 6 * R, cut
s.utt["hist"][2]["text"] = "一二。三。"
assert s._cut_at(int(9.5 * R), 14 * R) is None  # 最新的切点也是一句说完、停顿最长：照旧从新段开始
s.utt["hist"][2]["text"] = "一二。三"
assert s._cut_at(int(9.5 * R), 14 * R)["s1"] == 6 * R  # 最新的切点停得久但停在半句：还是切在句末
s.utt["hist"][2]["text"] = "一二。三。"
s.utt["hist"][1]["gap"] = 0.0
assert s._cut_at(9 * R, 14 * R) is None  # 没有比最新切点停得更久的

# 悬浮窗只放定下来的句子：前面某次识别以句号结尾、这次更长的识别开头一样，这半句先定下来
hist = [{"s1": 1, "text": "今日はいい天気。"}, {"s1": 2, "text": "今日はいい天気、散"}, {"s1": 3, "text": "（这次）"}]
assert live.stable_end(hist, "今日はいい天気。散歩しよう") is hist[0]
assert live.after("今日はいい天気。散歩しよう", hist[0]["text"]) == "散歩しよう"
assert live.stable_end(hist, "今日は良い天気。散歩しよう") is None  # 开头变了：还没稳定
assert live.stable_end(hist, "今日はいい天気。") is None  # 后面没有别的字：整句还在说
assert live.stable_end([{"s1": 1, "text": "はい。"}, {"s1": 2, "text": "x"}], "はい。そう") is None  # 太短
s = live_run(FakeAsr(), speech)
assert s.state["cap"] and all(x.get("ov") for x in s.state["cap"]) and s.utt is None and s.open_text() == ""

# 第二遍字数太少（整段漏听）时保留第一遍的文字，只是标成定稿
s = live_run(FakeAsr(short_p2=True), speech)
items = s.state["items"]
assert items and all(x["st"] == "final" for x in items) and all("短" in x["text"] for x in items), items

# ---------- 转写中换音源 ----------
class FakeCap:
    made, bad = [], set()

    def __init__(self, indexes, on_pcm, on_error=None):
        self.indexes, self.closed = list(indexes), False
        FakeCap.made.append(self)

    def start(self):
        if set(self.indexes) & FakeCap.bad:
            raise OSError("设备被占用")

    def close(self):
        self.closed = True


real_cap, live.Capture = live.Capture, FakeCap
try:
    s = live.Session()
    s.state.update(phase="live", items=[], warnings=[])
    s.seg, s.buf, s.buf0, s.peaks, s.rec, s.pending, s.tent, s.q = Segmenter(), bytearray(), 0, [], Rec(), [], None, __import__("queue").Queue()
    s.sources, s.cap = [1], FakeCap([1], None)
    old = s.cap
    s.set_sources([1, 2])
    assert old.closed and s.cap.indexes == [1, 2] and s.sources == [1, 2]
    s.set_sources([1, 2])  # 没变就不重开
    assert len(FakeCap.made) == 2
    try:
        s.set_sources([])
        raise AssertionError("两个音源都去掉应该报错")
    except RuntimeError as e:
        assert "至少" in str(e)
    FakeCap.bad = {3}
    try:
        s.set_sources([3])
        raise AssertionError("打不开的音源应该报错")
    except RuntimeError as e:
        assert "换回" in str(e)
    assert s.cap.indexes == [1, 2] and s.sources == [1, 2] and not s.cap.closed  # 换回原来的
    s.state["phase"] = "saving"
    try:
        s.set_sources([1])
        raise AssertionError("不在转写时不能换")
    except RuntimeError:
        pass
finally:
    live.Capture = real_cap

# app.py 用到的 live 模块接口都得有（曾经漏导入 devices，界面报“读不到录音设备”）
import ast  # noqa: E402

# 按语法树找 live.xxx 的属性访问，注释和字符串里提到的（比如设置项 live.overlay）不算
tree = ast.parse((Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8"))
used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "live"}
assert {"Session", "devices", "style"} <= used, used
for name in used:
    assert hasattr(live, name), f"core.live 没有 {name}"

# 相邻的短句装回一条（不超过 PACK_CHARS 字），太长的照样拆开
live.PACK_CHARS = PACK
got = [x["text"] for x in live.revise("ゆっくりで大丈夫ですよ。数量限定じゃないんでね。ぜひ皆様買っていただけたらいいなと思っております。", 0, 9)]
assert got == ["ゆっくりで大丈夫ですよ。数量限定じゃないんでね。", "ぜひ皆様買っていただけたらいいなと思っております。"], got
got = [x["text"] for x in live.revise("おしゃべりしたり。ウミングはね。あのでもウミングと。", 0, 5)]
assert got == ["おしゃべりしたり。ウミングはね。あのでもウミングと。"], got
got = [x["text"] for x in live.revise("今日はいい天気です。散歩に行きましょう！はい", 0, 5, keep_tail=True)]
assert got == ["今日はいい天気です。散歩に行きましょう！", "はい"], got  # 留给下一句的碎片不装进来

# 已经点了结束、正在存时关窗口：stop(wait=True) 要等收尾线程存完（Codex 审查 P1）
s = live.Session()
done = []
s.state["phase"] = "saving"
s.finisher = threading.Thread(target=lambda: (time.sleep(0.3), done.append(1), s.state.update(phase="done")), daemon=True)
s.finisher.start()
s.stop(save=True, wait=True)
assert done == [1]

print("live_unit: 全部通过")
