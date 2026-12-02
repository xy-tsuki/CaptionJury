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

from core import deepseek, live_ai  # noqa: E402
from core.live_ai import LiveAI, accept_fix, check_map, check_md, check_names, summary_md  # noqa: E402
live_ai.MT_GAP = 0  # 测试里不用隔开请求
API, FREE = "api:a1", "free:zhipu"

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

# ---------- 旧设置换成新的：快的那层不用付费接口 ----------
cfg = {"apis": [{"id": "a1", "provider": "deepseek"}], "proof_engine": "agent",
       "live": {"ai": {"fix": True, "summary": True, "tr": "zh", "tr_engine": "ai", "engine": "llm", "provider": "siliconflow",
                       "sum_engine": "proof", "tr_ai": "proof"}}}
c = live_ai.conf(cfg)
assert (c["fast"], c["acc"], c["sum_eng"], c["fix"], c["tr"]) == ("free:siliconflow", API, API, True, "zh"), c
cfg["live"]["ai"] = {"tr": "zh", "tr_engine": "google", "engine": "proof", "fix": False}
assert (live_ai.conf(cfg)["fast"], live_ai.conf(cfg)["acc"]) == ("google", "")
assert live_ai.conf({})["fast"] == "google" and live_ai.conf({})["acc"] == ""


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
        if st == "tent":  # 测试里的暂定段默认都已定下来（进了悬浮窗），翻译线才会翻
            self.state["items"][-1]["ov"] = True
        self.state["elapsed"] = b


def parse_user(u):
    """把 tr_user / fin_user 拼的纯文本拆回来，便于断言。"""
    out, sec = {"terms": [], "before": [], "context": [], "first_pass": [], "recent": [], "other": [], "lines": []}, None
    for ln in u.splitlines():
        if ln.startswith("terms："):
            out["terms"] = ln[6:].split("、")
        elif ln in ("before：", "lines：", "context：", "first_pass：", "recent：", "other："):
            sec = ln[:-1]
        elif sec == "lines":
            k, _, text = ln.partition("|")
            out["lines"].append({"k": int(k), "text": text})
        elif sec:
            out[sec].append(ln)
    return out


def tr_of(text):
    return text if text == "你好" else "译：" + text


class FakeChat:
    """按提示词认出是哪一步，回固定的结果；fail 次数内抛错。"""

    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def _failing(self):
        if self.fail:
            self.fail -= 1
            raise ValueError("接口返回 500：服务忙")

    def ask(self, system, payload):
        kind = "fix" if "改错" in system else "sum"
        self.calls.append((kind, payload))
        self._failing()
        if kind == "fix":
            return {"items": [{"k": x["k"], "text": x["text"].replace("ジャンル", "ジャーナル"), "reason": "词库"} for x in payload["lines"]]
                    + [{"k": 999, "text": "不存在的句子"}]}, ""
        lines = payload["transcript"].splitlines()
        md = f"# 第{len(self.calls)}版\n## 话题 {lines[0][:7]}\n" + "\n".join(f"- {x[8:]}" for x in lines)
        bad = len(self.calls) == 3  # 第三次请求的导图不合格：应该沿用上一版
        return {"md": md, "map": "乱写" if bad else f"# 中心{len(self.calls)}\n" + "\n".join(f"- {x[8:]}" for x in lines),
                "names": {"バーク": "伯克"}}, ""

    def ask_text(self, system, user, stable=""):
        user = stable + "\n" + user if stable else user
        """定稿：改正原文（ジャンル→ジャーナル、リュガゴ→龍が如く；「乱改」整句改成别的，应该不采用），再翻译。"""
        p = parse_user(user)
        self.calls.append(("final", p, system))
        self._failing()
        fix = '"src"' in system
        out = []
        for x in p["lines"]:
            src = {"乱改这一句": "完全不同的另一段话内容"}.get(x["text"], x["text"].replace("ジャンル", "ジャーナル").replace("リュガゴ", "龍が如く"))
            it = {"k": x["k"], "tr": tr_of(src if fix else x["text"])}
            if fix:
                it["src"] = src
            if x["text"] != "漏掉的一句":
                out.append(it)
        if any("もしもし" in x["text"] for x in p["lines"]):  # 后文说明了「かけます」是打电话：回头改前面那句
            for r in p["recent"]:
                k, _, rest = r.partition("|")
                if "描けます" in rest:
                    out.append({"k": int(k), "src": "かけます", "tr": "我来打（电话）。"})
        return {"items": out}

    def text(self, system, user):
        p = parse_user(user)
        self.calls.append(("trf", p))
        self._failing()
        return "\n".join(f"{x['k']}|{tr_of(x['text'])}" for x in p["lines"])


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


