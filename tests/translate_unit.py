"""翻译和双语字幕：分段、需要重翻、术语保护、免费接口的请求和解析、AI 翻译的校验、导出格式。不用网络和模型。"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
from core import lines, subtitles, translate as T


def seg(i, text, a, b, lang="zh", **kw):
    return dict({"id": i, "a": a, "b": b, "lang": lang, "qwen": text, "text": text, "status": "ok"}, **kw)


# ---------- 分段 ----------
assert T.split_parts("你好。", [3]) == ["你好。"]
p = T.split_parts("今日はいい天気ですね、散歩に行きましょう。", [8, 8])
assert p == ["今日はいい天気ですね、", "散歩に行きましょう。"], p
assert "".join(p) == "今日はいい天気ですね、散歩に行きましょう。"
assert T.split_parts("没有标点的一整句译文分不开", [5, 5]) is None  # 没有标点：分不开
assert T.split_parts("短，" + "很长很长很长很长很长很长很长很长很长很长", [10, 10]) is None  # 标点离比例位置太远
p = T.split_parts("一，二，三，四。", [1, 1, 1, 1])
assert p == ["一，", "二，", "三，", "四。"], p

# place：AI 给的分段条数对就照用，不对就按比例切，切不好整句挂第一条
g = [seg(1, "今日はいい天気ですね", 0, 2, "ja", src="x"), seg(2, "散歩に行きましょう", 2, 4, "ja", src="x")]
T.place(g, "今天天气真好，去散步吧。", ["今天天气真好，", "去散步吧。"])
assert [s["tr"] for s in g] == ["今天天气真好，", "去散步吧。"] and not any(s.get("tr_whole") for s in g)
T.place(g, "今天天气真好，去散步吧。", ["只有一段"])
assert [s["tr"] for s in g] == ["今天天气真好，", "去散步吧。"]
T.place(g, "今天天气真好去散步吧", None)  # 没有标点：硬切成两段，不再整句挂在第一条上
assert T.full_tr(g) == "今天天气真好去散步吧"
assert "".join(s["tr"] for s in g) == "今天天气真好去散步吧" and all(s["tr"] for s in g) and not any(s.get("tr_whole") for s in g)
T.place(g, "好", None)  # 字比段数还少才整句挂第一条
assert [s["tr"] for s in g] == ["好", ""] and all(s["tr_whole"] for s in g)
assert T.force_parts("我用USB连接", [3, 3]) == ["我用", "USB连接"]  # 不切开英文
assert T.force_parts("我是固件开发部的片田。", [11, 4]) == ["我是固件开发部的", "片田。"]  # 优先在虚词后面切
assert all(not p[0] in "，。" for p in T.force_parts("那么呢，用固件工程师这个标题，有两页幻灯片，", [6, 17, 7, 13]))
# 硬切不从常用词中间断开，也不切出一个字的一段
def cuts(parts):  # 各段之间的切点，用“左边最后一个字+右边第一个字”表示
    return {x[-1] + y[0] for x, y in zip(parts, parts[1:])}


assert not cuts(T.force_parts("面试结束后，请继续待在房间里。", [6, 10, 10, 9])) & {"结束", "房间"}
assert "存在" not in cuts(T.force_parts("我们固件开发部的目的或者说存在的意义，", [17, 6, 9]))
assert all(len(p) > 1 for p in T.force_parts("就是最大限度地发挥这个硬盘驱动器的性能，也就是俗称的大脑部分。", [8, 9, 11, 12]))
# fit_parts：AI 的分段改了几个字时按字对回整句；把一段话重复几遍的不要
assert T.fit_parts(["今天天气真好", "去散步吧"], "今天天气真好，去散步吧。") == ["今天天气真好，", "去散步吧。"]
assert T.fit_parts(["我们会根据这个内容问很多问题、", "会问很多问题，", "会问很多问题，"], "我们会根据这个内容问很多问题、会问很多问题，会问很多问题，") is not None  # 拼起来一样就照用，重复交给 bad_translation
assert T.fit_parts(["会问很多问题、", "会问很多问题，", "会问很多问题，"], "我们会根据这个内容问很多问题。") is None
assert T.bad_translation("それに沿っていろいろとね質問させていただきますので", {"text": "我们会根据这个内容问很多问题、会问很多问题，会问很多问题，"}, "zh") == "同一段话重复了好几遍"
assert T.bad_translation("ははは", {"text": "哈哈哈哈哈哈哈哈"}, "zh") is None
# AI 的分段和整句对不上时，整句不再被分段顶掉
got, _ = T.check_items({"items": [{"id": 1, "text": "我们会问很多问题。", "parts": ["我们会问", "很多问题、很多问题"]}]}, {1: 2})
assert got[1]["text"] == "我们会问很多问题。" and got[1]["parts"] is None, got

# ---------- 需要重翻 ----------
g = [seg(1, "今日はいい天気ですね", 0, 2, "ja", src="x"), seg(2, "散歩に行きましょう", 2, 4, "ja", src="x")]
assert not T.stale(g) and not T.has_tr(g)
T.set_result(g, "今天天气真好，去散步吧。", "google")
assert not T.stale(g)
g[0]["text"] = "今日はいい天気ですね。"  # 只改标点：不用重翻
assert not T.stale(g)
g[1]["text"] = "散歩に行こう"
assert T.stale(g)
T.annotate(g)
assert all(s["tr_stale"] for s in g)
T.edit(g, 2, "去散步吧！")  # 用户对着新原文改了译文：不再需要重翻，状态是手动
assert not T.stale(g) and all(s["tr_st"] == "user" for s in g) and g[1]["tr"] == "去散步吧！"
T.annotate(g)
assert not any(s.get("tr_stale") for s in g)
assert T.summary(g) == {"sentences": 1, "done": 1, "stale": 0, "ask": 0}

# 语言：已经是目标语言的句子原样保留
assert T.lang_of([seg(1, "这个好吃", 0, 1, "zh")]) == "zh"
assert T.lang_of([seg(1, "それな", 0, 1, "zh")]) == "ja"  # 有假名就是日语
assert T.default_target({"lang": "zh"}) == "mutual" and T.default_target({"lang": "mix"}) == "mutual"  # 默认中日互译
assert T.default_target({"lang": "zh", "tr_lang": "zh"}) == "zh"

# pick：没翻过的和需要重翻的
segs = [seg(1, "一句。", 0, 1), seg(2, "两句。", 1, 2), seg(3, "三句。", 2, 3)]
T.set_result([segs[1]], "二つ。", "ai")
assert T.pick(segs, "ja") == [0, 2]
segs[1]["text"] = "第二句。"
assert T.pick(segs, "ja") == [0, 1, 2]
assert T.pick(segs, "ja", "stale") == [1]
assert T.pick(segs, "ja", "all") == [0, 1, 2]
assert T.pick(segs, "ja", ids={3}) == [2]

# ---------- 改每条字数：译文跟着拼回、重新分段 ----------
s = seg(1, "今日はいい天気ですね、散歩に行きましょうか、それとも家にいる？", 0, 9, "ja",
        ct=[i * 0.3 for i in range(31)])
s["qwen"] = s["text"]
T.set_result([s], "今天天气真好，去散步吗，还是待在家里？", "ai")
parts = lines.split(dict(s), 12)
assert len(parts) >= 2, parts
assert "".join(x["tr"] for x in parts) == "今天天气真好，去散步吗，还是待在家里？" or parts[0].get("tr_whole"), parts
assert all(x["tr_src"] == s["tr_src"] for x in parts)
back = lines.merge(parts)
assert back["tr"] == "今天天气真好，去散步吗，还是待在家里？" and not back.get("tr_whole"), back
assert not T.stale([back])
again = lines.resplit(parts, 40)
assert len(again) == 1 and again[0]["tr"] == "今天天气真好，去散步吗，还是待在家里？", again
# 原样保留的句子拆开后每条的译文就是原文
k = seg(1, "这句已经是中文了，不用翻译，原样保留就好。", 0, 6, "zh", ct=[i * 0.3 for i in range(21)])
T.keep_original([k])
for x in lines.split(dict(k), 12):
    assert x["tr"] == x["text"] and x["tr_st"] == "keep"

# ---------- 术语保护 ----------
q, used = T.protect("星街すいせい和星街一起玩原神", ["星街すいせい", "星街", "原神", "x"])
assert q == "{0}和{1}一起玩{2}" and used == ["星街すいせい", "星街", "原神"], (q, used)
assert T.restore("{0}と{1}が { 2 }で遊ぶ", used) == ("星街すいせいと星街が原神で遊ぶ", [])
assert T.restore("｛0｝と{1}が遊ぶ", used) == ("星街すいせいと星街が遊ぶ", ["原神"])


class FakeEngine:
    """假的免费接口：记下请求，按词表“翻译”，占位符原样保留。"""
    by, chunk = "google", 12

    def __init__(self, table, merge=False):
        self.table, self.calls, self.merge = table, [], merge

    def lines(self, texts, src, tgt):
        self.calls.append((list(texts), src, tgt))
        out = [self.table.get(t, t) for t in texts]
        if self.merge and len(texts) > 1:  # 模拟接口把两行合成一行
            return ["".join(out)]
        return out


eng = FakeEngine({"{0}今天来了": "{0}が今日来た", "很好吃": "おいしい", "没翻译": "没翻译", "术语丢了{0}": "用語がなくなった"})
got = T.machine(eng, [(0, "原神今天来了", "zh", "ja"), (1, "很好吃", "zh", "ja"), (2, "没翻译", "zh", "ja"),
                      (3, "术语丢了原神", "zh", "ja")], ["原神"])
assert got[0] == ("原神が今日来た", ""), got
assert got[1] == ("おいしい", "")
assert "可能没有翻译" in got[2][1]
assert "术语没保住：原神" in got[3][1]
assert eng.calls[0][1:] == ("zh", "ja")
assert len(eng.calls) >= 2  # 按 chunk 分了批
eng = FakeEngine({"一": "ひとつ", "二": "ふたつ"}, merge=True)
got = T.machine(eng, [(0, "一", "zh", "ja"), (1, "二", "zh", "ja")], [])
assert got == {0: ("ひとつ", ""), 1: ("ふたつ", "")}, got  # 行数对不上时改成一句一句翻

# ---------- 免费接口的请求和解析 ----------
data = [[["今日は", "今天", None, None, 10], ["いい天気\n", "天气好\n", None], ["です", "是", None]], None, "zh-CN"]
assert T.Google.parse(data) == "今日はいい天気\nです"
try:
    T.Google.parse({"x": 1})
    raise AssertionError
except ValueError:
    pass


class FakeResp:
    def __init__(self, data, code=200):
        self.data, self.status_code = data, code

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, data):
        self.data, self.sent = data, []

    def post(self, url, data=None, params=None):
        self.sent.append((url, data, params))
        return FakeResp(self.data)


c = FakeClient([[["你好\n", "こんにちは\n"], ["谢谢", "ありがとう"]]])
assert T.Google(c).lines(["こんにちは", "ありがとう"], "ja", "zh") == ["你好", "谢谢"]
url, data, params = c.sent[0]
assert "translate.googleapis.com" in url and params["sl"] == "ja" and params["tl"] == "zh-CN" and data["q"] == "こんにちは\nありがとう"

b = T.Baidu("2015063000000001", "12345678", FakeClient({}))
body = b.body("apple", "zh", "ja", salt=1435660288)
assert body["sign"] == hashlib.md5(b"2015063000000001apple143566028812345678").hexdigest()
assert body["from"] == "zh" and body["to"] == "jp" and body["salt"] == "1435660288"
assert T.Baidu.parse({"from": "zh", "to": "jp", "trans_result": [{"src": "你好", "dst": "こんにちは"}, {"src": "谢谢", "dst": "ありがとう"}]}) == ["こんにちは", "ありがとう"]
try:
    T.Baidu.parse({"error_code": "54004", "error_msg": "x"})
    raise AssertionError
except ValueError as e:
    assert "额度" in str(e)
try:
    T.Baidu("", "", FakeClient({}))
    raise AssertionError
except ValueError:
    pass
b = T.Baidu("id", "key", FakeClient({"trans_result": [{"src": "a", "dst": "甲"}]}))
b.GAP = 0
assert b.lines(["a"], "ja", "zh") == ["甲"]

# ---------- AI 翻译：校验和整个任务 ----------
got, missing = T.check_items({"items": [
    {"id": 1, "text": "今天天气真好。"},
    {"id": 2, "text": "去散步吧。", "parts": ["去散", "步吧。"]},
    {"id": 3, "text": "错", "parts": ["只有一段"]},
    {"id": 9, "text": "不是本批的"},
    {"id": "x", "text": "坏编号"},
    {"id": 4, "text": ""},
]}, {1: 1, 2: 2, 3: 2, 4: 1, 5: 1})
assert set(got) == {1, 2, 3} and sorted(missing) == [4, 5], (got, missing)
assert got[2]["parts"] == ["去散", "步吧。"] and got[3]["parts"] is None


ZH = {"今日はいい天気": "今天天气好", "散歩に行こう、": "去散步吧，", "公園まで": "到公园", "それな": "就是",
      "散歩に行こう、公園まで": "去散步吧，到公园"}


def zh(text):
    """假译文：译文要像中文，不然会被 bad_translation 当成没翻。"""
    return ZH[text]


# 明显不对的译文（2026-11-29 实测免费小模型遇到的几种）
B = T.bad_translation
assert B("星街さんも一緒に来られたらよかったのに", {"text": "星街さんも一緒に来られたらよかったのに"}, "zh")  # 原样抄回
assert B("みなさんこんばんは、今日は浅草に遊びに来ています。", {"text": "第1段"}, "zh")  # 短得离谱
assert B("我抽到了大吉！", {"text": "大吉を引き当てました！」}, {"}, "ja")  # JSON 残渣
assert B("要是星街也一起来就好了", {"text": "x", "parts": ["['要是星街也一起来就好了呢，'"]}, "ja")
assert B("这个真的好好吃，外皮很软。", {"text": "这个真的好好吃，外皮很软啊。"}, "ja")  # 翻成日语却没有假名
assert not B("大吉！", {"text": "大吉！"}, "ja")  # 太短的本来就可能一样
assert not B("我抽到了大吉！", {"text": "大吉を引いた！"}, "ja")
assert not B("雷門の前、めっちゃ人が多いですね。", {"text": "雷门前，人超多啊。"}, "zh")
assert not B("星街すいせいの配信、見ました？", {"text": "你看了星街すいせい的直播吗？"}, "zh", ["星街すいせい"])  # 词库里的假名名字


class BadChat:
    """第一次把第 2 句原样抄回，第二次改好。"""
    batch, attempts = 40, 2

    def __init__(self):
        self.asked = []

    def ask(self, system, payload, history=()):
        self.asked.append(list(history))
        rows = payload["segments"]
        if not history:
            return {"items": [{"id": rows[0]["id"], "text": "今天天气好"}, {"id": rows[1]["id"], "text": rows[1]["text"]}]}, "raw"
        return {"items": [{"id": rows[1]["id"], "text": "去散步吧，到公园"}]}, "raw"


bc = BadChat()
got = T.ai(bc, {"target": "中文", "rows": [{"id": 1, "text": "今日はいい天気"}, {"id": 2, "text": "散歩に行こう、公園まで"}]})
assert got[2]["text"] == "去散步吧，到公园" and "id 2 和原文一样" in bc.asked[1][0][1]


class BrokenChat:
    """有一批的回复始终解析不了。"""
    batch, attempts = 1, 1

    def ask(self, system, payload, history=()):
        if payload["segments"][0]["id"] == 2:
            raise ValueError("回复里的 JSON 不完整")
        return {"items": [{"id": 1, "text": "今天天气好"}]}, "raw"


got = T.ai(BrokenChat(), {"target": "中文", "rows": [{"id": 1, "text": "今日はいい天気"}, {"id": 2, "text": "公園まで"}]}, batch=1)
assert list(got) == [1]  # 坏的那批算没翻，别的照常
try:
    T.ai(BrokenChat(), {"target": "中文", "rows": [{"id": 2, "text": "公園まで"}]}, batch=1)
    raise AssertionError("全部失败时应该报错")
except ValueError:
    pass


class FlakyChat:
    """多于 2 句的批总是坏掉（像小模型一次翻太多就乱）；拆成几条的句子不给分段，单独要分段时才给。"""
    batch, attempts = 8, 2

    def __init__(self):
        self.calls = []

    def ask(self, system, payload, history=()):
        if system == T.SPLIT_SYSTEM:
            self.calls.append("split")
            return {"items": [{"id": it["id"], "parts": [it["text"][:2], it["text"][2:]]} for it in payload["items"]]}, "raw"
        rows = payload["segments"]
        self.calls.append(len(rows))
        if len(rows) > 2:
            raise ValueError("回复里的 JSON 不完整")
        return {"items": [{"id": r["id"], "text": "译文第%d句话" % r["id"]} for r in rows]}, "raw"


rows = [{"id": i, "text": "原文の%d番目です" % i} for i in range(1, 9)] + [{"id": 9, "text": "前半と後半", "parts": ["前半と", "後半"]}]
fc = FlakyChat()
got = T.ai(fc, {"target": "中文", "rows": rows}, batch=8)
assert sorted(got) == list(range(1, 10))  # 整批坏掉的分小批、一句一句补上
assert got[9]["parts"] == ["译文", "第9句话"] and "split" in fc.calls  # 没给分段的专门要一次

# 沿用缓存时，上次没翻成的句子补上，不重翻已有的
job3 = {"name": "x.mp4", "segments": [seg(1, "今日はいい天気", 0, 2, "ja"), seg(2, "公園まで", 2, 3, "ja")]}
class Box:
    """假的 ai_translate.json：存进去的过一遍 JSON（和真的一样）。"""

    def __init__(self):
        self.data = None
        self.pair = (lambda: json.loads(json.dumps(self.data)) if self.data else None, self.put)

    def put(self, d):
        self.data = json.loads(json.dumps(d, ensure_ascii=False))


saved3 = Box()
cfg3 = {"glossary": "", "proof_mode": "api"}


class HalfChat:
    batch, attempts = 40, 1

    def __init__(self, ids):
        self.ids, self.asked = ids, []

    def ask(self, system, payload, history=()):
        self.asked.append([r["id"] for r in payload["segments"]])
        return {"items": [{"id": r["id"], "text": zh(r["text"])} for r in payload["segments"] if r["id"] in self.ids]}, "raw"


st = T.run(job3, cfg3, "zh", "proof", [0, 1], chat=HalfChat({1}), cache=saved3.pair)
assert st["failed"] == 1
hc = HalfChat({1, 2})
st = T.run(job3, cfg3, "zh", "proof", [0, 1], chat=hc, cache=saved3.pair)
assert st["failed"] == 0 and hc.asked[0] == [2] and job3["segments"][1]["tr"] == "到公园"


class FakeChat:
    """假的校对 AI：第一次漏一句，第二次补上。"""
    batch, attempts = 40, 2

    def __init__(self):
        self.asked = []

    def ask(self, system, payload, history=()):
        self.asked.append((payload, list(history)))
        rows = payload["segments"]
        if not history:
            items = [{"id": r["id"], "text": zh(r["text"]), **({"parts": [zh(p) for p in r["parts"]]} if r.get("parts") else {})}
                     for r in rows[1:]]
            items[-1]["uncertain"], items[-1]["reason"] = True, "听不清"
        else:
            items = [{"id": rows[0]["id"], "text": "补" + zh(rows[0]["text"])}]
        return {"items": items}, "raw"


job = {"name": "配信 星街すいせい.mp4", "outline": "大纲", "lang": "mix", "segments": [
    seg(1, "今日はいい天気", 0, 2, "ja"), seg(2, "这句是中文。", 2, 4, "zh"),
    seg(3, "散歩に行こう、", 4, 6, "ja", src="g"), seg(4, "公園まで", 6, 8, "ja", src="g"),
    seg(5, "それな", 8, 9, "zh")]}
cfg = {"glossary": "星街すいせい", "proof_mode": "api", "proof_provider": "deepseek", "proof_model": "m"}
chat = FakeChat()
saved = Box()
todo = T.pick(job["segments"], "zh")
stats = T.run(job, cfg, "zh", "proof", todo, chat=chat, cache=saved.pair)
segs = job["segments"]
assert job["tr_lang"] == "zh"
assert segs[1]["tr"] == "这句是中文。" and segs[1]["tr_st"] == "keep"  # 已经是中文：原样保留
assert segs[0]["tr"] == "补今天天气好" and segs[0]["tr_by"] == "ai"
assert [segs[2]["tr"], segs[3]["tr"]] == ["去散步吧，", "到公园"]
assert segs[4]["tr_st"] == "ask" and segs[4]["tr_why"] == "听不清"
assert stats == {"done": 2, "keep": 1, "ask": 1, "failed": 0}, stats
first = chat.asked[0][0]
assert first["title"] == "配信 星街すいせい" and first["glossary"] == ["星街すいせい"] and first["target"] == "中文"
assert first["segments"][1]["parts"] == ["散歩に行こう、", "公園まで"]
assert len(saved.data["rows"]) == 3
# 同样的输入再翻一次：沿用存下来的结果，不再请求
chat2 = FakeChat()
T.run(job, cfg, "zh", "proof", todo, chat=chat2, cache=saved.pair)
assert not chat2.asked

# 免费接口翻整个任务
job2 = {"name": "x.mp4", "segments": [seg(1, "很好吃。", 0, 2), seg(2, "それな。", 2, 3, "ja")]}
eng = FakeEngine({"很好吃。": "おいしい。"})
stats = T.run(job2, {"glossary": ""}, "ja", eng, T.pick(job2["segments"], "ja"))
assert job2["segments"][0]["tr"] == "おいしい。" and job2["segments"][0]["tr_by"] == "google"
assert job2["segments"][1]["tr_st"] == "keep" and stats["done"] == 1 and stats["keep"] == 1

# ---------- 导出 ----------
job = {"source": "C:/v/a.mp4", "line_max": "full", "tr_lang": "zh", "segments": [
    seg(1, "今日はいい天気ですね", 0, 2, "ja", tr="今天天气真好", tr_st="ok"),
    seg(2, "这句是中文", 2, 3, "zh", tr="这句是中文", tr_st="keep"),
    seg(3, "散歩に行こう", 3, 5, "ja", src="w", tr="去散步吧，到公园", tr_st="ok", tr_whole=True),
    seg(4, "公園まで", 5, 6, "ja", src="w", tr="", tr_st="ok", tr_whole=True),
]}
srt = subtitles.render(job, "SRT", "both")
blocks = srt.strip().split("\n\n")
assert len(blocks) == 4, srt
assert blocks[0].split("\n")[2:] == ["今日はいい天気ですね", "今天天气真好"]
assert blocks[1].split("\n")[2:] == ["这句是中文"]  # 原样保留只有一行
assert blocks[2].split("\n")[2:] == ["散歩に行こう", "去散步吧，到公园"]  # 整句译文每条都带
assert blocks[3].split("\n")[2:] == ["公園まで", "去散步吧，到公园"]
job["tr_top"] = "tr"
assert subtitles.render(job, "SRT", "both").strip().split("\n\n")[0].split("\n")[2:] == ["今天天气真好", "今日はいい天気ですね"]
assert "\n今天天气真好\n今日はいい天気ですね\n" in subtitles.render(job, "VTT", "both")
job["tr_top"] = "orig"
assert subtitles.render(job, "TXT", "both") == "今日はいい天気ですね\n今天天气真好\n这句是中文\n散歩に行こう公園まで\n去散步吧，到公园\n"
tr_only = subtitles.render(job, "SRT", "tr").strip().split("\n\n")
assert [b.split("\n")[2] for b in tr_only] == ["今天天气真好", "这句是中文", "去散步吧，到公园"]
assert tr_only[2].split("\n")[1] == "00:00:03,000 --> 00:00:06,000"  # 整句译文跨这句的全部时间
ass = subtitles.render(job, "ASS", "both")
assert "Style: Default," in ass and "Style: Trans," in ass
assert ass.count("Dialogue:") == 4 + 2  # 原文 4 条，译文 2 条（原样保留的那句不出译文）
assert "Dialogue: 0,0:00:03.00,0:00:06.00,Trans,,0,0,0,,去散步吧，到公园" in ass
assert subtitles.ass_color("#FFE9A8") == "&H00A8E9FF" and subtitles.ass_color("bad") == "&H00FFFFFF"
trans_style = next(x for x in ass.splitlines() if x.startswith("Style: Trans"))
assert ",46,&H00A8E9FF," in trans_style
# 只要原文时和以前一样
assert subtitles.render(job, "SRT", "orig") == subtitles.srt(subtitles.cues(job["segments"]))
# 没有译文的任务，双语也只出原文
plainjob = {"source": "a.mp4", "segments": [seg(1, "你好", 0, 1)]}
assert subtitles.render(plainjob, "SRT", "both") == subtitles.srt(subtitles.cues(plainjob["segments"]))
from pathlib import Path
assert subtitles._target(Path("C:/v/a.mp4"), ".srt", "both", job).name == "a.双语.srt"
assert subtitles._target(Path("C:/v/a.mp4"), ".srt", "tr", job).name == "a.中文.srt"
assert subtitles._target(Path("C:/v/a.mp4"), ".srt", "orig", job).name == "a.srt"

print("translate_unit ok")

# 走接口翻译时每翻完一批报一次进度
job_p = {"name": "x.mp4", "segments": [seg(i, f"今日はいい天気{i}です", i, i + 1, "ja") for i in range(1, 6)]}
seen_p = []


class AllChat:
    batch, attempts = 2, 1

    def ask(self, system, payload, history=()):
        return {"items": [{"id": r["id"], "text": "今天天气好" + str(r["id"])} for r in payload["segments"]]}, "raw"


T.run(job_p, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(5)), chat=AllChat(),
      report=lambda d, t: seen_p.append(d), batch=2)
assert seen_p[0] == 0 and len(seen_p) >= 4 and seen_p[-1] == 5 and seen_p == sorted(seen_p), seen_p
print("progress ok")

# 翻到一半出错：已经翻完的批存进了缓存，下次只翻剩下的；「全部重新翻译」(fresh) 不沿用
class Stop(Exception):
    pass


class DieChat:
    batch, attempts = 2, 1

    def __init__(self, die_after):
        self.n, self.die_after, self.asked = 0, die_after, []

    def ask(self, system, payload, history=()):
        if system == T.NAMES_SYSTEM:
            return {"names": []}, "raw"
        self.n += 1
        if self.n > self.die_after:
            raise Stop()
        self.asked.append([r["id"] for r in payload["segments"]])
        return {"items": [{"id": r["id"], "text": "今天天气好" + str(r["id"])} for r in payload["segments"]]}, "raw"


T.WORKERS, workers = 1, T.WORKERS  # 一批一批按顺序跑，才知道死在哪
job_d = {"name": "x.mp4", "segments": [seg(i, f"今日はいい天気{i}です", i, i + 1, "ja") for i in range(1, 6)]}
box_d = Box()
try:
    T.run(job_d, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(5)), chat=DieChat(2), cache=box_d.pair, batch=2)
    raise AssertionError("应该出错")
except Stop:
    pass
assert len(box_d.data["rows"]) == 4  # 前两批（4 句）存下来了
dc = DieChat(9)
st = T.run(job_d, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(5)), chat=dc, cache=box_d.pair, batch=2)
assert dc.asked == [[5]] and st["failed"] == 0, dc.asked
dc = DieChat(9)
T.run(job_d, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(5)), chat=dc, cache=box_d.pair, batch=2, fresh=True)
assert sum(map(len, dc.asked)) == 5
T.WORKERS = workers
print("cache ok")


# 要分好几批时先定专有名词的译法，每批都带上；原文里没有的、太长的不要；定过一次的下次沿用
class NameChat:
    batch, attempts = 2, 1

    def __init__(self):
        self.names_asked, self.seen = 0, []

    def ask(self, system, payload, history=()):
        if system == T.NAMES_SYSTEM:
            self.names_asked += 1
            assert payload["target"] == "中文" and any("すいせい" in t for t in payload["lines"])
            return {"names": [{"src": "すいせい", "tr": "彗星"}, {"src": "没出现的词", "tr": "x"}, {"src": "すいせい2", "tr": ""}]}, "raw"
        self.seen.append(payload.get("names"))
        return {"items": [{"id": r["id"], "text": "彗星说" + str(r["id"])} for r in payload["segments"]]}, "raw"


job_n = {"name": "x.mp4", "segments": [seg(i, f"すいせいが言った{i}です", i, i + 1, "ja") for i in range(1, 6)]}
box_n, nc = Box(), NameChat()
T.run(job_n, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(5)), chat=nc, cache=box_n.pair, batch=2)
assert nc.names_asked == 1 and nc.seen and all(x == [{"src": "すいせい", "tr": "彗星"}] for x in nc.seen), nc.seen
assert box_n.data["names"]["items"] == [{"src": "すいせい", "tr": "彗星"}]
nc2 = NameChat()
T.run(job_n, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(5)), chat=nc2, cache=box_n.pair, batch=2, fresh=True)
assert nc2.names_asked == 0 and nc2.seen[0] == [{"src": "すいせい", "tr": "彗星"}]  # 原文没变：沿用定好的
nc3 = NameChat()
T.run(job_n, {"glossary": "", "proof_mode": "api"}, "zh", "proof", [2], chat=nc3, cache=box_n.pair, batch=2, fresh=True)
assert nc3.names_asked == 0 and nc3.seen == [[{"src": "すいせい", "tr": "彗星"}]]  # 只翻一句：不再定，沿用

# 中日互译：日语句子翻成中文、中文句子翻成日语，没有原样保留的；进度按两份加起来报
job_m = {"name": "a.mp4", "lang": "mix", "segments": [seg(1, "今日はいい天気", 0, 2, "ja"), seg(2, "很好吃", 2, 4, "zh"),
                                                      seg(3, "それな", 4, 5, "zh")]}
eng = FakeEngine({"今日はいい天気": "今天天气好", "很好吃": "おいしい", "それな": "就是说"})
todo = T.pick(job_m["segments"], "mutual")
seen = []
st = T.run(job_m, {"glossary": ""}, "mutual", eng, todo, report=lambda d, n: seen.append((d, n)))
assert job_m["tr_lang"] == "mutual" and st == {"done": 3, "keep": 0, "ask": 0, "failed": 0}, st
assert [s["tr"] for s in job_m["segments"]] == ["今天天气好", "おいしい", "就是说"]
assert sorted((c[1], c[2]) for c in eng.calls) == [("ja", "zh"), ("zh", "ja")] and seen[-1] == (3, 3)
assert T.target_of([seg(1, "很好吃", 0, 1, "zh")], "mutual") == "ja" and T.target_of([seg(1, "很好吃", 0, 1, "zh")], "zh") == "zh"
# 以前按「翻成中文」原样保留的中文句子，改成互译时要翻
job_m["segments"][1].update(tr="很好吃", tr_st="keep", tr_by="keep", tr_src=T.fp("很好吃"))
assert T.pick(job_m["segments"], "mutual") == [1] and T.pick(job_m["segments"], "zh") == []
print("names ok")


# 接口翻译时用户取消：还没发的批不再发（Codex 审查 P2）
class Stop(Exception):
    pass


class CountChat(FakeChat):
    batch = 1

    def ask(self, system, payload, history=()):
        self.asked.append(payload)
        return {"items": [{"id": r["id"], "text": f"这是第{r['id']}句话"} for r in payload["segments"]]}, "raw"


cc, flag = CountChat(), {"n": 0}


def check():
    flag["n"] += 1
    if flag["n"] > 2:
        raise Stop()


job4 = {"name": "x.mp4", "lang": "ja", "segments": [seg(i, f"文{i}です", i * 2, i * 2 + 2, "ja") for i in range(1, 13)]}
saved4 = Box()
try:
    T.run(job4, cfg, "zh", "proof", T.pick(job4["segments"], "zh"), chat=cc, cache=saved4.pair, check=check)
    raise AssertionError("取消了还在翻")
except Stop:
    pass
assert len(cc.asked) < 12, len(cc.asked)
print("cancel ok")


# ---------- 交给 Agent：分批粘贴、按抄回的原文核对编号、漏的再要一次 ----------
def ctr(t):  # 假译文：中文加原文里的编号
    return "中文译文第" + "".join(c for c in t if c.isdigit()) + "句"


class MergeAgent:
    """假的 Agent（网页版那种）：每批把第 3、4 句合成一条、编号接着往下数（2026-12-07 实测长任务就是这样错位的），
    最后一句漏掉；最后的追问老老实实一句一句给。"""
    batch, attempts, where = None, 1, ""

    def __init__(self, skip_first=False):
        self.asked, self.wheres, self.skip_first = [], [], skip_first

    def ask(self, system, payload, history=()):
        assert system == T.SYSTEM_AGENT and not history
        rows = payload["segments"]
        self.asked.append([r["id"] for r in rows])
        self.wheres.append(self.where)
        if self.skip_first and len(self.asked) == 1:
            return {"items": []}, ""
        if "补上" in self.where or len(rows) < 5:  # 追问：照实给
            return {"items": [{"id": r["id"], "src": r["text"], "text": ctr(r["text"])} for r in rows]}, "raw"
        items, k = [], rows[0]["id"]
        i = 0
        while i < len(rows) - 1:  # 最后一句漏掉
            r = rows[i]
            if i == 2:  # 第 3、4 句合成一条，src 也抄了两句
                items.append({"id": k, "src": r["text"] + rows[i + 1]["text"], "text": ctr(r["text"]) + ctr(rows[i + 1]["text"])})
                i += 2
            else:
                items.append({"id": k, "src": r["text"], "text": ctr(r["text"])})
                i += 1
            k += 1
        return {"items": items}, "raw"


texts = [f"これは{i}番目の文で、内容が少しずつ違います" for i in range(1, 251)]
job_a = {"name": "x.mp4", "segments": [seg(i, t, i, i + 1, "ja") for i, t in enumerate(texts, 1)]}
T.AGENT_BATCH, batch_was = 100, T.AGENT_BATCH  # 250 句按每批最多 100 句：平分成 84、84、82
ag = MergeAgent()
st = T.run(job_a, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(250)), chat=ag, by="agent")
segs = job_a["segments"]
assert all(s.get("tr") == ctr(s["text"]) for s in segs), [(s["id"], s.get("tr")) for s in segs if s.get("tr") != ctr(s["text"])][:5]
assert st["done"] == 250 and st["failed"] == 0, st
# 3 批，每批漏掉和合并掉的并进下一批，最后只追问一次
assert [len(a) for a in ag.asked] == [84, 87, 85, 3], [len(a) for a in ag.asked]
assert ag.asked[1][:4] == [3, 4, 84, 85], ag.asked[1][:4]  # 合并的两句都不要，并进下一批；漏掉的最后一句也是
assert ag.asked[3] == [168, 169, 250], ag.asked[3]
assert ag.wheres[:2] == ["第 1 / 3 批，84 句", "第 2 / 3 批，87 句（含上一批漏掉的 3 句）"], ag.wheres
assert ag.wheres[3] == "补上漏掉或对不上原文的 3 句", ag.wheres
assert all(s["tr_by"] == "agent" for s in segs)

# 跳过一批（回复里一条也没有）：不追问，这一批算没翻，接着下一批
ag2 = MergeAgent(skip_first=True)
job_b = {"name": "x.mp4", "segments": [seg(i, t, i, i + 1, "ja") for i, t in enumerate(texts[:150], 1)]}
st = T.run(job_b, {"glossary": "", "proof_mode": "api"}, "zh", "proof", list(range(150)), chat=ag2, by="agent")
assert [len(a) for a in ag2.asked] == [75, 75, 3] and st["failed"] == 75 and st["done"] == 75, (st, [len(a) for a in ag2.asked])
T.AGENT_BATCH = batch_was
assert -(-818 // T.AGENT_BATCH) == 3  # 浅井-杂志会那样的 818 句：3 批

# check_items：抄回的原文对不上编号时改挂到那一句；哪句都对不上、没抄原文（Agent 要求抄）的不要
want, src = {1: 1, 2: 1, 3: 1}, {1: "今日はいい天気ですね", 2: "散歩に行きましょう", 3: "公園まで歩きます"}
got, miss = T.check_items({"items": [{"id": 1, "src": "散歩に行きましょう", "text": "去散步吧"},
                                     {"id": 2, "src": "全然違う文章です", "text": "x"},
                                     {"id": 3, "text": "走到公园"}]}, want, src, need_src=True)
assert got == {2: {"text": "去散步吧", "parts": None, "uncertain": False, "reason": ""}} and miss == [1, 3], (got, miss)
got, _ = T.check_items({"items": [{"id": 3, "text": "走到公园"}]}, want, src)  # 走接口时没要求抄原文
assert 3 in got
# 重复的短句（「そうですね。」）分不出是哪句时，按前面错开的句数挑：这里第 2 条抄的是第 3 句，错开 1 句，所以第 3 条的「そうですね。」是第 4 句
src5 = {1: "最初の文です長めに書きます", 2: "そうですね。", 3: "次の話題に移りたいと思います", 4: "そうですね。", 5: "最後です"}
got, miss = T.check_items({"items": [{"id": 1, "src": src5[1], "text": "第一句的译文"}, {"id": 2, "src": src5[3], "text": "第三句的译文"},
                                     {"id": 3, "src": "そうですね", "text": "是啊"}]}, {i: 1 for i in src5}, src5, need_src=True)
assert sorted(got) == [1, 3, 4] and miss == [2, 5], (sorted(got), miss)
assert T.same_src("今日は、いい天気ですね！", "今日はいい天気ですね") and not T.same_src("今日はいい天気ですね散歩に行きましょう", "今日はいい天気ですね")

# 粘贴：Agent 分几条消息回复、拼在一起粘贴；最后一段没写完时，写完的条目也要
two = '前半：\n```json\n{"items":[{"id":1,"text":"a"}]}\n```\n后半：\n```json\n{"items":[{"id":2,"text":"b"},{"id":3,"te'
assert [x["id"] for x in T.parse_paste(two)["items"]] == [1, 2], T.parse_paste(two)
assert T.parse_paste('{"items":[{"id":1,"text":"a"}]}')["items"][0]["id"] == 1
try:
    T.parse_paste("没有 JSON")
    raise AssertionError("应该报错")
except ValueError:
    pass
# Agent 粘贴的译文单独一套缓存键：以前一次粘贴全文时存下的（可能挂错了句子）不再沿用
r0 = {"id": 1, "text": "今日は"}
assert T.row_key(r0, {}, {}) != T.row_key(r0, {}, {}, agent=True)
print("agent batches ok")
