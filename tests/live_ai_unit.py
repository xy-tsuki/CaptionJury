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
from core.live_ai import LiveAI, accept_fix, check_map, check_md, summary_md  # noqa: E402
live_ai.MT_GAP = 0  # 测试里不用隔开请求
live_ai.FIX_SEC, live_ai.FIX_WAIT = 8.0, 15.0  # 下面的修正用例按这两个数写的

# ---------- 修正是否采用 ----------
assert accept_fix("今日はジャンルの話です", "今日はジャーナルの話です")  # 专有名词改对
assert not accept_fix("今日はいい天気です。", "今日はいい天気です！")  # 只动标点不算
assert not accept_fix("嗯我们开始吧", "")
assert not accept_fix("这个实验结果不错", "总之今天的会议讨论了很多关于实验设计和数据分析的问题")  # 改太多
assert not accept_fix("日焼は大事", "认知症")  # 长度差太多
assert accept_fix("日焼は大事です", "認知症は大事です")

# ---------- 纪要（Markdown 大纲） ----------
MD = "# 组会\n\n## 实验结果 [01:05]\n- 准确率 92%\n  - 比上周高 3 个点\n\n## 决定\n- 下周交\n\n## 待办\n- 暂无"
assert check_md({"md": MD}) == MD
assert check_md({"md": "```markdown\n" + MD + "\n```"}) == MD  # 去掉代码块围栏
assert check_md({"md": "今天天气不错"}) is None and check_md({"items": []}) is None and check_md("x") is None
# 导图：至少两个分支，没有中心主题时补一个
MAP = "# 新模型\n- 效果\n  - 准确率 92%\n- 问题\n  - 显存不够"
assert check_map({"map": MAP}) == MAP
assert check_map({"map": "- 效果\n- 问题"}) == "# 导图\n- 效果\n- 问题"
assert check_map({"map": "# 只有中心\n- 一个分支"}) is None and check_map({"md": MD}) is None
assert summary_md({"md": MD}, "别的标题") == MD + "\n"  # 有一级标题就不改
assert summary_md({"md": "## 话题\n- 要点"}, "组会").startswith("# 组会\n\n## 话题")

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
            # 顺带改正的原文：リュガゴ 改成 龍が如く；「乱改」整句改成别的（应该不采用）
            src = {"乱改这一句": "完全不同的另一段话内容"}
            return {"items": [{"k": x["k"], "src": src.get(x["text"], x["text"].replace("リュガゴ", "龍が如く")),
                               "tr": x["text"] if x["text"] == "你好" else "译：" + x["text"]} for x in payload["lines"]]}, ""
        lines = payload["transcript"].splitlines()
        md = f"# 第{len(self.calls)}版\n## 话题 {lines[0][:7]}\n" + "\n".join(f"- {x[8:]}" for x in lines)
        # 第三次请求的导图不合格：应该沿用上一版
        bad = len(self.calls) == 3
        return {"md": md, "map": "乱写" if bad else f"# 中心{len(self.calls)}\n" + "\n".join(f"- {x[8:]}" for x in lines)}, ""


def parse_user(u):
    """把 live_ai.tr_user 拼的纯文本拆回来，便于断言。"""
    out, sec = {"terms": [], "before": [], "lines": []}, None
    for ln in u.splitlines():
        if ln.startswith("terms："):
            out["terms"] = ln[6:].split("、")
        elif ln in ("before：", "lines："):
            sec = ln[:-1]
        elif sec == "before":
            out["before"].append(ln)
        elif sec == "lines":
            k, _, text = ln.partition("|")
            out["lines"].append({"k": int(k), "text": text})
    return out


def fake_text(self, system, user):
    """FakeChat 的纯文本翻译：中文句子原样写回，其余加「译：」。"""
    p = parse_user(user)
    self.calls.append(("trf", p))
    if self.fail:
        self.fail -= 1
        raise ValueError("接口返回 500：服务忙")
    return "\n".join(f"{x['k']}|{x['text'] if x['text'] == '你好' else '译：' + x['text']}" for x in p["lines"])


FakeChat.text = fake_text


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

# AI 翻译：临时译文转写中就重翻（不会被限流，留到结束文字稿一直错位）
sess, ai, chat, mt = make({"tr": "zh", "tr_engine": "ai"})
sess.add(0, 3, "今日は天気がいい。", st="final")
sess.state["items"][0].update(tr="去散步吧", tr_tmp=True, tr_src=None, tr_lang="zh")
assert ai.step_tr() and sess.state["items"][0]["tr"].startswith("译：") and "tr_tmp" not in sess.state["items"][0]

# 结束时一批出错（比如超时）不让整条线退出：这批算试过一次，下一批照翻
sess, ai, chat, mt = make({"tr": "en"})
for n in range(live_ai.TR_MAX_END + 3):
    sess.add(n, n + 1, f"第{n}句", st="final")
