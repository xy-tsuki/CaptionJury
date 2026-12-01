"""Checks speaker numbering, sentence cuts and export without running any model."""
import os, sys, tempfile

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp(prefix="captionjury-test-")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
from core import sentences, speakers, subtitles


def sl(a, b):
    return (a, b, {"start": int(a * 16000), "end": int(b * 16000), "t0_cs": int(a * 100), "t1_cs": int(b * 100)})


# Windows cover every chunk, in order, and wide ones overlap.
slices = [sl(i * 20, i * 20 + 18) for i in range(40)]
detail = speakers.windows(slices, 30)
assert sum(len(g) for g in detail) == 40 and [i for g in detail for i in g] == list(range(40))
wide = speakers.windows(slices, 300, 60)
assert len(wide) > 2 and all(set(a) & set(b) for a, b in zip(wide, wide[1:])) and wide[-1][-1] == 39
assert speakers.windows([sl(0, 500), sl(501, 900)], 300, 60) == [[0], [1]]

# Short windows restart at S1, so the same number in two windows can be two people.
texts = {0: "今天天气很好我们出门吧", 1: "好的我去拿一下东西", 2: "今天天气很好我们出门吧好的我去拿"}
short = [([0], [("S1", "今天天气很好我们出门吧")]), ([1], [("S1", "好的我去拿一下东西")]), ([2], [("S1", "今天天气很好我们出门吧"), ("S2", "好的我去拿")])]
long_ = [([0, 1, 2], [("S1", "今天天气很好我们出门吧"), ("S2", "好的我去拿一下东西"), ("S1", "今天天气很好我们出门吧"), ("S2", "好的我去拿")])]
who = speakers.resolve(texts, short, long_)
assert set(who[0]) == {"1"} and set(who[1]) == {"2"}, who
assert who[2][0] == "1" and who[2][-1] == "2", who

# A quick reply the wide window missed goes to someone else in the conversation, not the same person.
texts = {0: "你好吗我很好谢谢", 1: "吃饭了吗还没有呢"}
short = [([0], [("S1", "你好吗"), ("S2", "我很好谢谢")]), ([1], [("S1", "吃饭了吗"), ("S2", "还没有呢")])]
long_ = [([0, 1], [("S1", "你好吗"), ("S2", "我很好谢谢"), ("S1", "吃饭了吗还没有呢")])]
who = speakers.resolve(texts, short, long_)
assert who[1][0] != who[1][-1], who

# Numbering joins across wide windows when they share enough speech, and starts a new number when they do not.
a = {("c", n): "A" for n in range(10)}
b = {("c", n): "B" for n in range(10)}
b.update({("d", n): "C" for n in range(10)})
merged, count = speakers._join([a, b])
assert count == 2 and merged["c", 0] == 1 and merged["d", 0] == 2

# A sentence is cut where the speaker changes, also without punctuation between them.
text = "我感觉啥咋说"
assert sentences._cut_speakers([(0, 6)], list("111222")) == [(0, 3), (3, 6)]
assert sentences._cut_speakers([(0, 6)], list("112111")) == [(0, 6)]
assert sentences._cut_speakers([(0, 6)], [None, None, "1", "1", "2", "2"]) == [(0, 4), (4, 6)]
segs = sentences.build(sentences.stitch([sl(0, 6)], {0: text}, {}, {0: list("111222")}), "zh")
assert [(s["text"], s["speaker"]) for s in segs] == [("我感觉", "1"), ("啥咋说", "2")], segs

