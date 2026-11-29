"""实时转写的单元测试：按停顿切段、草稿事件、整理成任务。不需要模型、录音设备和网络。"""
import array
import math
import os
import random
import sys
import tempfile
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import live, live_audio  # noqa: E402
from core.live_audio import RATE, Segmenter  # noqa: E402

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

# 混音用到的 audioop 在 3.11 上可用
assert live_audio.audioop.add(b"\x10\x00", b"\x10\x00", 2) == b"\x20\x00"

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

# app.py 用到的 live 模块接口都得有（曾经漏导入 devices，界面报“读不到录音设备”）
import re  # noqa: E402

app_src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
for name in set(re.findall(r"\blive\.([A-Za-z_]\w*)", app_src)) - {"py"}:
    assert hasattr(live, name), f"core.live 没有 {name}"

print("live_unit: 全部通过")