real = mt.lines
mt.lines = lambda texts, tgt: (_ for _ in ()).throw(TimeoutError("timed out")) if len(texts) == live_ai.TR_MAX_END else real(texts, tgt)
assert ai.step_tr(ending=True) and sess.state["items"][0]["tr_try"] == 1 and sess.state["ai"]["error"]
assert ai.step_tr(ending=True) and sess.state["items"][0]["tr_try"] == 2  # 再试一遍，还不行就放弃这批
assert ai.step_tr(ending=True) and sess.state["items"][-1]["tr"] and not ai.step_tr(ending=True)  # 后面的照翻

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
assert chat.calls[0][1]["terms"] == ["ジャーナル"] and len(chat.calls[0][1]["before"]) == 2  # 前面只有两句
assert chat.calls[1][0] == "tr" and [x["k"] for x in chat.calls[1][1]["lines"]] == list(range(3, 9))  # 改正原文另发一次
assert ai.step_tr() and [x["k"] for x in chat.calls[2][1]["lines"]] == [1, 2] and chat.calls[2][0] == "trf"
assert all(x["tr"].startswith("译：") for x in sess.state["items"])
assert live_ai.tr_parse("1|甲\n2｜ 乙\n9|丙\n闲话", [1, 2]) == {1: "甲", 2: "乙"}
assert live_ai.tr_parse("只有一句没写编号", [5]) == {5: "只有一句没写编号"} and live_ai.tr_parse("", [5]) == {}

# AI 翻译顺带改正暂定段的原文：采用时原来的识别结果留在 asr；改动太大的不采用；定稿不在这里改（修正那条线管）
sess, ai, chat, mt = make({"tr": "zh", "tr_engine": "ai"})
sess.add(0, 3, "リュガゴって何シリーズまであるんだ", st="tent")
sess.add(3, 6, "乱改这一句", st="tent")
sess.add(6, 9, "リュガゴの話", st="final")
assert ai.step_tr()
a, b, c = sess.state["items"]
assert a["text"] == "龍が如くって何シリーズまであるんだ" and a["asr"] == "リュガゴって何シリーズまであるんだ" and a["ai"] == "fix", a
assert a["tr_src"] == a["text"] and not ai._need_tr(a)  # 改了原文不会再翻一遍
assert b["text"] == "乱改这一句" and "asr" not in b and c["text"] == "リュガゴの話" and "asr" not in c
assert len(chat.calls[0][1]["before"]) == 0 and live_ai.TR_BEFORE == 8


# 漏翻的句子下一轮重翻一次，还漏就放弃（不会每秒请求一次）
class Skip(FakeChat):
    def text(self, system, user):
        self.calls.append(("trf", user))
        return ""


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

# 纪要：第一次攒到 SUM_FIRST 秒就出（暂定段也算，不等定稿和修正），之后每 SUM_SEC 秒按整份文字稿重写，结束时写到最后
sess, ai, chat, mt = make({"summary": True, "fix": True})
sess.add(0, 15, "开场", st="tent")
assert not ai.step_sum()
sess.add(15, 31, "实验结果", st="tent")
assert ai.step_sum() and sess.state["summary"]["md"].startswith("# 第1版") and sess.state["srev"] == 1
assert sess.state["summary"]["upto"] == 31 and "- 实验结果" in sess.state["summary"]["md"]
assert sess.state["summary"]["map"].startswith("# 中心1") and "previous_map" not in chat.calls[-1][1]
assert chat.calls[-1][1]["transcript"] == "[00:00] 开场\n[00:15] 实验结果" and chat.calls[-1][1]["previous"] == ""
sess.add(31, 60, "讨论")
assert not ai.step_sum()
assert ai.step_sum(ending=True) and "- 开场" in sess.state["summary"]["md"] and "- 讨论" in sess.state["summary"]["md"]  # 整份重写

# 文字稿太长：只给最近一段，带上一版纪要
live_ai.SUM_CHARS, keep = 30, live_ai.SUM_CHARS
sess.add(60, 200, "很长的一段话" * 3)
assert ai.step_sum() and chat.calls[-1][1]["previous"].startswith("# 第2版")
assert chat.calls[-1][1]["transcript"].startswith("[01:00]") and "开场" not in chat.calls[-1][1]["transcript"]
assert chat.calls[-1][1]["previous_map"].startswith("# 中心2")  # 带上一版导图
assert sess.state["summary"]["md"].startswith("# 第3版") and sess.state["summary"]["map"].startswith("# 中心2")  # 导图不合格，沿用上一版
live_ai.SUM_CHARS = keep

# 纪要可以单独选接口
sess, ai, chat, mt = make({"summary": True, "engine": "llm", "sum_engine": "proof"})
assert ai.lane_conf("sum")["engine"] == "proof" and ai.lane_conf("fix")["engine"] == "llm"
ai.set_conf({"summary": True, "engine": "llm", "sum_engine": ""})
assert ai.lane_conf("sum")["engine"] == "llm"

# 接口出错：记下错误（写明是哪条线），这条线冷却，别的线照跑；之后恢复
sess, ai, chat, mt = make({"tr": "zh", "summary": True}, mt=FakeMT(fail=1))
sess.add(0, 40, "こんにちは")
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

