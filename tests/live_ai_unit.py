"""实时 AI 层（core/live_ai.py）的单元测试：假会话、假接口，不需要模型和网络。"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import live_ai  # noqa: E402
from core.live_ai import LiveAI, accept_fix, check_summary, summary_md  # noqa: E402
live_ai.MT_GAP = 0  # 测试里不用隔开请求
live_ai.FIX_SEC, live_ai.FIX_WAIT = 8.0, 15.0  # 下面的修正用例按这两个数写的

# ---------- 修正是否采用 ----------
assert accept_fix("今日はジャンルの話です", "今日はジャーナルの話です")  # 专有名词改对
assert not accept_fix("今日はいい天気です。", "今日はいい天気です！")  # 只动标点不算
assert not accept_fix("嗯我们开始吧", "")
assert not accept_fix("这个实验结果不错", "总之今天的会议讨论了很多关于实验设计和数据分析的问题")  # 改太多
assert not accept_fix("日焼は大事", "认知症")  # 长度差太多
assert accept_fix("日焼は大事です", "認知症は大事です")

# ---------- 摘要结构 ----------
s = check_summary({"topics": [{"title": "实验", "t": "65", "points": ["结果不错", 3, ""]}, {"title": "", "points": []},
                              {"title": "开场", "t": 0, "points": ["打招呼"]}], "decisions": ["下周交"], "todos": None})
assert [t["title"] for t in s["topics"]] == ["开场", "实验"] and s["topics"][1]["t"] == 65.0, s
assert s["topics"][1]["points"] == ["结果不错", "3"] and s["decisions"] == ["下周交"] and s["todos"] == [], s
assert check_summary({"items": []}) is None and check_summary({"topics": [{"x": 1}]}) is None
md = summary_md(s, "组会")

# 合并：没提到的话题、要点、决定、待办都保留；带 id 的更新原话题，id 0 开新话题；同名话题并进去
old = {"topics": [{"id": 1, "title": "开场", "t": 0, "points": ["打招呼", "介绍议程"]}, {"id": 2, "title": "实验", "t": 60, "points": ["结果不错"]}],
       "decisions": ["下周交"], "todos": ["写报告"]}
upd = check_summary({"topics": [{"id": 2, "title": "实验结果", "t": 60, "points": ["准确率 92%"]}, {"id": 0, "title": "下一步", "t": 120, "points": ["加数据"]},
                                {"id": 0, "title": "开场", "t": 0, "points": ["主持人是小王"]}],
                     "decisions": ["下周交。"], "todos": ["整理数据"]})
m = live_ai.merge_summary(old, upd)
assert [(t["id"], t["title"]) for t in m["topics"]] == [(1, "开场"), (2, "实验结果"), (3, "下一步")], m
assert m["topics"][1]["points"] == ["准确率 92%", "结果不错"] and m["topics"][0]["points"] == ["主持人是小王", "打招呼", "介绍议程"], m
assert m["decisions"] == ["下周交"] and m["todos"] == ["写报告", "整理数据"], m
assert old["topics"][1]["points"] == ["结果不错"]  # 不改旧的那份
assert live_ai.merge_summary(None, upd)["topics"][0]["id"] == 1
assert md.startswith("# 组会") and "## 实验（01:05）" in md and "## 决定\n- 下周交" in md, md


# ---------- 假会话和假接口 ----------
class FakeSession:
    def __init__(self):
        self.state = {"items": [], "rev": 0, "elapsed": 0, "draft": None}
        self.terms = ["ジャーナル"]
        self.lock = threading.Lock()

    def bump(self):
        with self.lock:
            self.state["rev"] += 1

    def add(self, a, b, text, g=1, st="final"):
        k = len(self.state["items"]) + 1
        self.state["items"].append({"i": k - 1, "k": k, "g": g, "a": a, "b": b, "text": text, "st": st})
        self.state["elapsed"] = b


class FakeChat:
    """按 system 提示词认出是哪一步，回固定的结果；fail 次数内抛错。"""

    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def ask(self, system, payload):
        kind = "fix" if "改错" in system else "tr" if "译成" in system else "sum"
        self.calls.append((kind, payload))
        if self.fail:
            self.fail -= 1
            raise ValueError("接口返回 500：服务忙")
        if kind == "fix":
            return {"items": [{"k": x["k"], "text": x["text"].replace("ジャンル", "ジャーナル"), "reason": "词库"} for x in payload["lines"]]
                    + [{"k": 999, "text": "不存在的句子"}]}, ""
        if kind == "tr":
            # 中文句子原样写回（已经是目标语言），其余加「译：」
            return {"items": [{"k": x["k"], "tr": x["text"] if x["text"] == "你好" else "译：" + x["text"]} for x in payload["lines"]]}, ""
        # 只回新话题（id 0），旧的不回：程序要原样保留
        return {"topics": [{"id": 0, "title": f"话题{len(self.calls)}", "t": payload["new"][0]["t"], "points": ["要点"]}], "decisions": [], "todos": ["写报告"]}, ""


class FakeMT:
    """假的翻译接口。"""
    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def lines(self, texts, tgt):
        self.calls.append(list(texts))
        if self.fail:
            self.fail -= 1
            raise ValueError("谷歌翻译连不上")
        return ["你好" if t == "你好" else f"MT:{t}" for t in texts]


def make(conf, fail=0, mt=None):
    sess = FakeSession()
    chat = FakeChat(fail)
    mt = mt or FakeMT()
    ai = LiveAI(sess, chat_factory=lambda c: chat, mt_factory=lambda e: mt)
    ai.set_conf(conf)
    return sess, ai, chat, mt


# 全关：什么都不做
sess, ai, chat, mt = make({})
sess.add(0, 5, "大家好")
assert not ai.step(True) and not chat.calls and not mt.calls

# 修正：攒够 FIX_SEC 秒才交；暂定段不修正；结束时剩下的也交
sess, ai, chat, mt = make({"fix": True})
sess.add(0, 5, "今日はジャンルの話です")
assert not ai.step_fix()  # 才 5 秒
sess.add(5, 9, "雑誌の話もします")
sess.add(9, 30, "暂定的不修正", st="tent")
assert ai.step_fix() and len(chat.calls) == 1 and [x["k"] for x in chat.calls[0][1]["lines"]] == [1, 2]
it = sess.state["items"][0]
assert it["text"] == "今日はジャーナルの話です" and it["asr"] == "今日はジャンルの話です" and it["ai"] == "fix", it
assert sess.state["ai"]["fixed"] == 1 and sess.state["rev"] == 1 and "ai_ok" not in sess.state["items"][2]
assert chat.calls[0][1]["terms"] == ["ジャーナル"] and "summary" not in chat.calls[0][1]  # 不带摘要，请求短一点
assert not ai.step_fix()  # 都修正过了
sess.add(30, 33, "最後にジャンル")
assert not ai.step_fix() and ai.step_fix(ending=True)  # 结束时不够秒数也交
assert sess.state["items"][-1]["text"] == "最後にジャーナル"
assert "fix" in sess.state["ai"]["secs"]

# 第一遍写法交给修正对照
sess, ai, chat, mt = make({"fix": True})
ai.p1[1] = "今日は日焼けの話"
sess.add(0, 21, "今日はジャンルの話")
ai.step_fix()
assert chat.calls[0][1]["first_pass"] == ["今日は日焼けの話"], chat.calls[0][1]

# 翻译（默认谷歌这类翻译接口）：暂定段一出来就翻，不等定稿；本来就是目标语言的不重复显示
sess, ai, chat, mt = make({"tr": "zh"})
sess.add(0, 3, "こんにちは", st="tent")
sess.add(3, 6, "你好", st="tent")
assert ai.step_tr() and not chat.calls and mt.calls == [["こんにちは", "你好"]]
a, b = sess.state["items"]
assert a["tr"] == "MT:こんにちは" and b["tr"] == "" and b["tr_src"] == "你好", (a, b)
assert not ai.step_tr()
a["text"] = "こんばんは"  # 暂定段改了字：马上重翻
assert ai.step_tr() and a["tr"] == "MT:こんばんは" and mt.calls[-1] == ["こんばんは"]
ai.set_conf({"tr": "en"})  # 换目标语言全部重翻
assert ai.step_tr() and len(mt.calls[-1]) == 2

# 一样的原文不再请求
sess, ai, chat, mt = make({"tr": "zh"})
sess.add(0, 3, "はい", st="tent")
ai.step_tr()
sess.add(3, 6, "はい", st="tent")
assert ai.step_tr() and len(mt.calls) == 1 and sess.state["items"][1]["tr"] == "MT:はい"

# 定稿、修正改过字的：转写中先留着旧译文不重翻（省请求、不闪），结束时统一重翻
sess, ai, chat, mt = make({"tr": "zh"})
sess.add(0, 3, "ジャンルの話", st="final")
ai.step_tr()
x = sess.state["items"][0]
x["text"] = "ジャーナルの話"
assert not ai.step_tr() and x["tr"] == "MT:ジャンルの話"
assert ai.step_tr(ending=True) and x["tr"] == "MT:ジャーナルの話"

# 正在说的草稿不翻
sess, ai, chat, mt = make({"tr": "zh"})
sess.state["draft"] = {"a": 0, "b": 2, "text": "ありがとう"}
assert not ai.step_tr() and not mt.calls

# 悬浮窗字幕流优先：暂定段被第二遍换掉后还在字幕流里，照样先翻它
sess, ai, chat, mt = make({"tr": "zh"})
t = {"k": 50, "a": 9, "b": 12, "text": "最新のひとこと", "st": "tent"}
sess.state["cap"] = [t]
sess.add(0, 3, "古い定稿", st="final")
assert ai.step_tr() and mt.calls[0] == ["最新のひとこと"] and t["tr"]
assert ai.step_tr() and mt.calls[1] == ["古い定稿"]

# 第二遍换成定稿：暂定段的译文按字数分给定稿，标成临时，结束时重翻
old = [{"text": "今日は天気がいい。散歩しよう", "tr": "今天天气好。去散步吧", "tr_lang": "zh"},
       {"text": "公園まで", "tr": "到公园", "tr_lang": "zh"}]
new = [{"text": "今日は天気がいい。"}, {"text": "散歩しよう、公園まで"}]
live_ai.carry_tr(old, new)
assert new[0]["tr"] == "今天天气好。" and new[1]["tr"] == "去散步吧到公园" and new[1]["tr_tmp"] and new[1]["tr_src"] is None, new
new = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
live_ai.carry_tr([{"text": "abc", "tr": "One. Two.", "tr_lang": "en"}], new)
assert [x["tr"] for x in new] == ["One.", "", "Two."], new
sess, ai, chat, mt = make({"tr": "en"})
sess.state["items"] = new
for i, x in enumerate(new):
    x.update(k=i + 1, a=i, b=i + 1, st="final")
assert ai.step_tr() and mt.calls[-1] == ["b"]  # 转写中只补翻分不到译文的
assert ai.step_tr(ending=True) and mt.calls[-1] == ["a", "c"]  # 结束时临时译文全部重翻

# 被谷歌限流（429）：一次比一次歇得久，成功一次就恢复
sess, ai, chat, mt = make({"tr": "zh"})
ai._fail("tr", ValueError("谷歌翻译返回 429（请求太频繁，过一会儿再试）"))
assert ai.backoff == live_ai.BACKOFF[0] and "30 秒后再试" in sess.state["ai"]["error"]
ai._fail("tr", ValueError("谷歌翻译返回 429"))
assert ai.backoff == 60
sess.add(0, 3, "はい", st="tent")
ai.fail_at["tr"] -= 30
assert not ai.step_tr()  # 还要歇 60 秒
ai.fail_at["tr"] -= 31
assert ai.step_tr() and ai.backoff == 0 and sess.state["ai"]["error"] == ""

# AI 翻译：一次最多 TR_MAX_AI 句，积压时先翻最新的；只带出现在这几句里的词库词
sess, ai, chat, mt = make({"tr": "zh", "tr_engine": "ai"})
for n in range(live_ai.TR_MAX_AI + 2):
    sess.add(n, n + 1, f"第{n}句ジャーナル" if n == 7 else f"第{n}句", st="tent")
assert ai.step_tr() and [x["k"] for x in chat.calls[0][1]["lines"]] == list(range(3, 9)) and not mt.calls
assert chat.calls[0][1]["terms"] == ["ジャーナル"] and len(chat.calls[0][1]["before"]) == live_ai.BEFORE
assert ai.step_tr() and [x["k"] for x in chat.calls[1][1]["lines"]] == [1, 2]
assert all(x["tr"].startswith("译：") for x in sess.state["items"])


# 漏翻的句子下一轮重翻一次，还漏就放弃（不会每秒请求一次）
class Skip(FakeChat):
    def ask(self, system, payload):
        self.calls.append(("tr", payload))
        return {"items": []}, ""


sess = FakeSession()
chat = Skip()
ai = LiveAI(sess, chat_factory=lambda c: chat)
ai.set_conf({"tr": "zh", "tr_engine": "ai"})
sess.add(0, 3, "こんにちは")
assert ai.step_tr() and ai.step_tr() and not ai.step_tr() and len(chat.calls) == 2
assert sess.state["items"][0]["tr"] == ""

# 修正改了字的句子结束时重翻
sess, ai, chat, mt = make({"fix": True, "tr": "zh"})
sess.add(0, 21, "ジャンルの話")
assert ai.step_tr() and sess.state["items"][0]["tr"] == "MT:ジャンルの話"
assert ai.step_fix() and not ai.step_tr()
assert ai.step_tr(ending=True) and sess.state["items"][0]["tr"] == "MT:ジャーナルの話"

# 摘要：第一次攒到 SUM_FIRST 秒就出（暂定段也算，不等定稿和修正），之后每 SUM_SEC 秒增量更新，结束时更新到最后
sess, ai, chat, mt = make({"summary": True, "fix": True})
sess.add(0, 10, "开场", st="tent")
assert not ai.step_sum()
sess.add(10, 25, "实验结果", st="tent")
assert ai.step_sum() and sess.state["summary"]["topics"][0]["title"] == "话题1" and sess.state["srev"] == 1
assert sess.state["summary"]["upto"] == 25 and sess.state["summary"]["todos"] == ["写报告"]
sess.add(25, 45, "讨论")
assert not ai.step_sum()
assert ai.step_sum(ending=True) and len(sess.state["summary"]["topics"]) == 2
assert chat.calls[-1][1]["summary"]["topics"][0]["title"] == "话题1" and "upto" not in chat.calls[-1][1]["summary"]  # 带着上一版
assert [x["text"] for x in chat.calls[-1][1]["new"]] == ["讨论"]  # 只给新内容

# 接口出错：记下错误（写明是哪条线），这条线冷却，别的线照跑；之后恢复
sess, ai, chat, mt = make({"tr": "zh", "summary": True}, mt=FakeMT(fail=1))
sess.add(0, 30, "こんにちは")
try:
    ai.step_tr()
except ValueError as e:
    ai._fail("tr", e)
assert sess.state["ai"]["error"].startswith("翻译：") and "谷歌" in sess.state["ai"]["error"]
assert not ai.step_tr()  # 冷却中
assert ai.step_sum()  # 摘要不受影响
ai.fail_at["tr"] -= live_ai.RETRY_AFTER["tr"] + 1
assert ai.step_tr() and sess.state["ai"]["error"] == "" and sess.state["items"][0]["tr"]

# 线程：三条线各跑各的，结束时 finish 把剩下的做完
sess, ai, chat, mt = make({"fix": True, "tr": "zh", "summary": True})
ai.start()
sess.add(0, 4, "ジャンル")
ai.finish(10)
x = sess.state["items"][0]
assert x["text"] == "ジャーナル" and x["tr"] == "MT:ジャーナル" and sess.state["summary"], (x, sess.state)
assert len(ai.threads) == 3 and not any(t.is_alive() for t in ai.threads)


# 摘要慢不挡翻译：摘要请求卡住时，翻译照样出
class Slow(FakeChat):
    def __init__(self):
        super().__init__()
        self.gate = threading.Event()

    def ask(self, system, payload):
        if "摘要" in system:
            self.gate.wait(5)
        return super().ask(system, payload)


sess = FakeSession()
slow, mt = Slow(), FakeMT()
ai = LiveAI(sess, chat_factory=lambda c: slow, mt_factory=lambda e: mt)
ai.set_conf({"tr": "zh", "summary": True})
sess.add(0, 25, "一句话", st="tent")
ai.start()
for _ in range(50):
    if sess.state["items"][0].get("tr"):
        break
    time.sleep(0.05)
assert sess.state["items"][0]["tr"] == "MT:一句话" and sess.state["summary"] is None
slow.gate.set()
ai.finish(10)
assert sess.state["summary"]

# 线程里出错不会让线程退出（没结束时），结束时出错直接收尾
sess, ai, chat, mt = make({"tr": "zh", "tr_engine": "ai"}, fail=5)
ai.start()
sess.add(0, 3, "こんにちは")
ai.finish(10)
assert not any(t.is_alive() for t in ai.threads) and sess.state["ai"]["error"]

# 接口设置：缺密钥、Agent 方式时给出能看懂的原因
for c, cfg, want in [({"engine": "llm", "provider": "zhipu"}, {}, "智谱"),
                     ({"engine": "proof"}, {"proof_mode": "agent"}, "Agent"),
                     ({"engine": "proof"}, {"proof_mode": "api", "proof_provider": "deepseek"}, "密钥")]:
    try:
        live_ai.make_chat(cfg, live_ai.CONF | c)
        raise AssertionError("应该报错")
    except RuntimeError as e:
        assert want in str(e), e
try:
    live_ai.make_mt("baidu")
    raise AssertionError("应该报错")
except RuntimeError as e:
    assert "百度" in str(e)

# ---------- 翻译接口（假的网络请求） ----------
g = live_ai.Google(post=lambda url, params, data: (200, json.dumps([[["你好\n", "こんにちは\n"], ["谢谢", "ありがとう"]]])))
assert g.lines(["こんにちは", "ありがとう"], "zh") == ["你好", "谢谢"]
seen = []


def post(url, params, data):
    seen.append(data["q"])
    return 200, json.dumps([[["合在一起", data["q"]]]] if "\n" in data["q"] else [[["T" + data["q"], data["q"]]]])


assert live_ai.Google(post=post).lines(["a", "b"], "en") == ["Ta", "Tb"] and seen == ["a\nb", "a", "b"]  # 行数对不上就一行行翻
try:
    live_ai.Google(post=lambda *a: (429, "")).lines(["a"], "zh")
    raise AssertionError("应该报错")
except ValueError as e:
    assert "429" in str(e)
bd = live_ai.Baidu("id", "sec", post=lambda url, params, data: (200, json.dumps({"trans_result": [{"src": q, "dst": "D" + q} for q in data["q"].split("\n")]})))
bd.GAP = 0
assert bd.lines(["x", "y"], "ja") == ["Dx", "Dy"]
bd = live_ai.Baidu("id", "sec", post=lambda *a: (200, json.dumps({"error_code": "54004", "error_msg": "x"})))
try:
    bd.lines(["x"], "zh")
    raise AssertionError("应该报错")
except ValueError as e:
    assert "额度" in str(e)

print("live_ai_unit: 全部通过")
