"""校对页手动改断句（core/lines.join / cut）的单元测试，不需要模型和网络。"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import lines, translate  # noqa: E402


def seg(id, text, a, b, **kw):
    s = {"id": id, "text": text, "qwen": text, "a": a, "b": b, "status": "ok", "speaker": "1",
         "ct": [round(a + (b - a) * k / len(text), 3) for k in range(len(text))]}
    s.update(kw)
    return s


# ---- 两句各一条：合并成一句 ----
segs = [seg(1, "今天天气很好。", 0, 2, whisper="今天天气很好", tr="今日はいい天気。", tr_by="ai", tr_st="ok"),
        seg(2, "我们去公园吧。", 2.1, 4, whisper="我们去公园吧", tr="公園に行こう。", tr_by="ai", tr_st="ok", status="ask", why="存疑原因")]
for s in segs:
    s["tr_src"] = translate.fp(s["text"])
before = copy.deepcopy(segs)
at, old, new = lines.join(segs, 0)
assert at == 0 and len(new) == 1 and len(segs) == 1 and old == before
m = segs[0]
assert m["text"] == "今天天气很好。我们去公园吧。" and m["a"] == 0 and m["b"] == 4 and m["id"] == 1
assert m["qwen"] == m["text"] and len(m["ct"]) == len(m["qwen"])
assert m["whisper"] == "今天天气很好我们去公园吧"
assert m["status"] == "ask" and m["why"] == "存疑原因"  # 取最需要注意的状态
assert m["tr"] == "今日はいい天気。公園に行こう。" and m["tr_st"] == "ok"
assert not translate.stale([m]), "两句都没过期，合并后的译文也不算需要重翻"
assert "src" not in m and "full" not in m

# 撤销：换回原来那几条
segs[at:at + len(new)] = old
assert segs == before

# ---- 把一条拆成两句 ----
segs = [seg(1, "今天天气很好。我们去公园吧。", 0, 4, whisper="今天天气很好我们去公园吧",
            tr="今日はいい天気。公園に行こう。", tr_by="ai", tr_st="ok")]
segs[0]["tr_src"] = translate.fp(segs[0]["text"])
at, old, new = lines.cut(segs, 0, 7)
assert len(segs) == 2 and [s["id"] for s in segs] == [1, 2]
a, b = segs
assert a["text"] == "今天天气很好。" and b["text"] == "我们去公园吧。"
assert a["b"] == b["a"] and 0 < a["b"] < 4
assert a["b"] == round(4 * 7 / 14, 3)  # 拆开处用那个字的开始时间
assert a["ct"] + b["ct"] == old[0]["ct"]
assert a["whisper"] == "今天天气很好" and b["whisper"] == "我们去公园吧"
assert a["tr"] == "今日はいい天気。" and b["tr"] == "公園に行こう。"
assert a["tr_st"] == "ask" and "断句" in a["tr_why"]  # 分开的译文要用户看一眼
assert not translate.stale([a]) and not translate.stale([b])
assert "src" not in a and "src" not in b

# 光标在标点前面：标点留在前一条
x = [seg(1, "あ、うん、え、骨折した", 0, 3)]
lines.cut(x, 0, 6)
assert [y["text"] for y in x] == ["あ、うん、え、", "骨折した"], x

# 拆开再合并，文字和时间回到原样
lines.join(segs, 0)
assert segs[0]["text"] == old[0]["text"] and segs[0]["ct"] == old[0]["ct"] and segs[0]["whisper"] == old[0]["whisper"]

# ---- 按每条字数拆过的一句（三条同 src）：中间一条拆开，变成两句 ----
whole = seg(1, "一二三四五，六七八九十，甲乙丙丁戊。", 0, 9, moss="一二三四五六七八九十甲乙丙丁戊")
parts = lines.split(dict(whole), 6)
assert len(parts) == 3, parts
lines.renumber(parts)
segs = parts
at, old, new = lines.cut(segs, 1, 3)  # 「六七八|九十，」
assert len(segs) == 4
g = translate.groups(segs)
assert [len(x) for x in g] == [2, 2], [[s["text"] for s in x] for x in g]
assert translate.full_text(g[0]) == "一二三四五，六七八" and translate.full_text(g[1]) == "九十，甲乙丙丁戊。"
assert g[0][0]["full"]["moss"] and g[1][0]["full"]["moss"]
assert g[0][0]["src"] != g[1][0]["src"]

# 两句之间合并回去：又是同一句
lines.join(segs, 1)
g = translate.groups(segs)
assert len(g) == 1 and translate.full_text(g[0]) == whole["text"]
assert g[0][0]["full"]["moss"] == "一二三四五六七八九十甲乙丙丁戊"

# ---- 边界 ----
for bad in (0, 14, 100):
    try:
        lines.cut([seg(1, "今天天气很好。我们去公园吧。", 0, 4)], 0, bad)
        raise AssertionError(bad)
    except ValueError:
        pass
try:
    lines.join([seg(1, "一", 0, 1)], 0)
    raise AssertionError
except ValueError:
    pass

# 已经是目标语言的句子（keep）：拆开后两边都还是原样保留
segs = [seg(1, "今日はいい天気。公園に行こう。", 0, 4, tr="今日はいい天気。公園に行こう。", tr_by="keep", tr_st="keep")]
segs[0]["tr_src"] = translate.fp(segs[0]["text"])
lines.cut(segs, 0, 8)
assert all(s["tr_st"] == "keep" and s["tr"] == s["text"] for s in segs)

# 原来就需要重翻的：改完还是需要重翻
segs = [seg(1, "今天天气很好。", 0, 2, tr="x", tr_st="ok", tr_src="old"), seg(2, "走吧。", 2, 3, tr="y", tr_st="ok")]
segs[1]["tr_src"] = translate.fp("走吧。")
lines.join(segs, 0)
assert translate.stale(segs)

print("regroup_unit OK")