def make(conf, fail=0, mt=None, chat=None):
    sess = FakeSession()
    chat = chat or FakeChat(fail)
    mt = mt or FakeMT()
    seen = []
    ai = LiveAI(sess, chat_factory=lambda eid: (seen.append(eid), chat)[1], mt_factory=lambda e: mt)
    ai.set_conf(conf)
    ai.seen = seen
    return sess, ai, chat, mt


# 全关：什么都不做
sess, ai, chat, mt = make({})
sess.add(0, 5, "大家好")
assert not ai.step(True) and not chat.calls and not mt.calls

# 只修正（不翻译）：下一句定下来了才改上一句（最新一句等 FIX_NEXT 秒）；还没定下来的不修正；结束时剩下的也交；没选 AI 时不修正
sess, ai, chat, mt = make({"fix": True})
sess.add(0, 21, "今日はジャンルの話です")
assert not ai.step(True) and not chat.calls  # 没选定稿用哪个 AI
live_ai.FIX_NEXT = 6.0
sess, ai, chat, mt = make({"fix": True, "acc": API})
sess.add(0, 5, "今日はジャンルの話です")
assert not ai.step_fix()  # 只有一句，还没有下文
sess.add(5, 9, "雑誌の話もします")
sess.add(9, 30, "还没定下来的不修正", st="tent")
sess.state["items"][-1]["ov"] = False
sess.state["elapsed"] = 30
assert ai.step_fix() and len(chat.calls) == 1 and [x["k"] for x in chat.calls[0][1]["lines"]] == [1, 2]
it = sess.state["items"][0]
assert it["text"] == "今日はジャーナルの話です" and it["asr"] == "今日はジャンルの話です" and it["ai"] == "fix", it
assert sess.state["ai"]["fixed"] == 1 and sess.state["rev"] == 1 and "ai_ok" not in sess.state["items"][2]
assert chat.calls[0][1]["terms"] == ["ジャーナル"] and ai.seen == [API]
assert not ai.step_fix()  # 都修正过了
sess.add(30, 33, "最後にジャンル")
assert not ai.step_fix() and ai.step_fix(ending=True)  # 最新一句等下一句；结束时直接交
live_ai.FIX_NEXT = 0.0  # 下面的用例不等下文
assert sess.state["items"][-1]["text"] == "最後にジャーナル" and "fix" in sess.state["ai"]["secs"]

# 定稿（修正 + 翻译一个请求）：改正原文、换上准的译文；改动太大的不采用；第一遍写法和上文都带上
sess, ai, chat, mt = make({"fix": True, "tr": "zh", "acc": API})
ai.p1[1] = "リュガゴって何"
sess.add(0, 4, "リュガゴって何シリーズまであるんだ")
sess.add(4, 9, "乱改这一句")
sess.state["items"][0].update(tr="按字数分来的", tr_tmp=True, tr_lang="zh")
sess.state["elapsed"] = 20  # 最新一句也等够了 FIX_NEXT 秒
assert ai.step_fix() and chat.calls[0][0] == "final" and not mt.calls
a, b = sess.state["items"]
assert a["text"] == "龍が如くって何シリーズまであるんだ" and a["asr"] == "リュガゴって何シリーズまであるんだ" and a["ai"] == "fix", a
assert a["tr"] == "译：龍が如くって何シリーズまであるんだ" and "tr_tmp" not in a and a["tr_by"] == "ai" and not ai._need_tr(a)
assert b["text"] == "乱改这一句" and "asr" not in b and b["ai_ok"]
p = chat.calls[0][1]
assert p["terms"] == ["ジャーナル"] and p["first_pass"] == ["リュガゴって何"] and p["context"] == []
# 下一批：上文是上一批定好的「原文 => 译文」，只往后加（前缀一样，能命中缓存）
sess.add(9, 20, "ジャンルの話")
assert ai.step_fix() and chat.calls[1][1]["context"] == ["龍が如くって何シリーズまであるんだ => 译：龍が如くって何シリーズまであるんだ",
                                                       "乱改这一句 => 译：完全不同的另一段话内容"][:1] + chat.calls[1][1]["context"][1:]
assert chat.calls[1][1]["context"][0].startswith("龍が如く") and len(chat.calls[1][1]["context"]) == 2
# 上文太长：去掉前面一大截，留最近一段
ai.ctx = [f"第{n}句" * 20 for n in range(100)]
ctx = ai._context()
assert ctx[-1] == ai.ctx[-1] and sum(len(t) + 1 for t in ctx) <= live_ai.CTX_KEEP and ai._context() == ctx

# 只翻译不修正：定稿请求不要 src，原文不改
sess, ai, chat, mt = make({"tr": "zh", "acc": API})
sess.add(0, 9, "ジャンルの話")
assert ai.step_fix() and '"src"' not in chat.calls[0][2]
assert sess.state["items"][0]["text"] == "ジャンルの話" and sess.state["items"][0]["tr"] == "译：ジャンルの話"

