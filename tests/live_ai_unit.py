"""实时 AI 层（core/live_ai.py）的单元测试：假会话、假接口，不需要模型和网络。"""
import os
import sys
import tempfile
import threading
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import live_ai  # noqa: E402
from core.live_ai import LiveAI, accept_fix, check_summary, summary_md  # noqa: E402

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
assert md.startswith("# 组会") and "## 实验（01:05）" in md and "## 决定\n- 下周交" in md, md


# ---------- 假会话和假接口 ----------
class FakeSession:
    def __init__(self):
        self.state = {"items": [], "rev": 0, "elapsed": 0}
        self.terms = ["ジャーナル"]
        self.lock = threading.Lock()

    def bump(self):
        with self.lock:
            self.state["rev"] += 1

    def add(self, a, b, text, g=1):
        k = len(self.state["items"]) + 1
        self.state["items"].append({"i": k - 1, "k": k, "g": g, "a": a, "b": b, "text": text, "st": "final"})
        self.state["elapsed"] = b


class FakeChat:
    """按 system 提示词认出是哪一步，回固定的结果；fail 次数内抛错。"""

    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def ask(self, system, payload):
        kind = "fix" if "改错" in system else "tr" if "翻译" in system else "sum"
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
        topics = (payload["summary"] or {}).get("topics", []) + [{"title": f"话题{len(self.calls)}", "t": payload["new"][0]["t"], "points": ["要点"]}]
        return {"topics": topics, "decisions": [], "todos": ["写报告"]}, ""


def make(conf, fail=0):
    sess = FakeSession()
    chat = FakeChat(fail)
    ai = LiveAI(sess, chat_factory=lambda c: chat)
    ai.set_conf(conf)
    return sess, ai, chat


# 全关：什么都不做
sess, ai, chat = make({})
sess.add(0, 5, "大家好")
assert not ai.step(True) and not chat.calls

# 修正：攒够 FIX_SEC 秒才交；结束时剩下的也交
sess, ai, chat = make({"fix": True})
sess.add(0, 8, "今日はジャンルの話です")
assert not ai.step()  # 才 8 秒
sess.add(8, 16, "雑誌の話もします")
sess.add(16, 22, "以上です")
assert ai.step() and len(chat.calls) == 1
it = sess.state["items"][0]
assert it["text"] == "今日はジャーナルの話です" and it["asr"] == "今日はジャンルの話です" and it["ai"] == "fix", it
assert all(x["ai_ok"] for x in sess.state["items"]) and sess.state["ai"]["fixed"] == 1 and sess.state["rev"] == 1
assert chat.calls[0][1]["terms"] == ["ジャーナル"]
assert not ai.step()  # 都修正过了
sess.add(22, 25, "最後にジャンル")
assert not ai.step() and ai.step(ending=True)  # 结束时不够秒数也交
assert sess.state["items"][-1]["text"] == "最後にジャーナル"

# 第一遍写法交给修正对照
sess, ai, chat = make({"fix": True})
ai.p1[1] = "今日は日焼けの話"
sess.add(0, 21, "今日はジャンルの話")
ai.step()
assert chat.calls[0][1]["first_pass"] == ["今日は日焼けの話"], chat.calls[0][1]

# 翻译：有定稿就翻；本来就是目标语言的不重复显示；修正改了字的重翻
sess, ai, chat = make({"tr": "zh"})
sess.add(0, 3, "こんにちは")
sess.add(3, 6, "你好")
assert ai.step()
a, b = sess.state["items"]
assert a["tr"] == "译：こんにちは" and b["tr"] == "" and b["tr_src"] == "你好", (a, b)  # 第二句原样写回
assert not ai.step()
a["text"] = "こんばんは"  # 修正改了字
assert ai.step() and a["tr"] == "译：こんばんは"
ai.set_conf({"tr": "en"})  # 换目标语言全部重翻
assert ai.step() and len(chat.calls) == 3


# 漏翻的句子下一轮重翻一次，还漏就放弃（不会每秒请求一次）
class Skip(FakeChat):
    def ask(self, system, payload):
        self.calls.append(("tr", payload))
        return {"items": []}, ""