# Sentences keep their speaker through DeepSeek's edits.
g = [{"qwen": "金公塔在哪", "times": [], "speaker": "2", "a": 0, "b": 1, "lang": "zh", "alt": "", "alt_name": "", "chunk": 0}]
assert sentences.apply_edit(g, "晴空塔在哪")[0]["speaker"] == "2"
# “另一遍”的写法也跟着原句走：改写、拆分、合并后都还在
g[0]["alts"] = [{"field": "moss", "text": "晴空塔在哪呀"}]
assert sentences.apply_edit(g, "晴空塔在哪")[0]["alts"] == g[0]["alts"]
assert all(s["alts"] == g[0]["alts"] for s in sentences.apply_edit(g, "晴空塔\n在哪"))
g2 = g + [{"qwen": "好", "times": [], "speaker": "2", "a": 1, "b": 2, "lang": "zh", "chunk": 0}]
assert sentences.apply_edit(g2, "晴空塔在哪好")[0]["alts"] == g[0]["alts"]

# 补插段（extra）可以和 Qwen 的句子一起改：它的字只占位，不写进 qwen；时间从补插段开始
x = {"qwen": "", "text": "我们明天早上", "times": [], "speaker": "", "a": 10.0, "b": 11.2, "spoken_end": 11.2, "lang": "zh", "chunk": 0, "extra": True, "whisper": "我们明天早上"}
q = {"qwen": "八点见吧。", "times": [(11.3 + i * 0.2, 11.5 + i * 0.2) for i in range(5)], "speaker": "1", "a": 11.3, "b": 12.3, "lang": "zh", "chunk": 0}
new = sentences.apply_edit([x, q], "我们明天早上八点见吧。")
assert len(new) == 1 and new[0]["qwen"] == "八点见吧。" and new[0]["a"] == 10.0 and new[0]["speaker"] == "1" and "extra" not in new[0], new
only = sentences.apply_edit([x], "我们明天早上")
assert only[0]["qwen"] == "" and only[0]["extra"] and only[0]["whisper"] == "我们明天早上", only

# 两句重新分成三句时，其他模型的文字按位置切开，中间那句不会拿到两句的全部文字
def seg(qw, wh, a):
    return {"qwen": qw, "times": [(a + i * 0.2, a + i * 0.2 + 0.2) for i in range(len(qw))], "speaker": "", "a": a, "b": a + len(qw) * 0.2, "lang": "ja", "chunk": 0, "whisper": wh}
g3 = [seg("いつもキモいとか言ってきてさだったら", "いつもキモいとか言ってきてさだったら", 0), seg("見なきゃいいじゃん別にお金払って", "見なきゃいいじゃん別にお金払って", 4)]
new = sentences.apply_edit(g3, "いつもキモいとか言ってきてさ\nだったら見なきゃいいじゃん\n別にお金払って")
assert [s["whisper"] for s in new] == ["いつもキモいとか言ってきてさ", "だったら見なきゃいいじゃん", "別にお金払って"], [s["whisper"] for s in new]

# 整句改写（和原来的字对不上大半）时 apply_edit 不接，rough_edit 照用 AI 的文字，时间按字数均摊
y = {"qwen": "かぐらめは聖戦装。", "times": [], "speaker": "1", "a": 12.0, "b": 13.2, "spoken_end": 13.2, "lang": "ja", "chunk": 0, "whisper": "かぐらめは生前葬"}
x2 = dict(x, text="カグラムや正々そう", whisper="カグラムや正々そう", a=11.0, b=12.0, spoken_end=12.0)
assert sentences.apply_edit([x2, y], "神楽めあ生前葬。") is None
r = sentences.rough_edit([x2, y], "神楽めあ生前葬。\nいいね。")
assert [s["text"] for s in r] == ["神楽めあ生前葬。", "いいね。"] and r[0]["a"] == 11.0 and abs(r[-1]["b"] - 13.2) < 1e-9
assert r[0]["qwen"] == "かぐらめは聖戦装。" and r[0]["whisper"] == "カグラムや正々そうかぐらめは生前葬" and r[0]["speaker"] == "1" and "extra" not in r[0], r

# 没说完、不停顿接着说的半句合成一句；有句末标点、换了人、停顿长或合起来太长的不合
def fs(text, a, b, who="1"):
    return {"qwen": text, "text": text, "times": [(a, b)] * len(text), "a": a, "b": b, "speaker": who, "span": [0, len(text)]}