# 定稿漏回的句子：下次再要一次，还没有就算了（留着快的那层的译文）
sess, ai, chat, mt = make({"tr": "zh", "acc": API})
sess.add(0, 9, "漏掉的一句")
sess.state["items"][0].update(tr="MT:漏掉的一句", tr_lang="zh", tr_src="漏掉的一句")
assert ai.step_fix() and not sess.state["items"][0].get("ai_ok")
assert ai.step_fix() and sess.state["items"][0]["ai_ok"] and sess.state["items"][0]["tr"] == "MT:漏掉的一句"
assert not ai.step_fix()

# 快的那层（谷歌这类翻译接口）：暂定段一定下来（进悬浮窗）就翻，不等定稿；还在变长的不翻；本来就是目标语言的不重复显示
sess, ai, chat, mt = make({"tr": "zh"})
sess.add(0, 3, "こんにちは", st="tent")
sess.add(3, 6, "你好", st="tent")
sess.add(6, 8, "まだ話してる", st="tent")
sess.state["items"][2]["ov"] = False  # 还在变长
for x in sess.state["items"][:2]:
    x["ov"] = True
assert ai.step_tr() and not chat.calls and mt.calls == [["こんにちは", "你好"]]
assert not sess.state["items"][2].get("tr")
a, b, _ = sess.state["items"]
assert a["tr"] == "MT:こんにちは" and b["tr"] == "" and b["tr_src"] == "你好" and a["tr_by"] == "google", (a, b)
assert not ai.step_tr()
a["text"] = "こんばんは"  # 暂定段改了字：马上重翻
assert ai.step_tr() and a["tr"] == "MT:こんばんは" and mt.calls[-1] == ["こんばんは"]
ai.set_conf({"tr": "en"})  # 换目标语言全部重翻
assert ai.step_tr() and len(mt.calls[-1]) == 2

# 一样的原文不再请求
sess, ai, chat, mt = make({"tr": "zh"})
sess.add(0, 3, "はい", st="tent")
sess.state["items"][0]["ov"] = True
ai.step_tr()
sess.add(3, 6, "はい", st="tent")
sess.state["items"][1]["ov"] = True
assert ai.step_tr() and len(mt.calls) == 1 and sess.state["items"][1]["tr"] == "MT:はい"

# 没开定稿线：快的那层免费，定稿改了字转写中就重翻；开了定稿线就交给定稿线，快的那层不管
sess, ai, chat, mt = make({"tr": "zh"})
sess.add(0, 3, "ジャンルの話", st="final")
ai.step_tr()
x = sess.state["items"][0]
x["text"] = "ジャーナルの話"
assert ai.step_tr() and x["tr"] == "MT:ジャーナルの話"
sess, ai, chat, mt = make({"tr": "zh", "acc": API})
sess.add(0, 3, "ジャンルの話", st="final")
sess.state["items"][0].update(tr="临时", tr_tmp=True, tr_lang="zh", tr_src=None)
assert not ai.step_tr() and not mt.calls  # 定稿线会翻
# 快的那层是付费接口、没开定稿线：定稿的临时译文留到结束再补，省钱
sess, ai, chat, mt = make({"tr": "zh", "fast": API})
sess.add(0, 3, "ジャンルの話", st="final")
sess.state["items"][0].update(tr="临时", tr_tmp=True, tr_lang="zh", tr_src=None)
assert not ai.step_tr()
assert ai.step_tr(ending=True) and sess.state["items"][0]["tr"] == "译：ジャンルの話" and sess.state["items"][0]["tr_by"] == "ai"

# 悬浮窗字幕流优先：暂定段被第二遍换掉后还在字幕流里，照样先翻它
sess, ai, chat, mt = make({"tr": "zh"})
t = {"k": 50, "a": 9, "b": 12, "text": "最新のひとこと", "st": "tent"}
sess.state["cap"] = [t]
sess.add(0, 3, "古い定稿", st="final")
assert ai.step_tr() and mt.calls[0] == ["最新のひとこと"] and t["tr"]
assert ai.step_tr() and mt.calls[1] == ["古い定稿"]

# 第二遍换成定稿：暂定段的译文按字数分给定稿，标成临时
old = [{"text": "今日は天気がいい。散歩しよう", "tr": "今天天气好。去散步吧", "tr_lang": "zh"},
       {"text": "公園まで", "tr": "到公园", "tr_lang": "zh"}]
new = [{"text": "今日は天気がいい。"}, {"text": "散歩しよう、公園まで"}]
live_ai.carry_tr(old, new)
assert new[0]["tr"] == "今天天气好。" and new[1]["tr"] == "去散步吧到公园" and new[1]["tr_tmp"] and new[1]["tr_src"] is None, new
new = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
live_ai.carry_tr([{"text": "abc", "tr": "One. Two.", "tr_lang": "en"}], new)
assert [x["tr"] for x in new] == ["One.", "", "Two."], new

