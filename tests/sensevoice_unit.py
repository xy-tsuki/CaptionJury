"""无显卡轻量模式（core/sensevoice.py、models.light_model）的单元测试。不需要模型和 sherpa-onnx。"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import models, sensevoice, sentences  # noqa: E402

# 结果换成流水线的格式：去掉事件标记和表情、汉字假名之间的空格，时间从这一块的开头加上去（百分之一秒）
toks = ["<|ja|>", "🎼", "まず", "人の", " ", "努力", "を", "▁OK", "。"]
stamps = [0.0, 0.1, 0.36, 0.6, 0.7, 0.9, 1.2, 1.4, 1.8]
text, words = sensevoice.tidy(toks, stamps, 10.0, 40.0)
assert text == "まず人の努力を OK。", text
assert words[0] == {"text": "まず", "t0": 1036, "t1": 1060}, words[0]
assert words[-1]["t0"] == 1180 and words[-1]["t1"] == 1210  # 最后一个 token 往后 0.3 秒
# 和 CrispASR 的逐词时间一样能对到每个字上
tm = sentences.char_times(text, words)
assert tm[0] == (10.36, 10.48) and all(x for c, x in zip(text, tm) if c != " "), tm

# 轻量模式选哪个模型：用不上显卡时 SenseVoice，有显卡时 Qwen 0.6B；只装了一个就用那个
d = Path(tempfile.mkdtemp())
for f in ("a.onnx", "t.txt", "q.gguf"):
    (d / f).write_bytes(b"x")
both = {"sensevoice_model": str(d / "a.onnx"), "sensevoice_tokens": str(d / "t.txt"), "qwen06_model": str(d / "q.gguf")}
real = sensevoice.available
sensevoice.available = lambda: True
assert models.light_model(both, gpu=False) == "sensevoice"
assert models.light_model(both, gpu=True) == "qwen06"
assert models.light_model(dict(both, qwen06_model=str(d / "no")), gpu=True) == "sensevoice"
assert models.light_model(dict(both, sensevoice_model=str(d / "no")), gpu=False) == "qwen06"
assert models.light_model(dict(both, sensevoice_model=str(d / "no"), qwen06_model=str(d / "no")), gpu=False) is None
sensevoice.available = lambda: False  # 没装 sherpa-onnx：退回 Qwen 0.6B
assert models.light_model(both, gpu=False) == "qwen06"
sensevoice.available = real
# 所有模型的文件路径里不能混进控制字符（写成 "	" 之类会被当成制表符，设置里就下载不了）
for m in models.MODELS.values():
    for f in m.get("files", {}).values():
        assert all(ord(c) >= 32 for c in f["path"]), repr(f["path"])
# 当对照模型时：按语音检测的段识别，再按句组的时间范围分（词的中点落在哪段就归哪段，不重复）
ws = [{"text": "你好", "t0": 100, "t1": 150}, {"text": "世界", "t0": 150, "t1": 210},
      {"text": " hello", "t0": 300, "t1": 340}, {"text": " world", "t0": 340, "t1": 390}]
assert sensevoice.text_between(ws, 1.0, 1.8) == "你好"  # 世界 的中点 1.8 秒：不在 [1.0, 1.8) 里
assert sensevoice.text_between(ws, 1.0, 1.81) == "你好世界"
assert sensevoice.text_between(ws, 1.0, 1.79) == "你好"
assert sensevoice.text_between(ws, 2.5, 5) == "hello world"
assert sensevoice.text_between(ws, 5, 6) == ""
print("sensevoice_unit: 全部通过")
