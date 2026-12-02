"""用哪个 AI / 翻译服务：设置里加的几个服务商接口、免费大模型、免费翻译接口，统一用一个编号表示。

编号：
- "api:<id>"   设置页「API 接口」里加的服务商接口（cfg["apis"]，可以加好几个，比如 DeepSeek 和 Gemini 各一个）
- "free:<p>"   免费大模型（translate.FREE_LLM：硅基流动 GLM-4-9B、智谱 glm-4-flash），密钥按服务商存
- "agent"      复制给 Agent（只有文件转写的校对和校对页翻译能用，实时等不及）
- "google" / "microsoft" / "baidu"  免费翻译接口（只能翻译）

校对 AI 用哪个记在 cfg["proof_engine"]。store.load_config 读设置时按它把 proof_mode / proof_provider / proof_url /
proof_model / proof_key 填好，所以流水线、翻译这些按旧字段写的代码照常能用。
"""
import uuid

from . import deepseek, store, translate

MT = {"google": "谷歌翻译", "microsoft": "微软翻译", "baidu": "百度翻译"}
MT_NOTE = {"google": "不用密钥", "microsoft": "Azure 密钥，每月 200 万字免费", "baidu": "APP ID 和密钥，每月有免费额度"}
BAIDU_KEY = "baidutr"  # 两行：APP ID、密钥
MS_KEY = "mstr"  # 两行：密钥、区域


def new_id():
    return uuid.uuid4().hex[:6]


def guess_provider(url):
    """按接口地址认出是哪家服务商；认不出算自定义。"""
    u = (url or "").lower()
    for k, (_, base) in deepseek.PROVIDERS.items():
        host = base.split("//")[-1].split("/")[0]
        if host and host in u:
            return k
    hints = {"deepseek": "deepseek", "openai.com": "openai", "dashscope": "qwen", "moonshot": "moonshot", "bigmodel": "zhipu",
             "siliconflow": "siliconflow", "hunyuan": "hunyuan", "openrouter": "openrouter", "googleapis": "gemini",
             "anthropic": "anthropic"}
    return next((v for k, v in hints.items() if k in u), "custom")


def migrate(saved):
    """还没有接口列表的旧设置：把原来那一个服务商接口变成列表里的第一个，校对 AI 指向它（或 Agent）。就地改 saved。"""
    if "apis" in saved:
        return
    p = saved.get("proof_provider") or "deepseek"
    saved["apis"] = [{"id": "a1", "name": "", "provider": p,
                      "url": saved.get("proof_url") or deepseek.PROVIDERS.get(p, ("", ""))[1],
                      "model": saved.get("proof_model") or ("deepseek-flash" if p == "deepseek" else "")}]
    if "proof_engine" not in saved:
        saved["proof_engine"] = "agent" if saved.get("proof_mode") == "agent" else "api:a1"


# 模型名没填时用的默认模型（设置里加接口时留空就用它）。GPT-6 Luna：2026-12-02 实时译文、定稿、纪要实测，
# 质量和成本综合最好（定稿 + 纪要每小时约 0.7 元，比 Gemini 3.5 Flash-Lite 便宜三分之二，定稿译文最接近人工）
DEFAULT_MODEL = {"deepseek": "deepseek-flash", "openai": "gpt-6-luna", "qwen": "qwen-flash",
                 "gemini": "models/gemini-3.5-flash-lite"}


def model_of(api):
    return api.get("model") or DEFAULT_MODEL.get(api.get("provider"), "")


def key_name(api):
    """接口的密钥文件名：同一家服务商的几个接口（比如 DeepSeek 的两个模型）共用一个密钥，自定义的各存各的。"""
    return f"custom{api['id']}" if api.get("provider") == "custom" else api.get("provider") or "deepseek"


# 每个接口可以定死思考档位（同一家服务商加两个接口，一个快一个准）；空的是自动：程序按用途定（见 deepseek.Chat.think）
THINK = {"": "自动", "off": "不思考", "low": "少想（low）", "medium": "中等（medium）", "high": "多想（high）"}


def api_label(api):
    name = api.get("name") or deepseek.PROVIDERS.get(api.get("provider"), ("自定义",))[0]
    label = f"{name} · {model_of(api)}" if model_of(api) else name
    return label + (f" · {THINK[api['think']]}" if api.get("think") in THINK and api.get("think") and not api.get("name") else "")