# 结束时一批出错（比如超时）不让整条线退出：这批算试过一次，下一批照翻
sess, ai, chat, mt = make({"tr": "en", "fast": API})
for n in range(live_ai.TR_MAX_END + 3):
    sess.add(n, n + 1, f"第{n}句", st="final")
real = chat.text
chat.text = lambda s, u: (_ for _ in ()).throw(TimeoutError("timed out")) if len(parse_user(u)["lines"]) == live_ai.TR_MAX_END else real(s, u)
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
sess.state["items"][0]["ov"] = True
ai.fail_at["tr"] -= 30
assert not ai.step_tr()  # 还要歇 60 秒
ai.fail_at["tr"] -= 31
assert ai.step_tr() and ai.backoff == 0 and sess.state["ai"]["error"] == ""

# 快的那层用 AI：一次最多 TR_MAX_AI 句，积压时先翻最新的；只带出现在这几句里的词库词；不再另发改原文的请求
sess, ai, chat, mt = make({"tr": "zh", "fast": FREE})
for n in range(live_ai.TR_MAX_AI + 2):
    sess.add(n, n + 1, f"第{n}句ジャーナル" if n == 7 else f"第{n}句", st="tent")
assert ai.step_tr() and [x["k"] for x in chat.calls[0][1]["lines"]] == list(range(3, 9)) and not mt.calls
assert chat.calls[0][1]["terms"] == ["ジャーナル"] and len(chat.calls[0][1]["before"]) == 2  # 前面只有两句
assert len(chat.calls) == 1 and ai.seen == [FREE]
assert ai.step_tr() and [x["k"] for x in chat.calls[1][1]["lines"]] == [1, 2]
assert all(x["tr"].startswith("译：") and x["tr_by"] == "llm" for x in sess.state["items"])
assert live_ai.tr_parse("1|甲\n2｜ 乙\n9|丙\n闲话", [1, 2]) == {1: "甲", 2: "乙"}
assert live_ai.tr_parse("只有一句没写编号", [5]) == {5: "只有一句没写编号"} and live_ai.tr_parse("", [5]) == {}


# 漏翻的句子下一轮重翻一次，还漏就放弃（不会每秒请求一次）
class Skip(FakeChat):
    def text(self, system, user):
        self.calls.append(("trf", user))
        return ""


sess, ai, chat, mt = make({"tr": "zh", "fast": API}, chat=Skip())
sess.add(0, 3, "こんにちは")
assert ai.step_tr() and ai.step_tr() and not ai.step_tr() and len(chat.calls) == 2
assert sess.state["items"][0]["tr"] == ""

# 纪要：第一次攒到 SUM_FIRST 秒就出（暂定段也算），之后每 SUM_SEC 秒按整份文字稿重写，结束时写到最后
sess, ai, chat, mt = make({"summary": True, "acc": API})
sess.add(0, 15, "开场", st="tent")
assert not ai.step_sum()
sess.add(15, 31, "实验结果", st="tent")
assert ai.step_sum() and sess.state["summary"]["md"].startswith("# 第1版") and sess.state["srev"] == 1
assert sess.state["summary"]["upto"] == 31 and "- 实验结果" in sess.state["summary"]["md"]
assert sess.state["summary"]["map"].startswith("# 中心1") and chat.calls[-1][1]["previous_map"] == ""
assert sess.state["summary"]["names"] == {"バーク": "伯克"} and chat.calls[-1][1]["names"] == {}
assert chat.calls[-1][1]["transcript"] == "[00:00] 开场\n[00:15] 实验结果" and chat.calls[-1][1]["previous"] == ""
assert list(chat.calls[-1][1])[:3] == ["info", "terms", "transcript"]  # 文字稿在上一版纪要前面：前缀一样，能命中缓存
sess.add(31, 60, "讨论")
assert not ai.step_sum()
assert check_names({"names": {" バーク ": "伯克", "x": 1, "": "空"}}) == {"バーク": "伯克"} and check_names({"names": []}) is None
assert ai.step_sum(ending=True) and "- 开场" in sess.state["summary"]["md"] and "- 讨论" in sess.state["summary"]["md"]  # 整份重写
assert chat.calls[-1][1]["previous_map"].startswith("# 中心1") and chat.calls[-1][1]["names"] == {"バーク": "伯克"}  # 导图和译名每次都给

# 文字稿太长：只给最近一段，带上一版纪要
live_ai.SUM_CHARS, keep = 30, live_ai.SUM_CHARS
sess.add(60, 200, "很长的一段话" * 3)
assert ai.step_sum() and chat.calls[-1][1]["previous"].startswith("# 第2版")
assert chat.calls[-1][1]["transcript"].startswith("[01:00]") and "开场" not in chat.calls[-1][1]["transcript"]
assert chat.calls[-1][1]["previous_map"].startswith("# 中心2")  # 带上一版导图
assert sess.state["summary"]["md"].startswith("# 第3版") and sess.state["summary"]["map"].startswith("# 中心2")  # 导图不合格，沿用上一版
live_ai.SUM_CHARS = keep

