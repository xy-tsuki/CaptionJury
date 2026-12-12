"""命令行（cli.py）的单元测试：JSON 输出和退出码、读字幕、导出、取消、状态判断、Agent 交接、重听候选。
不需要模型：任务是手写的，不真的转写。"""
import io
import json
import os
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

import cli  # noqa: E402
from core import handoff, relisten, store  # noqa: E402


def run(*args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main([str(a) for a in args])
    return code, json.loads(buf.getvalue())


tmp = Path(tempfile.mkdtemp())
src = tmp / "访谈.mp4"
src.write_bytes(b"")


def make(state="done", **kw):
    jid, _ = store.new_job_dir()
    job = {"id": jid, "name": src.name, "source": str(src), "created": 1, "state": state, "lang": "mix", "duration": 20,
           "line_max": "full", "warnings": ["测试警告"], "speakers": {"1": "主持人"}, "cli": True,
           "params": {"lang": "mix", "opt": False, "formats": ["SRT"], "diarize": False, "compare": False, "terms": [],
                      "rest": [], "light": False, "opts": {"cli": True}},
           "segments": [
               {"id": 1, "a": 0.0, "b": 2.0, "text": "大家好。", "qwen": "大家好。", "whisper": "大家好", "lang": "zh", "status": "ok", "speaker": "1"},
               {"id": 2, "a": 2.0, "b": 4.5, "text": "今天聊聊京都。", "qwen": "今天聊聊经度。", "mimo": "今天聊聊京都。",
                "lang": "zh", "status": "ask", "why": "几份写法不同", "speaker": "1"},
               {"id": 3, "a": 5.0, "b": 7.0, "text": "よろしくお願いします。", "qwen": "よろしくお願いします。", "lang": "ja", "status": "fix", "speaker": ""},
           ], **kw}
    if state == "done":
        job["written"] = []
    store.save_job(job)
    return jid


# ---------- 出错时：ok false、退出码 1 ----------
code, r = run("status", "nothere")
assert code == cli.EXIT["error"] and r["ok"] is False and "找不到任务" in r["error"]
code, r = run("submit", tmp / "没有.mp4")
assert code == 1 and "找不到文件" in r["error"]
code, r = run("submit", src, "--formats", "SRT,DOC")
assert code == 1 and "DOC" in r["error"]
code, r = run("submit", src)  # 临时数据目录里没有模型
assert code == 1 and "模型" in r["error"]

# ---------- 读字幕：状态、时间、存疑原因、各模型的写法 ----------
jid = make()
code, r = run("segments", jid, "--status", "ask")
assert code == 0 and r["count"] == 1 and r["status_counts"] == {"ok": 1, "ask": 1, "fix": 1}
s = r["segments"][0]
assert s["id"] == 2 and s["why"] == "几份写法不同" and s["candidates"] == {"qwen": "今天聊聊经度。", "mimo": "今天聊聊京都。"}
assert s["speaker_name"] == "主持人"
code, r = run("segments", jid, "--from", 4.8, "--brief")
assert [x["id"] for x in r["segments"]] == [3] and "candidates" not in r["segments"][0]
code, r = run("segments", jid, "--ids", "1-2")
assert [x["id"] for x in r["segments"]] == [1, 2]
code, r = run("status", jid)
assert code == 0 and r["jobs"][0]["state"] == "done" and r["jobs"][0]["warnings"] == ["测试警告"]
code, r = run("list")
assert code == 0 and any(x["id"] == jid and x["cli"] for x in r["jobs"])

# ---------- 导出：指定文件夹、布局；没有译文时不能导出双语 ----------
out = tmp / "字幕"
code, r = run("export", jid, "--formats", "srt,txt", "--out", out, "--layout", "tall")
assert code == 0 and sorted(Path(p).name for p in r["written"]) == ["访谈.srt", "访谈.txt"]
assert all(Path(p).parent == out for p in r["written"])
assert store.load_job(jid)["line_max"] == "tall"
code, r2 = run("export", jid, "--formats", "SRT", "--out", out)
assert r2["written"] == [p for p in r["written"] if p.endswith(".srt")]  # 同一个文件夹再导出：覆盖自己上次写的
code, r = run("export", jid, "--content", "both")
assert code == 1 and "译文" in r["error"]

# ---------- 状态：后台进程不在了的算 stopped；取消 ----------
dead = make("running")
(store.JOBS / dead / cli.PROGRESS).write_text(json.dumps({"pid": 999999}), encoding="utf-8")
code, r = run("status", dead)
assert r["jobs"][0]["state"] == "stopped" and code == cli.EXIT["stopped"]
alive = make("running")
(store.JOBS / alive / cli.PROGRESS).write_text(json.dumps({"pid": os.getpid(), "pct": 42.0, "updated": time.time()}), encoding="utf-8")
code, r = run("wait", alive, "--timeout", 0.1)
assert code == cli.EXIT["running"] and r["jobs"][0]["progress"]["pct"] == 42.0
code, r = run("cancel", alive)
assert (store.JOBS / alive / cli.CANCEL).exists()  # 正在跑的：留个记号，后台进程看到就停
q = make("queued")
code, r = run("cancel", q)
assert store.load_job(q)["state"] == "stopped"
code, r = run("resume", jid)
assert code == 1 and "做完" in r["error"]
code, r = run("cancel", jid)  # 做完的不算取消
assert code == 0 and r["cancelled"] == [] and r["skipped"][0]["state"] == "done"

# 进程号还在、但很久没写进度（进程号被别的程序重新用了）：算中断
stale = make("running")
(store.JOBS / stale / cli.PROGRESS).write_text(json.dumps({"pid": os.getpid(), "updated": time.time() - store.CLI_STALE - 5}),
                                               encoding="utf-8")
assert store.job_state(store.load_job(stale)) == "stopped"
# 排队很久、后台进程一次进度都没写（没起来）：算中断；刚排上的不算
never = make("queued", queued_at=time.time() - store.CLI_STALE - 5)
assert store.job_state(store.load_job(never)) == "stopped"
fresh = make("queued", queued_at=time.time())
assert store.job_state(store.load_job(fresh)) == "queued"
# running 又没有进度文件：桌面端「继续转写」在跑，照记的算
desk = make("running")
assert store.job_state(store.load_job(desk)) == "running"

# 编号写错：照样是 JSON，不抛 Python 报错
code, r = run("segments", jid, "--ids", "abc")
assert code == 1 and "编号写法不对" in r["error"]
code, r = run("segments", jid, "--ids", "3-1")
assert code == 1 and "写反" in r["error"]
code, r = run("proof-submit", jid, "--file", tmp / "没有.json")
assert code == 1 and r["ok"] is False

# ---------- Agent 交接：取材料、交回 ----------
w = make("waiting")
d = store.JOBS / w
handoff.add(d, "proof", "系统提示", {"segments": [{"id": 1, "lang": "zh", "primary": "大家好。"}]})
handoff.add(d, "proof", "系统提示", {"segments": [{"id": 2, "lang": "zh", "primary": "今天聊聊经度。"}]})
code, r = run("status", w)
assert code == cli.EXIT["waiting"] and r["ok"] and r["jobs"][0]["agent"]["pending"] == 2
code, r = run("proof-next", w)
assert code == 0 and r["pending"] == 2 and len(r["batches"]) == 1 and r["batches"][0]["ids"] == [1, 1]
assert "只回复一个 JSON 对象" in r["batches"][0]["prompt"]
code, r = run("proof-next", w, "--all", "--prompt-only")
assert len(r["batches"]) == 2 and "input" not in r["batches"][0]
second = r["batches"][1]["batch"]
bad = tmp / "bad.json"
bad.write_text('{"outline": "x"}', encoding="utf-8")
code, r = run("proof-submit", w, "--file", bad)
assert code == 1 and "items" in r["error"]
good = tmp / "good.json"
good.write_text('{"items": [{"ids": [2], "text": "今天聊聊京都。", "reason": "MiMo"}, {"ids": [5], "text": "x"}]}', encoding="utf-8")
code, r = run("proof-submit", w, "--batch", second, "--file", good)
assert code == cli.EXIT["waiting"] and r["pending"] == 1 and r["will_retry"][0]["ids"] == [5]
good.write_text('{"items": []}', encoding="utf-8")
code, r = run("proof-submit", w, "--file", good, "--no-resume")
assert code == cli.EXIT["waiting"] and r["pending"] == 0 and "resume" in r["next"]
assert store.load_job(w)["state"] == "waiting"  # --no-resume：交齐了也不接着跑
code, r = run("proof-submit", jid, "--file", good)
assert code == 1 and "不等" in r["error"]

# ---------- 重听候选：列出、采用、保留原稿 ----------
j = store.load_job(jid)
c = relisten.add(j, relisten.plan(j, ids=[2]), "whisper", {"text": "今天聊聊京都吧。", "ct": [], "pad": 0, "lang": "zh"})
store.save_job(j)
code, r = run("candidates", jid)
assert code == 0 and r["candidates"][0]["id"] == c["id"] and r["candidates"][0]["now"] == "今天聊聊京都。"
code, r = run("apply", jid, c["id"])
assert code == 0 and r["segments"][0]["text"] == "今天聊聊京都吧。" and r["candidate"]["state"] == "applied"
code, r = run("discard", jid, c["id"])
assert code == 0 and store.load_job(jid)["relisten"][0]["state"] == "kept"
code, r = run("discard", jid, c["id"], "--delete")
assert store.load_job(jid)["relisten"] == []
code, r = run("apply", jid, "nope")
assert code == 1
code, r = run("relisten", jid, "--ids", "1,3")
assert code == 1 and "相邻" in r["error"]
code, r = run("relisten", jid, "--ids", "1", "--model", "nope")
assert code == 1 and "没有" in r["error"]

# 云端和 SenseVoice 重听不拿显卡锁（桌面端在转写时也能用）；本机显卡模型才拿
calls = []
real_acquire, real_run = store.GPU.acquire, relisten.Runner.run
store.GPU.acquire = lambda *a, **k: calls.append("gpu") or False  # 假装显卡被别人占着
relisten.Runner.run = lambda self, cfg, job, name, a, b, pad=1.0: {"text": "大家好呀。", "ct": [], "pad": 0, "lang": "zh"}
try:
    for name in ("grok", "sensevoice"):
        code, r = run("relisten", jid, "--ids", "1", "--model", name)
        assert code == 0 and r["candidate"]["text"] == "大家好呀。", r
    assert calls == []
    code, r = run("relisten", jid, "--ids", "1", "--model", "qwen")
    assert code == 1 and calls == ["gpu"] and "显卡" in r["error"]
finally:
    store.GPU.acquire, relisten.Runner.run = real_acquire, real_run

# ---------- 逐字时间码（WORDS）和 --backups ----------
from core import models, subtitles  # noqa: E402
wj = {"name": "a.mp4", "source": str(src), "duration": 5, "segments": [
    {"id": 1, "a": 1.0, "b": 3.0, "text": "我用GPT写，好吗？", "qwen": "我用GPT写好吗", "ct": [1.0, 1.2, 1.4, 1.5, 1.6, 2.0, None, 2.6]},
    {"id": 2, "a": 3.0, "b": 4.0, "text": "测试", "qwen": "", "ct": []}]}
d = json.loads(subtitles.word_times(wj))
ws = d["segments"][0]["words"]
assert [w["text"] for w in ws] == ["我", "用", "GPT", "写，", "好", "吗？"], ws  # 英文连成一个词，标点跟在前一个字后面
assert ws[2]["start"] == 1.4 and ws[2]["end"] == 2.0 and ws[0]["end"] == 1.2
assert ws[4].get("est") and 2.0 < ws[4]["start"] < 2.6 and ws[-1]["end"] == 3.0  # 对不上的字在前后之间均分
ws = d["segments"][1]["words"]
assert ws[0]["start"] == 3.0 and ws[1]["start"] == 3.5 and all(w["est"] for w in ws)  # 没有时间时按字数铺满整条
out_dir = tmp / "words"
paths = subtitles.export(dict(wj, segments=wj["segments"]), ["SRT", "WORDS"], out_dir=out_dir)
assert [Path(x).name for x in paths] == ["a.srt", "a.words.json"], paths
cfg = store.load_config()
try:
    cli._backups(cfg, "grok,nope")
    raise AssertionError
except cli.Fail as e:
    assert "nope" in str(e)
assert cli._backups(cfg, "") == []
from core import pipeline, progress  # noqa: E402
for k in models.BACKUPS:  # 每个备用模型都要有进度估算的默认值和显示名（漏了 SenseVoice 时任务一开始就 KeyError）
    assert k in progress.STARTUP and k in progress.RATES and k in pipeline.NAMES, k
assert "sensevoice" in models.BACKUPS and "sensevoice" in models.MODELS and models.MODELS["sensevoice"]["role"] == "light"
print("cli_unit: 全部通过")