sess = FakeSession()
chat = Skip()
ai = LiveAI(sess, chat_factory=lambda c: chat)
ai.set_conf({"tr": "zh"})
sess.add(0, 3, "こんにちは")
assert ai.step() and ai.step() and not ai.step() and len(chat.calls) == 2
assert sess.state["items"][0]["tr"] == ""

# 修正和翻译都开：先修正再翻，翻的是改过的字
sess, ai, chat = make({"fix": True, "tr": "zh"})
sess.add(0, 21, "ジャンルの話")
sess.add(21, 23, "はい")
assert ai.step() and chat.calls[-1][0] == "fix"
assert ai.step() and chat.calls[-1][0] == "tr" and sess.state["items"][0]["tr"] == "译：ジャーナルの話"

# 摘要：第一次攒到 SUM_SEC/3 秒就出，之后每 SUM_SEC 秒增量更新，结束时更新到最后
sess, ai, chat = make({"summary": True})
sess.add(0, 20, "开场")
assert not ai.step()
sess.add(20, 40, "实验结果")
assert ai.step() and sess.state["summary"]["topics"][0]["title"] == "话题1" and sess.state["srev"] == 1
assert sess.state["summary"]["upto"] == 40 and sess.state["summary"]["todos"] == ["写报告"]
sess.add(40, 60, "讨论")
assert not ai.step()
assert ai.step(ending=True) and len(sess.state["summary"]["topics"]) == 2
assert chat.calls[-1][1]["summary"]["topics"][0]["title"] == "话题1"  # 带着上一版
assert [x["text"] for x in chat.calls[-1][1]["new"]] == ["讨论"]  # 只给新内容

# 开了修正时摘要等修正完的句子
sess, ai, chat = make({"summary": True, "fix": True})
sess.add(0, 35, "ジャンルの話")
assert ai.step() and chat.calls[-1][0] == "fix"
assert ai.step() and chat.calls[-1][0] == "sum" and chat.calls[-1][1]["new"][0]["text"] == "ジャーナルの話"

# 接口出错：记下错误，RETRY_AFTER 秒内不再请求，不抛出；之后恢复
sess, ai, chat = make({"tr": "zh"}, fail=1)
sess.add(0, 3, "こんにちは")
try:
    ai.step()
except ValueError:
    ai._fail(ValueError("接口返回 500：服务忙"))
assert "500" in sess.state["ai"]["error"]
assert not ai.step()  # 冷却中
ai.fail_at -= live_ai.RETRY_AFTER + 1
assert ai.step() and sess.state["ai"]["error"] == "" and sess.state["items"][0]["tr"]

# 线程：开着跑，结束时 finish 把剩下的做完
sess, ai, chat = make({"fix": True, "tr": "zh", "summary": True})
ai.start()
sess.add(0, 4, "ジャンル")
ai.finish(10)
x = sess.state["items"][0]
assert x["text"] == "ジャーナル" and x["tr"] == "译：ジャーナル" and sess.state["summary"], (x, sess.state)
assert not ai.thread.is_alive()

# 线程里出错不会让线程退出（没结束时），结束时出错直接收尾
sess, ai, chat = make({"tr": "zh"}, fail=5)
ai.start()
sess.add(0, 3, "こんにちは")
ai.finish(10)
assert not ai.thread.is_alive() and sess.state["ai"]["error"]

# 接口设置：缺密钥、Agent 方式时给出能看懂的原因
for c, cfg, want in [({"engine": "llm", "provider": "zhipu"}, {}, "智谱"),
                     ({"engine": "proof"}, {"proof_mode": "agent"}, "Agent"),
                     ({"engine": "proof"}, {"proof_mode": "api", "proof_provider": "deepseek"}, "密钥")]:
    try:
        live_ai.make_chat(cfg, live_ai.CONF | c)
        raise AssertionError("应该报错")
    except RuntimeError as e:
        assert want in str(e), e

print("live_ai_unit: 全部通过")