# 纪要只写新的：上一版除了最后一个话题都定稿，文字稿从最后一个话题开始给，AI 写的早期话题去掉、定稿的原样接回
class IncChat(FakeChat):
    def ask(self, system, payload, stable=""):
        self.calls.append(("sum", dict(payload)))
        if len(self.calls) == 1:
            return {"md": "# 甲\n\n## 开场 [00:00]\n- 寒暄\n\n## 实验 [00:20]\n- 结果一\n\n## 结论\n- 还没有"}, ""
        return {"md": "# 乙\n\n## 开场 [00:00]\n- 乱改\n\n## 实验 [00:20]\n- 结果一\n- 结果二\n\n## 讨论 [01:10]\n- 新话题\n\n## 结论\n- 有了"}, ""
ic = IncChat()
sess, ai, chat, mt = make({"summary": True, "acc": API}, chat=ic)
sess.add(0, 15, "你好")
sess.add(20, 40, "实验结果")
assert ai.step_sum()
sess.add(45, 60, "结果二")
sess.add(70, 120, "讨论一下")
assert ai.step_sum()
p2 = ic.calls[-1][1]
assert p2["frozen"] == "## 开场 [00:00]\n- 寒暄" and "开场" not in p2["previous"] and "## 实验 [00:20]" in p2["previous"], p2
assert p2["transcript"].startswith("[00:20] 实验结果") and "你好" not in p2["transcript"], p2["transcript"]
md = sess.state["summary"]["md"]
assert md.startswith("# 乙") and "- 寒暄" in md and "乱改" not in md and "- 结果二" in md and "## 讨论 [01:10]" in md and "- 有了" in md, md

# 文字稿凑满 SUM_BLOCK 行的部分作为不变的一段（stable）单独发，剩下的在 payload 的 transcript 里
class StableChat(FakeChat):
    def ask(self, system, payload, stable=""):
        self.stable = stable
        rest = payload["transcript"]
        payload = dict(payload, transcript=(stable.split("\n", 1)[1] + "\n" if stable else "") + rest)
        return FakeChat.ask(self, system, payload)
sc = StableChat()
sess, ai, chat, mt = make({"summary": True, "acc": API}, chat=sc)
for i in range(45):
    sess.add(i, i + 1, f"第{i}句")
assert ai.step_sum()
assert sc.stable.count("\n") == 40 and sc.stable.splitlines()[1] == "[00:00] 第0句", sc.stable
assert sc.calls[-1][1]["transcript"].splitlines()[-1] == "[00:44] 第44句"

# 文字稿超长时早期话题由程序保留：移出文字稿的话题定稿（最后一个可能没讲完，留给 AI），AI 重写的早期话题去掉
MD3 = "# 标题\n\n## 甲 [00:05]\n- a1\n- a2\n  - x\n- a3\n\n## 乙 [10:00]\n- b\n\n## 丙 [85:45]\n- c\n\n## 结论\n- z"
head, topics, tail = live_ai.md_parts(MD3)
assert head == "# 标题" and [t for t, _ in topics] == [5, 600, 5145] and tail == "## 结论\n- z"
fr, prev = live_ai.freeze(MD3, 700)
assert [t for t, _ in fr] == [5] and prev.startswith("# 标题\n\n## 乙 [10:00]") and "甲" not in prev and prev.endswith("- z")
assert live_ai.freeze(MD3, 3)[0] == [] and live_ai.freeze("", 700) == ([], "")
AI3 = "# 新标题\n\n## 甲 [00:05]\n- 重写\n\n## 乙 [10:00]\n- b2\n\n## 丁 [90:00]\n- d\n\n## 结论\n- z2"
out = live_ai.join_frozen(AI3, fr)
assert out.startswith("# 新标题\n\n## 甲 [00:05]\n- a1") and "重写" not in out and "- b2" in out and out.endswith("## 结论\n- z2")
assert "  - x" not in live_ai.join_frozen(AI3, fr, 80) and "- a1" in live_ai.join_frozen(AI3, fr, 80)  # 超长：定稿话题只留前两条要点
assert "- a1" not in live_ai.join_frozen(AI3, fr, 75) and "## 甲 [00:05]" in live_ai.join_frozen(AI3, fr, 75)  # 还超：只留标题
assert live_ai.join_frozen(AI3, []) == AI3