m = sentences.merge_fragments([fs("我们明天早上", 0, 1), fs("八点见吧。", 1.1, 2)])
assert len(m) == 1 and m[0]["qwen"] == "我们明天早上八点见吧。" and m[0]["b"] == 2 and len(m[0]["times"]) == len(m[0]["qwen"]), m
assert len(sentences.merge_fragments([fs("好的。", 0, 1), fs("走吧。", 1.1, 2)])) == 2
assert len(sentences.merge_fragments([fs("我们明天早上", 0, 1), fs("八点见吧。", 1.1, 2, "2")])) == 2
assert len(sentences.merge_fragments([fs("我们明天早上", 0, 1), fs("八点见吧。", 1.5, 2)])) == 2
assert len(sentences.merge_fragments([fs("我们明天早上一起去那个", 0, 1), fs("新开的商场里面看看有没有打折的衣服。", 1.1, 2)])) == 2

# Numbers follow first appearance and skip people with no sentence left.
segs = [{"speaker": "3"}, {"speaker": ""}, {"speaker": "1"}, {"speaker": "3"}]
assert speakers.number(segs) == {"1": "说话人1", "2": "说话人2"} and [s["speaker"] for s in segs] == ["1", "", "2", "1"]

# Every format carries the name, and only when asked to.
segs = [{"a": 1, "b": 2, "text": "你好", "speaker": "1"}, {"a": 3, "b": 4, "text": "再见", "speaker": ""}]
c = subtitles.cues(segs, {"1": "小明"})
assert "[小明] 你好" in subtitles.srt(c) and "\n再见\n" in subtitles.srt(c)
assert "<v 小明>你好" in subtitles.vtt(c) and "小明：你好\n再见\n" == subtitles.txt(c)
assert "Default,小明,0,0,0,,[小明] 你好" in subtitles.ass(c) and "Default,,0,0,0,,再见" in subtitles.ass(c)
assert "小明" not in subtitles.srt(subtitles.cues(segs))
# 按每条字数拆长句：先在句末标点后，再在逗号后，再在停顿最长处；拆开处的时间用那个字的开始时间
long = {"a": 10.0, "b": 17.0, "text": "今天我们去了东京塔。人特别多但是风景很好看", "qwen": "今天我们去了东京塔人特别多但是风景很好看",
        "ct": [10 + i * 0.25 for i in range(9)] + [13.0, 13.2, 13.4, 13.6] + [15.0 + i * 0.15 for i in range(7)]}
c = subtitles.cues([long], max_chars=10)
assert [x[2] for x in c] == ["今天我们去了东京塔。", "人特别多", "但是风景很好看"], c
assert c[0][0] == 10.0 and c[1][0] == 13.0 and c[2][0] == 15.0 and c[-1][1] == 17.0, c
assert [x[2] for x in subtitles.cues([long], max_chars=12)] == ["今天我们去了东京塔。", "人特别多但是风景很好看"]
assert [x[2] for x in subtitles.cues([long], max_chars=28)] == [long["text"]]
# 没有逐字时间（旧任务）时按字数分摊；不会把标点放到一条的开头
c = subtitles.cues([dict(long, ct=None)], max_chars=12)
assert c[0][2] == "今天我们去了东京塔。" and abs(c[1][0] - (10 + 10 * 7 / 21)) < 1e-9, c
assert all(not x[2][0] in "。，、" for x in subtitles.cues([{"a": 0, "b": 5, "text": "あ、" * 10}], max_chars=6))
# 没有标点时按字形猜词的分界：不拆常用词、汉字词和“お”接头词
cut = lambda t, m=12: [x[2] for x in subtitles.cues([{"a": 0, "b": 5, "text": t, "qwen": t}], max_chars=m)]
assert cut("なんかお葬式いいなって思う。", 8) == ["なんかお葬式", "いいなって思う。"]
assert cut("如果明天下雨的话我们就改到下周再去吧") == ["如果明天下雨的话", "我们就改到下周再去吧"]
assert cut("我觉得这个方案其实还不错但是价格有点贵", 14) == ["我觉得这个方案其实还不错", "但是价格有点贵"]
assert cut("シノギありがとうございます。", 8) == ["シノギ", "ありがとうございます。"]
# 有分词器时不切在词中间（以前会切出「麦当|劳」「ファームウェアエ|ンジニア」「Gene On|tology」）
from core import words  # noqa: E402
if words.bounds("为什么他们去麦当劳") is None:  # 没装 jieba / TinySegmenter（requirements.txt）时跳过这几条
    print("跳过分词器的测试：jieba 或 tinysegmenter 没装")