def find(cfg, eid):
    """编号对应的接口设置 {provider, url, model, key, label, free}；不认识返回 None。"""
    eid = eid or ""
    if eid.startswith("api:"):
        api = next((a for a in cfg.get("apis") or [] if a.get("id") == eid[4:]), None)
        if api:
            return {"provider": api.get("provider"), "url": api.get("url") or deepseek.PROVIDERS.get(api.get("provider"), ("", ""))[1],
                    "model": model_of(api), "key": key_name(api), "label": api_label(api), "free": False,
                    "think": api.get("think") if api.get("think") in THINK else ""}
    if eid.startswith("free:") and eid[5:] in translate.FREE_LLM:
        p = eid[5:]
        return {"provider": p, "url": deepseek.PROVIDERS[p][1], "model": translate.FREE_LLM[p], "key": p,
                "label": f"{deepseek.PROVIDERS[p][0]} · 免费", "free": True, "think": ""}
    return None


def apply_proof(cfg):
    """按 proof_engine 填好校对 AI 的旧字段（就地改 cfg）。指向的接口被删了时退回第一个接口。"""
    eid = cfg.get("proof_engine") or ""
    if eid == "agent":
        cfg["proof_mode"] = "agent"
        return cfg
    f = find(cfg, eid)
    if f is None and cfg.get("apis"):
        cfg["proof_engine"] = eid = "api:" + cfg["apis"][0]["id"]
        f = find(cfg, eid)
    if f is None:
        return cfg
    cfg.update(proof_mode="api", proof_provider=f["provider"], proof_url=f["url"], proof_model=f["model"], proof_key=f["key"],
               proof_think=f["think"])
    return cfg


def chat_cfg(cfg, eid):
    """用这个接口发请求时的设置（deepseek.Chat 认的那几个字段）。"""
    f = find(cfg, eid)
    if f is None:
        raise RuntimeError("选的 AI 接口不存在了，请重新选一个")
    return dict(cfg, proof_mode="api", proof_provider=f["provider"], proof_url=f["url"], proof_model=f["model"], proof_key=f["key"],
                proof_think=f["think"])


def make_chat(cfg, eid, timeout=60):
    """建这个接口的连接；没密钥时抛 RuntimeError，写明去哪里填。"""
    f = find(cfg, eid)
    if f is None:
        raise RuntimeError("选的 AI 接口不存在了，请重新选一个")
    key = store.get_key(f["key"])
    if not key:
        raise RuntimeError(f"还没有保存 {f['label']} 的密钥，去设置的「API 接口」里填")
    chat = deepseek.Chat(chat_cfg(cfg, eid), key, timeout)
    if f["free"]:
        chat.max_tokens = translate.LLM_MAX_TOKENS  # 免费模型单次最多输出 4096
    return chat


def make_mt(eid, timeout=10):
    """免费翻译接口的客户端（translate.Google / Microsoft / Baidu）。"""
    if eid == "baidu":
        appid, _, secret = (store.get_key(BAIDU_KEY) or "").partition("\n")
        if not appid.strip() or not secret.strip():
            raise RuntimeError("还没有保存百度翻译的 APP ID 和密钥，去设置的「翻译」里填")
        return translate.Baidu(appid.strip(), secret.strip(), client=translate.StdClient(timeout=timeout))
    if eid == "microsoft":
        key, _, region = (store.get_key(MS_KEY) or "").partition("\n")
        if not key.strip():
            raise RuntimeError("还没有保存微软翻译的密钥，去设置的「翻译」里填")
        import httpx
        return translate.Microsoft(key.strip(), region.strip(), client=httpx.Client(timeout=timeout))
    return translate.Google(client=translate.StdClient(timeout=timeout))


def has_key(cfg, eid):
    if eid == "google":
        return True
    if eid in ("baidu", "microsoft"):
        return store.has_key(BAIDU_KEY if eid == "baidu" else MS_KEY)
    f = find(cfg, eid)
    return bool(f) and store.has_key(f["key"])


def choices(cfg, mt=False, agent=False):
    """给选择框用的列表：[{id, label, ok（密钥齐了）, kind（api / free / mt / agent）}]。
    mt 为 True 时加上免费翻译接口，agent 为 True 时加上复制给 Agent。"""
    out = [{"id": "api:" + a["id"], "label": api_label(a), "ok": store.has_key(key_name(a)), "kind": "api"} for a in cfg.get("apis") or []]
    out += [{"id": "free:" + p, "label": f"{deepseek.PROVIDERS[p][0]} · {m.split('/')[-1]}（免费）", "ok": store.has_key(p), "kind": "free"}
            for p, m in translate.FREE_LLM.items()]
    if mt:
        out += [{"id": k, "label": f"{v}（{MT_NOTE[k]}）", "ok": has_key(cfg, k), "kind": "mt"} for k, v in MT.items()]
    if agent:
        out.append({"id": "agent", "label": "复制给 Agent", "ok": True, "kind": "agent"})
    return out


def label(cfg, eid):
    if eid == "agent":
        return "Agent"
    if eid in MT:
        return MT[eid]
    f = find(cfg, eid)
    return f["label"] if f else "（已删除的接口）"