# 整条路径：文字稿超长时，上一版里移出文字稿的话题交给 AI 时放在 frozen，回来后原样接在 AI 写的话题前面
class Window(FakeChat):
    def ask(self, system, payload):
        self.calls.append(("sum", payload))
        if not payload["previous"]:
            md = "# 全场\n\n## 开头 [00:00]\n- 第一段\n\n## 中间 [01:00]\n- 第二段\n\n## 结论\n- 甲"
        else:
            md = "# 全场新\n\n## 中间 [01:00]\n- 第二段改\n\n## 后面 [03:20]\n- 第三段\n\n## 结论\n- 乙"
        return {"md": md, "map": "# 中心\n- a\n- b"}, ""


live_ai.SUM_CHARS, keep = 30, live_ai.SUM_CHARS
sess, ai, chat, mt = make({"summary": True, "acc": API}, chat=Window())
sess.add(0, 50, "第一段")
assert ai.step_sum()
sess.add(60, 190, "第二段")
sess.add(200, 400, "第三段很长" * 3)
assert ai.step_sum() and chat.calls[-1][1]["frozen"] == "## 开头 [00:00]\n- 第一段"
assert "开头" not in chat.calls[-1][1]["previous"] and "## 中间 [01:00]" in chat.calls[-1][1]["previous"]
md = sess.state["summary"]["md"]
assert md.startswith("# 全场新\n\n## 开头 [00:00]\n- 第一段\n\n## 中间 [01:00]\n- 第二段改") and md.endswith("## 结论\n- 乙"), md
live_ai.SUM_CHARS = keep

# 纪要被截断（带思考的模型思考也算输出）：不原样重发，要求压缩字数再要一次；第二次也截断就报错，保留上一版
class Long(FakeChat):
    def __init__(self, cut):
        super().__init__()
        self.cut = cut

    def ask(self, system, payload):
        if self.cut:
            self.cut -= 1
            self.calls.append(("sum", dict(payload)))
            raise deepseek.Truncated("DeepSeek 的输出被截断")
        return super().ask(system, payload)


sess, ai, chat, mt = make({"summary": True, "acc": API}, chat=Long(1))
sess.add(0, 40, "开场")
assert ai.step_sum() and sess.state["summary"]["md"] and len(chat.calls) == 2
assert "limit" not in chat.calls[0][1] and str(live_ai.SUM_TIGHT) in chat.calls[1][1]["limit"]
sess, ai, chat, mt = make({"summary": True, "acc": API}, chat=Long(2))
sess.add(0, 40, "开场")
try:
    ai.step_sum()
    raise AssertionError("两次都截断应该报错")
except deepseek.Truncated:
    pass
assert sess.state["summary"] is None and len(chat.calls) == 2
n = []
try:
    deepseek._retry(lambda: n.append(1) or (_ for _ in ()).throw(deepseek.Truncated("截断")))
except deepseek.Truncated:
    pass
assert n == [1]  # 截断不重试
assert "{budget}" not in live_ai.SUM_SYS.format(lang="中文", budget=2500) and "2500 字" in live_ai.SUM_SYS.format(lang="中文", budget=2500)

# 各用途用哪个服务：纪要可以单独选，空的跟定稿，再空跟快的那层（快的那层是翻译接口时没有）
sess, ai, chat, mt = make({"summary": True, "fast": "google", "acc": FREE, "sum_eng": API})
assert (ai.eid("tr"), ai.eid("draft"), ai.eid("final"), ai.eid("sum")) == ("google", "google", FREE, API)
ai.set_conf({"summary": True, "fast": "google", "acc": FREE})
assert ai.eid("sum") == FREE
ai.set_conf({"summary": True, "fast": "google"})
assert ai.eid("sum") == ""
ai.set_conf({"summary": True, "fast": API})
assert ai.eid("sum") == API

# 接口出错：记下错误（写明是哪条线），这条线冷却，别的线照跑；之后恢复
sess, ai, chat, mt = make({"tr": "zh", "summary": True, "acc": API}, mt=FakeMT(fail=1))
sess.add(0, 40, "こんにちは", st="tent")
try:
    ai.step_tr()
except ValueError as e:
    ai._fail("tr", e)
assert sess.state["ai"]["error"].startswith("翻译：") and "谷歌" in sess.state["ai"]["error"]
assert not ai.step_tr()  # 冷却中
assert ai.step_sum()  # 纪要不受影响
ai.fail_at["tr"] -= live_ai.RETRY_AFTER["tr"] + 1
assert ai.step_tr() and sess.state["ai"]["error"] == "" and sess.state["items"][0]["tr"]

# 线程：三条线各跑各的，结束时 finish 把剩下的做完（定稿线修正、翻译，纪要写到最后）
sess, ai, chat, mt = make({"fix": True, "tr": "zh", "summary": True, "acc": API})
ai.start()
sess.add(0, 4, "ジャンル")
ai.finish(10)
x = sess.state["items"][0]
assert x["text"] == "ジャーナル" and x["tr"] == "译：ジャーナル" and sess.state["summary"], (x, sess.state)
assert len(ai.threads) == 3 and not any(t.is_alive() for t in ai.threads)