else:
    assert 8 not in words.bounds("为什么他们去麦当劳")
    assert cut("为什么他们去麦当劳连手套都没有？") == ["为什么他们去麦当劳", "连手套都没有？"]
    assert "ファームウェアエンジニアリング" in "|".join(cut("ということでね、ファームウェアエンジニアリングというねタイトルで", 12))
    assert not any(x.endswith("Gene On") for x in cut("まあ Gene Ontology という解析なんですけど、", 8))
    assert cut("はい。じゃあ行きましょうか。はい。", 8) == ["はい。", "じゃあ行きましょうか。", "はい。"]
    # 条数尽量少：28 个字、每条 12 字时切 3 条，不因为一刀一刀地切而多出一条
    assert len(cut("いつもなんかキモいとかさつまんないとか私に言ってきてさ", 8)) == 3
# 分词器不能用时退回按字形猜的规则，照样能切
words._broken, saved = True, words._tiny
words._tiny = None
words.bounds.cache_clear()
assert cut("如果明天下雨的话我们就改到下周再去吧") == ["如果明天下雨的话", "我们就改到下周再去吧"]
assert cut("シノギありがとうございます。", 8) == ["シノギ", "ありがとうございます。"]
words._broken, words._tiny = False, saved
words.bounds.cache_clear()
# 改过的字对不上 Qwen 时，拆开处用按字数估的时间
assert subtitles.char_times("东京塔很高", "东经他很高", [0, 1, 2, 3, 4]) == [0, None, None, 3, 4]
# 不同用途的字数上限
assert subtitles.LINE_MAX["wide"] > subtitles.LINE_MAX["tall"] and subtitles.LINE_MAX["full"] == subtitles.MAX_CHARS

# 去掉标点：句号删掉，逗号和顿号换成空格，其他标点不动
assert subtitles.plain("今日は、晴れ。そうだね，走吧。好吗？") == "今日は 晴れそうだね 走吧好吗？"
assert subtitles.cues([{"a": 0, "b": 1, "text": "你好，再见。"}], no_punct=True)[0][2] == "你好 再见"
assert subtitles.cues([{"a": 0, "b": 1, "text": "你好，再见。"}])[0][2] == "你好，再见。"
# Quiet speech the detector missed is kept when it stands out from the noise; plain noise between is dropped.
from core import chunks
lv = [100] * 300
lv[20:60] = [900] * 40  # speech the detector found
lv[75:90] = [200] * 15  # quiet speech it missed, 1.5 s after
lv[200:210] = [800] * 10  # a lone loud sound far away
vad = [{"start": 20 * 1600, "end": 60 * 1600}]
spans = chunks.regions(vad, lv)
assert spans[0][0] <= 20 and spans[0][1] >= 90 and any(a <= 200 < b for a, b in spans) and not any(a < 140 < b for a, b in spans), spans