# AI 翻译并行：第一句的请求卡住时，后说完的第二句照样翻出来；同一句不会重复请求；结束时等卡住的请求回来
class Stuck(FakeChat):
    def __init__(self):
        super().__init__()
        self.gate = threading.Event()

    def text(self, system, user):
        if "卡住的一句" in user.split("lines：")[-1]:  # 只看要翻的句子（before 里也会出现它）
            self.calls.append(("stuck", user))
            self.gate.wait(5)
        return super().text(system, user)


sess = FakeSession()
stuck = Stuck()
ai = LiveAI(sess, chat_factory=lambda c: stuck)
ai.set_conf({"tr": "zh", "tr_engine": "ai"})
sess.add(0, 3, "卡住的一句", st="tent")
ai.start()
time.sleep(0.3)
sess.add(3, 6, "第二句", st="tent")
ai.wakes["tr"].set()
for _ in range(60):
    if sess.state["items"][1].get("tr"):
        break
    time.sleep(0.05)
assert sess.state["items"][1]["tr"] == "译：第二句" and not sess.state["items"][0].get("tr")
assert sum(1 for k, p in stuck.calls if k == "stuck") == 1  # 卡住的那句没有重复请求
stuck.gate.set()
ai.finish(10)
assert sess.state["items"][0]["tr"] == "译：卡住的一句" and not ai.tr_flying

# 正在说的草稿也翻（说完的都翻完了才翻）：一句话说到一半译文就出来；同一版草稿只翻一次
sess, ai, chat, mt = make({"tr": "zh", "tr_engine": "ai"})
sess.add(0, 3, "前の一句", st="tent")
sess.state["draft"] = {"a": 3, "b": 5, "text": "途中の話"}
ai.start()
for _ in range(60):
    if sess.state["draft"].get("tr"):
        break
    time.sleep(0.05)
assert sess.state["draft"]["tr"] == "译：途中の話" and sess.state["items"][0]["tr"] == "译：前の一句", sess.state
time.sleep(0.5)
drafts = [p for k, p in chat.calls if k == "trf" and p["lines"][0]["text"] == "途中の話"]
assert len(drafts) == 1 and drafts[0]["before"][0].startswith("前の一句 =>"), chat.calls  # 前一句可能还在翻，译文可能是空的
ai.finish(10)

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

# ---------- 翻译接口（假的网络请求；客户端是 translate.Google / Baidu，MT 包一层） ----------
from core import translate  # noqa: E402


class FakeClient:
    def __init__(self, fn):
        self.fn, self.seen = fn, []

    def post(self, url, params=None, data=None):
        self.seen.append((params, data))
        code, body = self.fn(data)
        return translate._Resp(code, body.encode("utf-8"))


fc = FakeClient(lambda d: (200, json.dumps([[["你好\n", "こんにちは\n"], ["谢谢", "ありがとう"]]])))
assert live_ai.MT(translate.Google(client=fc)).lines(["こんにちは", "ありがとう"], "zh") == ["你好", "谢谢"]
assert fc.seen[0][0]["sl"] == "auto" and fc.seen[0][0]["tl"] == "zh-CN"  # 中日混说：源语言自动识别
fc = FakeClient(lambda d: (200, json.dumps([[["合在一起", d["q"]]]] if "\n" in d["q"] else [[["T" + d["q"], d["q"]]]])))
assert live_ai.MT(translate.Google(client=fc)).lines(["a", "b"], "en") == ["Ta", "Tb"]  # 行数对不上就一行行翻
assert [d["q"] for _, d in fc.seen] == ["a\nb", "a", "b"]
try:
    live_ai.MT(translate.Google(client=FakeClient(lambda d: (429, "")))).lines(["a"], "zh")
    raise AssertionError("应该报错")
except ValueError as e:
    assert "429" in str(e)
fc = FakeClient(lambda d: (200, json.dumps({"trans_result": [{"src": q, "dst": "D" + q} for q in d["q"].split("\n")]})))
bd = translate.Baidu("id", "sec", client=fc)
bd.GAP = 0
assert live_ai.MT(bd).lines(["x", "y"], "ja") == ["Dx", "Dy"] and fc.seen[0][1]["from"] == "auto"
bd = translate.Baidu("id", "sec", client=FakeClient(lambda d: (200, json.dumps({"trans_result": [{"dst": "只有一行"}]}))))
bd.GAP = 0
assert live_ai.MT(bd).lines(["x", "y"], "ja") == ["", ""]  # 百度行数对不上：这批当作没翻
bd = translate.Baidu("id", "sec", client=FakeClient(lambda d: (200, json.dumps({"error_code": "54004", "error_msg": "x"}))))
try:
    live_ai.MT(bd).lines(["x"], "zh")
    raise AssertionError("应该报错")
except ValueError as e:
    assert "额度" in str(e)
assert live_ai.FREE_LLM is translate.FREE_LLM

print("live_ai_unit: 全部通过")