# 用量：每个请求按用途记下来，界面状态里有合计
class Metered(FakeChat):
    def text(self, system, user):
        out = super().text(system, user)
        self.meter.add("deepseek", "deepseek-flash", self.purpose, {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 600, "completion_tokens": 20})
        return out


sess, ai, chat, mt = make({"tr": "zh", "fast": API}, chat=Metered())
sess.add(0, 3, "こんにちは", st="tent")
assert ai.step_tr()
u = sess.state["ai"]["usage"]
assert u["in"] == 1000 and u["hit"] == 600 and u["yuan"] > 0 and ai.meter.summary()["rows"][0]["purpose"] == "tr"


# 纪要慢不挡翻译：纪要请求卡住时，翻译照样出
class Slow(FakeChat):
    def __init__(self):
        super().__init__()
        self.gate = threading.Event()

    def ask(self, system, payload):
        if "纪要" in system:
            self.gate.wait(5)
        return super().ask(system, payload)


slow = Slow()
live_ai.FIX_NEXT = 99.0  # 这里只看翻译线不被纪要挡住，定稿线先不动
sess, ai, chat, mt = make({"tr": "zh", "summary": True, "acc": API}, chat=slow)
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


stuck = Stuck()
sess, ai, chat, mt = make({"tr": "zh", "fast": API}, chat=stuck)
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
assert sum(1 for c in stuck.calls if c[0] == "stuck") == 1  # 卡住的那句没有重复请求
stuck.gate.set()
ai.finish(10)
assert sess.state["items"][0]["tr"] == "译：卡住的一句" and not ai.tr_flying

# 正在说的草稿不翻：译文只给定下来的句子，翻一次（2026-12-02 用户选的）
for fast in (FREE, "google", API):
    sess, ai, chat, mt = make({"tr": "zh", "fast": fast})
    sess.state["draft"] = {"a": 3, "b": 5, "text": "途中の話"}
    ai.threaded = True
    assert not ai.step_tr() and not chat.calls and not mt.calls and "tr" not in sess.state["draft"]

# 线程里出错不会让线程退出（没结束时），结束时出错直接收尾
sess, ai, chat, mt = make({"tr": "zh", "fast": API}, fail=5)
ai.start()
sess.add(0, 3, "こんにちは")
ai.finish(10)
assert not any(t.is_alive() for t in ai.threads) and sess.state["ai"]["error"]

# 接口设置：没选、缺密钥时给出能看懂的原因
for eid, cfg, want in [("", {}, "还没有选"), (FREE, {}, "智谱"),
                       (API, {"apis": [{"id": "a1", "provider": "deepseek", "url": "https://api.deepseek.com", "model": "x"}]}, "密钥"),
                       ("api:zz", {"apis": []}, "不存在")]:
    try:
        live_ai.make_chat(cfg, eid)
        raise AssertionError("应该报错")
    except RuntimeError as e:
        assert want in str(e), e
for eid, want in (("baidu", "百度"), ("microsoft", "微软")):
    try:
        live_ai.make_mt(eid)
        raise AssertionError("应该报错")
    except RuntimeError as e:
        assert want in str(e)

# ---------- 翻译接口（假的网络请求；客户端是 translate.Google / Baidu / Microsoft，MT 包一层） ----------
from core import translate  # noqa: E402


class FakeClient:
    def __init__(self, fn):
        self.fn, self.seen = fn, []

    def post(self, url, params=None, data=None, headers=None, json=None):
        self.seen.append((params, data if json is None else json, headers))
        code, body = self.fn(data if json is None else json)
        return translate._Resp(code, body.encode("utf-8"))


fc = FakeClient(lambda d: (200, json.dumps([[["你好\n", "こんにちは\n"], ["谢谢", "ありがとう"]]])))
assert live_ai.MT(translate.Google(client=fc)).lines(["こんにちは", "ありがとう"], "zh") == ["你好", "谢谢"]
assert fc.seen[0][0]["sl"] == "auto" and fc.seen[0][0]["tl"] == "zh-CN"  # 中日混说：源语言自动识别
fc = FakeClient(lambda d: (200, json.dumps([[["合在一起", d["q"]]]] if "\n" in d["q"] else [[["T" + d["q"], d["q"]]]])))
assert live_ai.MT(translate.Google(client=fc)).lines(["a", "b"], "en") == ["Ta", "Tb"]  # 行数对不上就一行行翻
assert [d["q"] for _, d, _ in fc.seen] == ["a\nb", "a", "b"]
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
# 微软：按句子数组发，按顺序回来；源语言自动识别时不带 from；密钥和区域放在请求头
fc = FakeClient(lambda d: (200, json.dumps([{"translations": [{"text": "T" + x["Text"], "to": "zh-Hans"}]} for x in d])))
ms = translate.Microsoft("k", "eastasia", client=fc)
assert live_ai.MT(ms).lines(["a", "b\nc"], "zh") == ["Ta", "Tb\nc"]
params, body, headers = fc.seen[0]
assert params["to"] == "zh-Hans" and "from" not in params and body == [{"Text": "a"}, {"Text": "b\nc"}]
assert headers["Ocp-Apim-Subscription-Key"] == "k" and headers["Ocp-Apim-Subscription-Region"] == "eastasia"
try:
    translate.Microsoft("k", client=FakeClient(lambda d: (401, ""))).lines(["a"], "auto", "zh")
    raise AssertionError("应该报错")
