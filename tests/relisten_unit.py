"""局部重听（core/relisten.py）的单元测试：定范围、按时间剪掉前后文、候选分到各条、采用只改选中范围。不需要模型。"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import relisten, translate  # noqa: E402


def seg(i, a, b, text, **kw):
    return {"id": i, "a": a, "b": b, "text": text, "qwen": text, "lang": "ja", "status": "ok", "speaker": "", **kw}


def job():
    return {"id": "0" * 12, "name": "x.wav", "duration": 30.0, "segments": [
        seg(1, 0.0, 2.0, "おはよう。", status="keep"),
        seg(2, 2.0, 4.0, "今日は"),
        seg(3, 4.0, 6.0, "いい天気ですね。"),
        seg(4, 10.0, 12.0, "そうですね。", status="keep"),
    ]}


# ---------- 定范围 ----------
j = job()
assert relisten.plan(j, ids=[3, 2]) == {"a": 2.0, "b": 6.0, "ids": [2, 3]}
for bad in ([2, 4], [9]):
    try:
        relisten.plan(j, ids=bad)
        raise AssertionError(bad)
    except ValueError:
        pass
# 按时间：和范围重叠超过自己一半的才算选中，邻句只碰到一点不算
assert relisten.plan(j, t0=2.5, t1=6.5)["ids"] == [2, 3]
assert relisten.plan(j, t0=3.5, t1=6.5)["ids"] == [3]
assert relisten.plan(j, t0=6.5, t1=9.5)["ids"] == []  # 主模型漏掉的一段：没有字幕
try:
    relisten.plan(j, t0=1, t1=1.1)
    raise AssertionError("太短")
except ValueError:
    pass
try:
    relisten.plan(dict(j, duration=900), t0=0, t1=500)
    raise AssertionError("太长")
except ValueError:
    pass

# ---------- 按时间剪掉前后多听的部分 ----------
words = [{"text": "前の", "t0": 100, "t1": 190}, {"text": "今日は", "t0": 200, "t1": 290},
         {"text": "晴れ", "t0": 300, "t1": 390}, {"text": "後ろ", "t0": 610, "t1": 690}]
text, ct = relisten.trim("前の、今日は晴れ。後ろ", words, 2.0, 6.0)
assert text == "今日は晴れ。", text  # 标点跟着前一个字；范围外的「前の、」「後ろ」剪掉
assert len(ct) == len(text) and ct[0] == 2.0 and ct[-1] is None

# ---------- 候选文字按原稿的分界分到各条 ----------
assert relisten.split_like(["今日は", "いい天気ですね。"], "今日は、とてもいい天気ですね。") == ["今日は、", "とてもいい天気ですね。"]
assert relisten.split_like(["我们去", "北京吧"], "我们去北京吧") == ["我们去", "北京吧"]
assert relisten.split_like(["a"], "xyz") == ["xyz"]
parts = relisten.split_like(["いうのがあるわけです。", "何いらっしゃいますか。", "そうです。", "はい。"], "ありがとうございます他にいらっしゃいますか?はい")
assert "".join(parts) == "ありがとうございます他にいらっしゃいますか?はい"
assert not any(p and p[0] in relisten.BREAKS for p in parts), parts  # 段首不留标点

# ---------- 采用：没有逐字时间，按原稿分界分 ----------
j = job()
j["segments"][2].update(tr="好天气啊。", tr_st="ok", tr_by="ai", tr_src=translate.fp("いい天気ですね。"))
c = relisten.add(j, relisten.plan(j, ids=[2, 3]), "whisper", {"text": "今日は、とてもいい天気ですね。", "ct": [], "pad": 0, "lang": "ja"})
assert c["orig"] == "今日はいい天気ですね。" and c["state"] == "new" and j["relisten"] == [c]
before = [dict(s) for s in j["segments"]]
undo = relisten.apply(j, c["id"])
S = j["segments"]
assert [s["text"] for s in S] == ["おはよう。", "今日は、", "とてもいい天気ですね。", "そうですね。"]
assert [(s["a"], s["b"]) for s in S] == [(s["a"], s["b"]) for s in before]  # 出入点不动
assert S[0] == before[0] and S[3] == before[3]  # 选中范围外的（已确认的邻句）一点不改
assert S[1]["status"] == S[2]["status"] == "keep" and "Whisper" in S[1]["why"]
assert c["state"] == "applied"
translate.annotate(S)
assert S[2].get("tr_stale")  # 原文改了：译文照常标成需要重翻
assert undo["index"] == 1 and undo["count"] == 2 and [s["text"] for s in undo["old"]] == ["今日は", "いい天気ですね。"]
assert undo["ids"] == [1, 2, 3, 4]
# 撤销（校对页用 replace_segments 换回去）
S[undo["index"]:undo["index"] + undo["count"]] = undo["old"]
assert [s["text"] for s in S] == [s["text"] for s in before]

# ---------- 采用：有逐字时间，按时间分；离所有字幕都远的字插成新的一条 ----------
j = job()
text = "今日は晴れ。それで。"
ct = [2.1, 2.3, 2.5, 4.2, 4.5, None, 7.5, 7.6, 7.7, None]
c = relisten.add(j, relisten.plan(j, t0=2.0, t1=9.0), "qwen", {"text": text, "ct": ct, "pad": 1.0, "lang": "ja"})
assert c["ids"] == [2, 3]
relisten.apply(j, c["id"])
S = j["segments"]
assert [s["text"] for s in S] == ["おはよう。", "今日は", "晴れ。", "それで。", "そうですね。"], [s["text"] for s in S]
new = S[3]
assert new["qwen"] == "" and new["status"] == "keep" and new["relisten"] == c["id"]
assert 6.0 <= new["a"] < new["b"] <= 9.0 and new["b"] <= S[4]["a"]  # 夹在前后两条之间，不碰后面的
assert [s["id"] for s in S] == [1, 2, 3, 4, 5]  # 重新编号

# ---------- 采用：这段原来没有字幕 ----------
j = job()
c = relisten.add(j, relisten.plan(j, t0=6.5, t1=9.5), "scribe", {"text": "えっと、それで", "ct": [], "pad": 0, "lang": "ja"})
undo = relisten.apply(j, c["id"])
S = j["segments"]
assert [s["text"] for s in S] == ["おはよう。", "今日は", "いい天気ですね。", "えっと、それで", "そうですね。"]
assert (S[3]["a"], S[3]["b"]) == (6.5, 9.5) and undo["old"] == [] and undo["count"] == 1
# 没听到文字的不能采用
c = relisten.add(j, {"a": 0.0, "b": 2.0, "ids": [1]}, "qwen", {"text": "", "ct": []})
try:
    relisten.apply(j, c["id"])
    raise AssertionError("空的不能采用")
except ValueError:
    pass

# ---------- 保留原稿、删除、给界面看的 ----------
relisten.discard(j, c["id"])
assert relisten.find(j, c["id"])["state"] == "kept"
v = relisten.view(j, relisten.find(j, c["id"]))
assert v["now"] == "おはよう。" and v["now_ids"] == [1] and "ct" not in v
relisten.remove(j, c["id"])
try:
    relisten.find(j, c["id"])
    raise AssertionError("删掉了")
except ValueError:
    pass

# 没装的模型：直接报错，不碰任务
try:
    relisten.Runner().run({"aligner_model": ""}, job(), "nope", 0, 1)
    raise AssertionError("没有这个模型")
except ValueError:
    pass
print("relisten_unit: 全部通过")
