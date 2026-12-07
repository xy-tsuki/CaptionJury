"""校对页的翻译接口（app.Api）：后台翻译、Agent 粘贴、翻译期间用户改了原文、改译文、导出选项。

用临时数据目录和假的翻译接口，不用网络、模型和真实密钥。
"""
import os
import sys
import tempfile
import time

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp(prefix="cj_tr_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
import app
from core import store, translate


def seg(i, text, a, lang="ja", **kw):
    return dict({"id": i, "a": a, "b": a + 2, "lang": lang, "qwen": text, "text": text, "status": "ok"}, **kw)


def new_job():
    jid, d = store.new_job_dir()
    job = {"id": jid, "name": "テスト.mp4", "source": str(d / "テスト.mp4"), "created": 0, "lang": "ja", "line_max": "full",
           "split": "full", "segments": [seg(1, "こんにちは。", 0), seg(2, "ありがとう。", 2), seg(3, "这是中文。", 4, "zh")]}
    store.save_job(job)
    return jid


class Slow:
    """假的谷歌翻译：每次调用前等一下，好在翻译期间改任务。"""
    by, chunk = "google", 1000
    table = {"こんにちは。": "你好。", "ありがとう。": "谢谢。"}

    def __init__(self, client=None):
        self.client = Fake()

    def lines(self, texts, src, tgt):
        time.sleep(0.3)
        return [self.table.get(t, t) for t in texts]


class Fake:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def wait(api):
    for _ in range(100):
        if not api.translate_status()["running"]:
            return api.translate_status()
        time.sleep(0.05)
    raise AssertionError("翻译没有结束")


app.translate.Google = Slow
api = app.Api()
jid = new_job()
store.save_config({"tr_engine": "google"})
assert api.translate_start(jid, "en").get("error")
assert api.translate_start(jid, "zh") == {}
assert api.translate_start(jid, "zh").get("error")  # 正在翻
time.sleep(0.1)
api.update_text(jid, 2, "どうもありがとう。")  # 翻译期间改了第 2 条的原文
st = wait(api)
assert st["error"] is None and st["result"]["keep"] == 1, st
j = api.job(jid)
s1, s2, s3 = j["segments"]
assert s1["tr"] == "你好。" and s1["tr_by"] == "google" and s1["tr_st"] == "ok"
assert "tr" not in s2 and s2["text"] == "どうもありがとう。"  # 原文变了：这次的译文不写进去，用户的修改也没被盖掉
assert s3["tr_st"] == "keep" and j["tr_lang"] == "zh" and j["tr_target"] == "zh"

# 改了已翻好的原文：需要重翻；只重翻这些
api.update_text(jid, 1, "こんばんは。")
assert api.cuts(jid)["stale"] == [1]
assert api.job(jid)["segments"][0]["tr_stale"]
Slow.table["こんばんは。"] = "晚上好。"
Slow.table["どうもありがとう。"] = "非常感谢。"
assert api.translate_start(jid, "zh", "stale") == {}
wait(api)
j = api.job(jid)
assert j["segments"][0]["tr"] == "晚上好。" and "tr" not in j["segments"][1]
assert api.translate_start(jid, "zh") == {}  # 没翻过的
wait(api)
assert api.job(jid)["segments"][1]["tr"] == "非常感谢。"
assert api.translate_start(jid, "zh", "stale").get("error") == "没有需要翻译的句子"

# 用户改译文
out = api.set_translation(jid, 2, " 多谢。 ")
assert out[0]["tr"] == "多谢。" and out[0]["tr_st"] == "user"

# 翻译期间用户改了译文：写回时不盖掉（Codex 审查 P2）
assert api.translate_start(jid, "zh", "all") == {}
time.sleep(0.1)
api.set_translation(jid, 2, "手改的。")
st = wait(api)
assert st["error"] is None, st
assert api.job(jid)["segments"][1]["tr"] == "手改的。"

# 取消
assert api.translate_start(jid, "zh", "all") == {}
api.translate_cancel()
st = wait(api)
assert st["result"] == {"stopped": True}, st

# 导出选项
api.set_tr_options(jid, {"tr_export": "both", "tr_top": "tr", "tr_size": 999, "tr_color": "#112233", "bad": 1})
j = store.load_job(jid)
assert (j["tr_export"], j["tr_top"], j["tr_size"], j["tr_color"]) == ("both", "tr", 120, "#112233") and "bad" not in j
api.set_tr_options(jid, {"tr_color": "red", "tr_export": "x"})
j = store.load_job(jid)
assert j["tr_color"] == "#112233" and j["tr_export"] == "both"

# Agent 方式：等用户粘贴，格式不对直接告诉用户
store.save_config({"tr_engine": "proof", "proof_mode": "agent"})
jid2 = new_job()
assert api.translate_start(jid2, "zh") == {}
for _ in range(100):
    p = api.translate_prompt()
    if p:
        break
    time.sleep(0.05)
assert p and "こんにちは。" in p["prompt"] and '"target": "中文"' in p["prompt"]
assert api.translate_submit("不是 JSON").get("error")
assert "items" in api.translate_submit('{"x": 1}')["error"]
assert "src" in api.translate_submit('{"items":[{"id":1,"text":"你好。"}]}')["error"]  # 没抄原文：没法核对编号
assert api.translate_submit('```json\n{"items":[{"id":1,"src":"こんにちは。","text":"你好。"},{"id":2,"src":"ありがとう","text":"谢谢。","uncertain":true,"reason":"拿不准"}]}\n```') == {}
st = wait(api)
assert st["error"] is None, st
segs = api.job(jid2)["segments"]
assert segs[0]["tr"] == "你好。" and segs[0]["tr_by"] == "agent"
assert segs[1]["tr_st"] == "ask" and segs[1]["tr_why"] == "拿不准"
assert (store.JOBS / jid2 / "ai_translate.json").is_file()
# 同样的句子再翻（只翻一句）：按句沿用上次的结果，不用再粘贴
assert api.translate_start(jid2, "zh", "new", [2]) == {}
st = wait(api)
assert st["error"] is None and api.translate_prompt() is None
assert api.job(jid2)["segments"][1]["tr"] == "谢谢。"
# 「全部重新翻译」不沿用：要重新粘贴
assert api.translate_start(jid2, "zh", "all") == {}
for _ in range(100):
    p = api.translate_prompt()
    if p:
        break
    time.sleep(0.05)
assert p
api.translate_cancel()
assert wait(api)["result"] == {"stopped": True}

# 百度翻译没有密钥时直接提示
store.save_config({"tr_engine": "baidu"})
assert "百度" in api.translate_start(jid2, "zh", "all")["error"]

# 免费大模型：接口设置换成选的那家，模型留空用默认；没有密钥时直接提示
c = app.llm_cfg({"proof_provider": "deepseek", "proof_mode": "agent", "tr_llm_provider": "zhipu", "tr_llm_model": ""})
assert c["proof_mode"] == "api" and c["proof_provider"] == "zhipu" and c["proof_model"] == translate.FREE_LLM["zhipu"]
assert "bigmodel" in c["proof_url"]
assert app.llm_cfg({"tr_llm_provider": "不存在", "tr_llm_model": "x"})["proof_provider"] == "siliconflow"
store.save_config({"tr_engine": "llm", "tr_llm_provider": "zhipu"})
store.delete_key("zhipu")
assert api.translate_start(jid2, "zh", "all").get("error")
print("translate_app_unit ok")