except ValueError as e:
    assert "密钥" in str(e)
assert live_ai.FREE_LLM is translate.FREE_LLM

# 回复里的编号写成字符串也认（qwen-flash）
assert live_ai.key_of({"k": "3"}) == 3 and live_ai.key_of({"k": 3}) == 3 and live_ai.key_of({"k": "x"}) is None and live_ai.key_of("3") is None

print("live_ai_unit: 全部通过")

# 背景信息：放在定稿、即时译文输入的最前面（不变，能命中缓存），空的时候不写
u = live_ai.fin_user(["湊あくあ"], [], [], [{"k": 1, "text": "こんにちは"}], "湊あくあ的直播，标题：雑談")
assert u.splitlines()[0] == "info：湊あくあ的直播，标题：雑談", u
assert live_ai.fin_user([], [], [], [{"k": 1, "text": "a"}]).splitlines()[0] == "context："
assert live_ai.tr_user([], [], [{"k": 1, "text": "a"}], "会议").splitlines()[0] == "info：会议"
# 上文凑满 CTX_BLOCK 句才并进不变的部分，剩下的接在变的部分开头；拼起来和 fin_user 一样
ctx = [f"句{i}" for i in range(11)]
st, var = live_ai.fin_parts(["a"], ctx, [], [{"k": 1, "text": "x"}], "会议")
assert st.splitlines() == ["info：会议", "terms：a", "context："] + ctx[:8], st
assert var.splitlines()[:3] == ctx[8:], var
assert st + "\n" + var == live_ai.fin_user(["a"], ctx, [], [{"k": 1, "text": "x"}], "会议")
assert parse_user(st + "\n" + var)["context"] == ctx
print("背景信息 ok")

live_ai.FIX_NEXT = 6.0
# 回头改：后文（もしもし）说明了前面的「描けます」是打电话，AI 给出前面那句的编号就改前面那句
sess, ai, chat, mt = make({"fix": True, "tr": "zh", "acc": API})
sess.add(0, 3, "描けます")
sess.state["elapsed"] = 20
assert ai.step_fix() and sess.state["items"][0]["text"] == "描けます"
sess.add(3, 6, "もしもし")
sess.state["elapsed"] = 30
assert ai.step_fix()
p = chat.calls[-1][1]
assert p["recent"] == ["1|描けます => 译：描けます"], p
a = sess.state["items"][0]
assert a["text"] == "かけます" and a["asr"] == "描けます" and a["tr"] == "我来打（电话）。" and a["ai_re"], a
old = sess.add(100, 103, "ずっと後の話") or sess.state["items"][-1]
sess.state["elapsed"] = 200
assert ai.step_fix() and chat.calls[-1][1]["recent"] == [], chat.calls[-1][1]["recent"]  # 太早的不再附上
print("回头改 ok")

# 本机对照：本机 Qwen 的写法按组给（和云端写法一样的不给）；还在等本机对照的句子先不交，最多等 REF_WAIT 秒
live_ai.FIX_NEXT = 0.0
sess, ai, chat, mt = make({"fix": True, "tr": "zh", "acc": API})
sess.add(0, 3, "勝手にめあがピアしてきて", g=1)
sess.add(3, 5, "嬉しいんだけど", g=2)
sess.ref_pending = {2}
sess.state["elapsed"] = 6
ai.alt = {1: "勝手にめあがペアしてきて"}
assert ai.step_fix()
p = chat.calls[-1][1]
assert p["other"] == ["1|勝手にめあがペアしてきて"] and [x["k"] for x in p["lines"]] == [1], p
sess.state["elapsed"] = 20  # 等太久了：没有本机写法也交
assert ai.step_fix() and [x["k"] for x in chat.calls[-1][1]["lines"]] == [2] and chat.calls[-1][1]["other"] == []
ai.alt[3] = "同じ"
sess.add(20, 22, "同じ", g=3)
sess.ref_pending = set()
sess.state["elapsed"] = 40
assert ai.step_fix() and chat.calls[-1][1]["other"] == []  # 两份一样：不给
print("本机对照 ok")