# Long stretches are cut near 30 seconds, at their quietest moment, with no short scrap left at the end.
lv = [900] * 700
lv[330] = lv[331] = lv[332] = 10
assert chunks._cut(0, 700, lv) == [(0, 331), (331, 700)], chunks._cut(0, 700, lv)
assert all(250 <= b - a <= 350 for a, b in chunks._cut(0, 2000, [900] * 2000))
assert min(b - a for a, b in chunks._cut(0, 1044, [900] * 1044)) >= 300  # 104 s: three even pieces, not 30+30+30+14
assert chunks._cut(0, 1044, [900] * 1044, 15)[0][1] in range(113, 188)  # the second pass's first piece is about 15 s


# Overlapping chunks: each keeps the words in the part it owns, and the seam takes the later chunk's punctuation.
def words(text, t0, t1):
    step = (t1 - t0) / len(text)
    return [{"text": c, "t0": int((t0 + i * step) * 100), "t1": int((t0 + (i + 1) * step) * 100)} for i, c in enumerate(text)]


def chunk(a, b, own0, own1):
    return (a, b, {"start": int(a * 16000), "end": int(b * 16000), "t0_cs": int(a * 100), "t1_cs": int(b * 100), "own0": own0, "own1": own1})


sl2 = [chunk(0, 30.5, 0, 30), chunk(27, 50, 30, 50)]
w0 = words("我们今天要去东京", 26.0, 29.9)
for later, joined in (("要去东京塔看看。", "我们今天要去东京塔看看。"), ("要去东京。塔看看。", "我们今天要去东京。塔看看。")):
    w1 = words(later.replace("。", "")[:4], 28.0, 29.9) + words("塔看看", 30.1, 31.0)
    text, times, who, est = sentences.stitch(sl2, {0: "我们今天要去东京。", 1: later}, {0: w0, 1: w1})
    assert text == joined, text
    assert len(times) == len(text) and times[text.index("塔")][0] > 30
segs = sentences.build(sentences.stitch(sl2, {0: "我们今天要去东京。", 1: "要去东京塔看看。"}, {0: w0, 1: words("要去东京", 28, 29.9) + words("塔看看", 30.1, 31)}), "zh")
assert [s["text"] for s in segs] == ["我们今天要去东京塔看看。"] and abs(segs[0]["a"] - 26.0) < 0.01, segs

# A chunk that heard nothing before its cut keeps the earlier chunk's full stop.
text = sentences.stitch(sl2, {0: "我们到了。", 1: "下车吧。"}, {0: words("我们到了", 27, 29), 1: words("下车吧", 31, 32)})[0]
assert text == "我们到了。下车吧。", text

# Backup groups follow sentence edges and language, with spans into the group's joined text.
segs = [{"a": a, "spoken_end": a + 1, "lang": l, "qwen": q} for a, l, q in ((0, "zh", "你好。"), (1.5, "zh", "走吧。"), (3, "ja", "はい。"), (4.5, "zh", "好。"), (40, "zh", "再见。"))]
gs = sentences.groups(segs, "zh")
assert [[s["qwen"] for s in g] for g in gs] == [["你好。", "走吧。"], ["好。"], ["再见。"]] and segs[1]["span"] == [3, 6] and segs[1]["chunk"] == 0
# A chunk that only reads the hint back is dropped; real speech mentioning a hinted word is kept.
from core.pipeline import _echoes, _hint
h = _hint(["零重力座椅", "问界M9", "问界M8"])
assert _echoes("零重力座椅，问界M9，问界M8。", h) and not _echoes("这个零重力座椅真的很舒服，我们试一下吧", h) and not _echoes("嗯。", h)
# 校对页标的拆分位置和导出的切法一致
s = {"text": "つーかさ別にさ見たくないなら見なきゃ良くない？", "a": 0, "b": 4}
cut = subtitles.breaks(s, 12)
assert cut and [x[2] for x in subtitles.cues([s], max_chars=12)] == [s["text"][a:b] for a, b in zip([0] + cut, cut + [len(s["text"])])]
assert subtitles.breaks({"text": "短句。"}, 12) == []

