"""历史页改名的单元测试：扩展名沿用、去掉不能用的字符、导出按新名字。不需要模型。"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import store, subtitles  # noqa: E402

src = Path(tempfile.mkdtemp()) / "实时 2026-12-01 124349.wav"
src.write_bytes(b"")
jid, d = store.new_job_dir()
job = {"id": jid, "name": src.name, "source": str(src), "created": 1, "segments": [{"id": 1, "a": 0, "b": 1, "text": "こんにちは"}],
       "exports": {"SRT": str(src.with_suffix(".srt"))}}
store.save_job(job)

assert store.rename_job(jid, '  结城さくな 杂谈:12/01?  ') == "结城さくな 杂谈1201.wav"
j = store.load_job(jid)
assert j["name"] == "结城さくな 杂谈1201.wav" and "exports" not in j  # 导出过的路径清掉，下次按新名字
assert [x["name"] for x in store.list_jobs()] == ["结城さくな 杂谈1201.wav"]
out = subtitles.export(j, ["SRT"], "orig")
assert out == [str(src.with_name("结城さくな 杂谈1201.srt"))], out  # 仍写在源文件旁边
try:
    store.rename_job(jid, ' ?? ')
    raise AssertionError("应该报错")
except ValueError as e:
    assert "不能为空" in str(e)

# 没改过名的任务：导出名和以前一样（视频名.srt）
job2 = dict(job, id=store.new_job_dir()[0], name=src.name)
job2.pop("exports")
assert subtitles.export(job2, ["SRT"], "orig") == [str(src.with_suffix(".srt"))]
# 实时转写的录音：录音文件一起改名，用这份录音的其他任务 source 跟着改
store.REC_DIR.mkdir(parents=True, exist_ok=True)
rec = store.REC_DIR / "实时 2026-12-01 124349.wav"
rec.write_bytes(b"RIFF")
a, _ = store.new_job_dir()
store.save_job({"id": a, "name": rec.name, "source": str(rec), "created": 2, "segments": [], "live": True})
b, _ = store.new_job_dir()
store.save_job({"id": b, "name": rec.name, "source": str(rec), "created": 3, "segments": []})
assert store.rename_job(a, "杂谈回") == "杂谈回.wav"
new = store.REC_DIR / "杂谈回.wav"
assert new.exists() and not rec.exists()
assert store.load_job(a)["source"] == str(new)
assert store.load_job(b)["source"] == str(new) and store.load_job(b)["name"] == "杂谈回.wav"
# 同名录音已存在：报错，什么都不改
(store.REC_DIR / "别的.wav").write_bytes(b"")
try:
    store.rename_job(a, "别的")
    raise AssertionError("应该报错")
except ValueError as e:
    assert "同名" in str(e)
assert store.load_job(a)["name"] == "杂谈回.wav" and new.exists()
print("rename_unit: 全部通过")
