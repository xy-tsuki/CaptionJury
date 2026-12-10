"""接口列表（core/engines.py）和用量统计（core/usage.py）的单元测试。不需要模型和网络。"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["CAPTIONJURY_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core import engines, platform, store, translate, usage  # noqa: E402

platform.memory_secrets()  # Mac 上不碰真的钥匙串（Windows 照旧用 DPAPI 文件）

# 旧设置（只有一个接口、复制给 Agent）读进来：变成接口列表的第一个，校对仍是 Agent
store.CONFIG.write_text(json.dumps({"proof_mode": "agent", "proof_provider": "moonshot", "proof_url": "https://api.moonshot.cn/v1",
                                    "proof_model": "kimi-k2"}), encoding="utf-8")
c = store.load_config()
assert c["apis"] == [{"id": "a1", "name": "", "provider": "moonshot", "url": "https://api.moonshot.cn/v1", "model": "kimi-k2"}], c["apis"]
assert c["proof_engine"] == "agent" and c["proof_mode"] == "agent"

# 旧版的自定义地址接口：密钥原来在 keys\custom.key，升级后复制成 a1 的（Codex 审查 P2）
(store.HOME / "keys").mkdir(parents=True, exist_ok=True)
if platform.IS_WIN:
    (store.HOME / "keys" / "custom.key").write_bytes(b"blob")
else:  # Mac：密钥在钥匙串里（测试换成内存），文件里只有占位
    platform.save_secret(store.HOME / "keys" / "custom.key", "blob")
store.CONFIG.write_text(json.dumps({"proof_mode": "api", "proof_provider": "custom", "proof_url": "https://llm.example.com/v1",
                                    "proof_model": "m"}), encoding="utf-8")
c = store.load_config()
assert c["apis"][0]["provider"] == "custom" and c["proof_key"] == "customa1", c
assert store.has_key()
assert (store.HOME / "keys" / "customa1.key").read_bytes() == b"blob" if platform.IS_WIN else store.get_key() == "blob"
store.CONFIG.write_text(json.dumps({"proof_mode": "agent", "proof_provider": "moonshot", "proof_url": "https://api.moonshot.cn/v1",
                                    "proof_model": "kimi-k2"}), encoding="utf-8")

# 按旧字段改（老代码、测试还这么写）：转成改 proof_engine 和接口
store.save_config({"proof_mode": "api"})
c = store.load_config()
assert c["proof_engine"] == "api:a1" and c["proof_mode"] == "api" and c["proof_provider"] == "moonshot"
store.save_config({"proof_model": "kimi-latest"})
assert store.load_config()["apis"][0]["model"] == "kimi-latest"

# 再加一个 Gemini：选它做校对，旧字段跟着变；密钥按服务商存
apis = store.load_config()["apis"] + [{"id": "g1", "name": "强", "provider": "gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai",
                                       "model": "gemini-3-pro"}]
store.save_config({"apis": apis, "proof_engine": "api:g1"})
c = store.load_config()
assert (c["proof_provider"], c["proof_model"], c["proof_key"]) == ("gemini", "gemini-3-pro", "gemini")
store.set_key("k-gemini", "gemini")
assert store.get_key() == "k-gemini"  # 不写服务商时取校对正用着的
ids = [x["id"] for x in engines.choices(c, mt=True, agent=True)]
assert ids == ["api:a1", "api:g1", "free:siliconflow", "free:zhipu", "google", "microsoft", "baidu", "agent"], ids
assert engines.label(c, "api:g1") == "强 · gemini-3-pro"
assert engines.has_key(c, "api:g1") and not engines.has_key(c, "api:a1") and engines.has_key(c, "google")
assert engines.chat_cfg(c, "free:zhipu")["proof_model"] == translate.FREE_LLM["zhipu"]
# 删掉校对正用着的接口：退回第一个
store.save_config({"apis": [a for a in apis if a["id"] != "g1"]})
assert store.load_config()["proof_engine"] == "api:a1"
assert engines.guess_provider("https://api.deepseek.com/v1") == "deepseek"
assert engines.guess_provider("http://localhost:11434/v1") == "custom"

# 用量：DeepSeek 的缓存字段、OpenAI 的缓存字段；价格按 deepseek 估，免费模型 0 元，不认识的不估
m = usage.Meter()
m.add("deepseek", "deepseek-flash", "proof", {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 800, "completion_tokens": 100})
m.add("deepseek", "deepseek-flash", "proof", {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 0, "completion_tokens": 100})
m.add("zhipu", "glm-4-flash-250414", "tr", {"prompt_tokens": 500, "completion_tokens": 50})
m.add("gemini", "gemini-3-pro", "proof", {"prompt_tokens": 10, "prompt_tokens_details": {"cached_tokens": 4}, "completion_tokens": 1})
s = m.summary()
row = next(r for r in s["rows"] if r["provider"] == "deepseek")
assert (row["calls"], row["in"], row["hit"], row["out"]) == (2, 2000, 800, 200)
p = usage.price("deepseek", "deepseek-flash")
assert abs(row["yuan"] - round((1200 * p[0] + 800 * p[1] + 200 * p[2]) / 1e6, 4)) < 1e-9
assert next(r for r in s["rows"] if r["provider"] == "zhipu")["yuan"] == 0
gem = next(r for r in s["rows"] if r["provider"] == "gemini")
assert gem["hit"] == 4 and gem["yuan"] is None and s["total"]["unknown"]
both = usage.merge(s, s)
assert both["total"]["calls"] == 2 * s["total"]["calls"]
# 接着上次的记
m2 = usage.Meter(s)
assert m2.summary()["total"]["in"] == s["total"]["in"]
# Gemini 兼容接口的思考只算在 total_tokens 里，补进输出
assert usage.parse({"prompt_tokens": 230, "completion_tokens": 10, "total_tokens": 573}) == (230, 0, 343)
assert usage.parse({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}) == (10, 0, 5)
assert usage.price("openai", "gpt-6-luna")[2] == 0.5 * usage.USD
# 模型名留空时用默认模型
assert engines.model_of({"provider": "openai", "model": ""}) == "gpt-6-luna"
assert engines.find({"apis": [{"id": "x", "provider": "qwen", "model": ""}]}, "api:x")["model"] == "qwen-flash"
assert engines.find({"apis": [{"id": "x", "provider": "openai", "model": "gpt-6.2-sol"}]}, "api:x")["model"] == "gpt-6.2-sol"
print("engines_unit: 全部通过")

# 接口的思考档位：进 find 和 chat_cfg，名字里带上（没起名字时）
cfg = {"apis": [{"id": "t1", "provider": "openai", "url": "", "model": "gpt-6-luna", "think": "medium"}]}
f = engines.find(cfg, "api:t1")
assert f["think"] == "medium" and f["label"].endswith("中等（medium）"), f
assert engines.chat_cfg(cfg, "api:t1")["proof_think"] == "medium"
assert engines.find({"apis": [{"id": "t2", "provider": "openai", "think": "乱写"}]}, "api:t2")["think"] == ""
print("思考档位 ok")