# 校对页按每条字数拆好；换字数时拼回原句再拆，文字和各模型的写法都能还原
from core import lines  # noqa: E402
q = "いつもなんかキモいとかさつまんないとか私に言ってきてさ"
long = {"id": 1, "text": q + "、", "qwen": q, "ct": [i * 0.1 for i in range(len(q))], "a": 0.0, "b": 3.0,
        "lang": "ja", "status": "fix", "why": "改了", "speaker": "", "whisper": q, "alts": [{"field": "moss", "text": "x"}]}
short = {"id": 2, "text": "はい。", "qwen": "はい。", "ct": [3.2, 3.3, None], "a": 3.2, "b": 3.6, "lang": "ja", "status": "ok", "why": ""}
job = {"segments": [dict(long), dict(short)], "line_max": "tall"}
assert lines.ensure(job) and not lines.ensure(job)
segs = job["segments"]
# 竖屏每条 12 字，日语放宽到 18 字：28 个字拆成 2 条
assert len(segs) == 3 and [s["id"] for s in segs] == [1, 2, 3] and all(len(s["text"]) <= 18 for s in segs), [s["text"] for s in segs]
assert "".join(s["text"] for s in segs[:2]) == long["text"] and "".join(s["whisper"] for s in segs[:2]) == q
assert all(len(s["ct"]) == len(s["qwen"]) for s in segs) and segs[0]["alts"] and "alts" not in segs[1]
assert segs[0]["a"] == 0.0 and segs[1]["b"] == 3.0 and segs[0]["b"] == segs[1]["a"] == segs[1]["ct"][0]
segs[1]["status"] = "ask"
job["line_max"] = "full"
lines.ensure(job)
back = job["segments"]
assert len(back) == 2 and back[0]["text"] == long["text"] and back[0]["qwen"] == q and back[0]["whisper"] == q, back
assert back[0]["status"] == "ask" and back[0]["ct"] == long["ct"] and len(back[0]["alts"]) == 1 and "src" not in back[0]

# 日语每条字数按中文的 1.5 倍；ASS 里日语那行小一号
assert subtitles.char_limit("今日はいい天気", 12) == 18 and subtitles.char_limit("今天天气好", 12) == 12
a_ = subtitles.render({"segments": [{"id": 1, "a": 0, "b": 1, "text": "こんにちは。"}, {"id": 2, "a": 1, "b": 2, "text": "你好。"}]}, "ASS")
assert "{\\fs51}こんにちは。" in a_ and ",,你好。" in a_, a_

# 语气词“さ”不放在条首
t = "つーかさ別にさ見たくないなら見なきゃ良くない？"
assert all(t[a] != "さ" for a, _ in subtitles.split_line(t, [None] * len(t), 18))

# 自定义每条字数：中文、日语分开；改了数要重拆
cj = {"line_max": "custom", "line_zh": 8, "line_ja": 14}
assert subtitles.line_max(cj) == (8, 14) and subtitles.split_key(cj) == "custom:8:14"
assert subtitles.char_limit("今日はいい天気", (8, 14)) == 14 and subtitles.char_limit("今天", (8, 14)) == 10 - 2
assert subtitles.custom_limits({"line_zh": "x", "line_ja": 999}) == (subtitles.CUSTOM_ZH, subtitles.CUSTOM_RANGE[1])
cs = {"id": 1, "a": 0, "b": 6, "text": "今天天气很好我们一起去公园散步吧然后吃饭", "lang": "zh", "status": "ok"}
assert all(b - a <= 8 for a, b, _, _ in subtitles.pieces(dict(cs), (8, 14)))
from core import lines as _lines  # noqa: E402
cj["segments"] = [dict(cs)]
assert _lines.ensure(cj) and cj["split"] == "custom:8:14" and not _lines.ensure(cj)
cj["line_zh"] = 12
assert _lines.ensure(cj)

print("all passed")
