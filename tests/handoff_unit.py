"""命令行的 Agent 校对交接（core/handoff.py、pipeline._Handoff）和显卡锁的单元测试。不需要模型和网络。"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from core import deepseek, handoff, pipeline, store  # noqa: E402

jid, d = store.new_job_dir()
store.save_job({"id": jid, "name": "测试.wav", "source": "", "created": 1, "segments": []})


class Owner:
    job = {"id": jid}

    def _wait_agent(self, step, prompt):
        raise AssertionError("命令行不应该等粘贴")


def segs(n):
    return [{"id": i, "lang": "zh", "qwen": f"第{i}句话。", "text": f"第{i}句话。", "a": i * 2.0, "b": i * 2.0 + 1.5,
             "speaker": ""} for i in range(1, n + 1)]


cfg = {"glossary": ""}
S = segs(7)

# ---------- 大纲：第一次登记材料、任务停下 ----------
chat = pipeline._Handoff(Owner(), "outline", batch=3)
try:
    deepseek.outline(cfg, chat, S, "测试")
    raise AssertionError("应该停下等 Agent")
except pipeline.AwaitingAgent:
    pass
assert isinstance(pipeline.AwaitingAgent(), pipeline.Cancelled)  # 大纲、校对里 except Cancelled: raise 照样往外抛
todo = handoff.pending(d)
assert len(todo) == 1 and todo[0]["step"] == "outline"
m = handoff.material(todo[0], 1, 1)
assert "只回复一个 JSON 对象" in m["prompt"] and m["input"]["title"] == "测试"
# 格式不对：不收，告诉原因
why, k = handoff.submit(d, None, '{"items": []}')
assert why and "outline" in why and k == todo[0]["key"]
why, _ = handoff.submit(d, None, "不是 JSON")
assert "JSON" in why
# 带说明文字和代码块的回复也认
why, k = handoff.submit(d, None, '好的：\n```json\n{"outline": "两个人聊天", "terms": ["北京"]}\n```')
assert why is None
assert handoff.pending(d) == []
assert handoff.submit(d, None, '{"outline": ""}')[0].startswith("这个任务现在没有")
# 接着跑：同样的材料直接用存好的回复
handoff.clear(d)
outline, terms = deepseek.outline(cfg, pipeline._Handoff(Owner(), "outline"), S, "测试")
assert outline == "两个人聊天" and terms == ["北京"]

# ---------- 校对：按批登记，按句子编号排好 ----------
chat = pipeline._Handoff(Owner(), "proof", batch=3)
try:
    deepseek.proofread(cfg, chat, S, outline, "测试")
    raise AssertionError("应该停下等 Agent")
except pipeline.AwaitingAgent:
    pass
todo = handoff.pending(d)
assert len(todo) >= 2, len(todo)
assert [b["ids"][0] for b in todo] == sorted(b["ids"][0] for b in todo)  # 「下一批」总是最靠前的
first, second = todo[0], todo[1]
own = [r["id"] for r in first["input"]["segments"]]
other = [r["id"] for r in second["input"]["segments"]]
# 第一批：一条正常修改，一条编号不在这批（结构错误，接着跑时要求只重写这一条）
reply1 = {"items": [{"ids": [own[0]], "text": f"第{own[0]}句改了。", "reason": "测试"},
                    {"ids": [other[0]], "text": "越界", "reason": "测试"}]}
why, k = handoff.submit(d, first["key"], json.dumps(reply1, ensure_ascii=False))
assert why is None and k == first["key"]
notes = handoff.preview(first, reply1)
assert len(notes) == 1 and notes[0]["ids"] == [other[0]] and "不全在本批" in notes[0]["error"]
assert handoff.submit(d, first["key"], "{}")[0] == "这一批已经交过了"
for b in handoff.pending(d):
    assert handoff.submit(d, b["key"], '{"items": []}')[0] is None
assert handoff.pending(d) == []

# 接着跑：第一批有一条要重写，登记成新的一批（带上一轮的回复和要改的地方）
handoff.clear(d)
try:
    deepseek.proofread(cfg, pipeline._Handoff(Owner(), "proof", batch=3), S, outline, "测试")
    raise AssertionError("应该停下等重写的那一条")
except pipeline.AwaitingAgent:
    pass
todo = handoff.pending(d)
assert len(todo) == 1 and todo[0]["retry"], todo
m = handoff.material(todo[0])
assert m["retry"] and "无法套用" in m["prompt"] and "你上一次的回复" in m["prompt"]
assert handoff.submit(d, None, '{"items": []}')[0] is None
handoff.clear(d)
items, dropped = deepseek.proofread(cfg, pipeline._Handoff(Owner(), "proof", batch=3), S, outline, "测试")
assert [it["ids"] for it in items] == [[own[0]]] and dropped == 0, (items, dropped)

# 桌面端接着跑同一个任务时（_Agent），命令行交过的回复直接用，不等粘贴
got = pipeline._Agent(Owner(), "outline").ask(deepseek.OUTLINE_SYSTEM, {"title": "测试", "glossary": [],
                                                                       "transcript": [deepseek._outline_row(s) for s in S]})
assert got[0]["outline"] == "两个人聊天"

# 全文一次（batch 0）：只有一批
d2 = store.JOBS / store.new_job_dir()[0]
Owner.job = {"id": d2.name}
try:
    deepseek.proofread(cfg, pipeline._Handoff(Owner(), "proof", batch=0), S, outline, "测试")
except pipeline.AwaitingAgent:
    pass
assert len(handoff.pending(d2)) == 1

# ---------- 显卡锁 ----------
lock = store.GPU
assert lock.acquire("测试") and lock.acquire("测试")  # 同一个进程可以重复拿
assert lock.other() is None  # 本进程拿着不算别人
probe = ("import os,sys;sys.path.insert(0,sys.argv[1]);from core import store;"
         "print(store.GPU.acquire('x'), store.GPU.other())")
env = dict(os.environ, PYTHONIOENCODING="utf-8")
r = subprocess.run([sys.executable, "-c", probe, str(ROOT)], capture_output=True, text=True, env=env, encoding="utf-8")
assert r.stdout.split()[:2] == ["False", "测试"], r.stdout + r.stderr  # 另一个进程拿不到，看得到是谁拿着
lock.release()
lock.release()
r = subprocess.run([sys.executable, "-c", probe, str(ROOT)], capture_output=True, text=True, env=env, encoding="utf-8")
assert r.stdout.split()[0] == "True", r.stdout + r.stderr  # 放开以后别的进程能拿
print("handoff_unit: 全部通过")
