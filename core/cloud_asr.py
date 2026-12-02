"""云端转写：作为「多模型对照」的备用模型，和本机的 Whisper、MiMo 一样按句组识别一遍，结果交给校对 AI 对照。

不占显卡，可以和本机模型同时跑。三家（2026-12 两份参考稿和名言集实测，见 decisions）：
- ElevenLabs Scribe v3（2026-11 发布）：名言集 3.74%，比 v2（4.40%）还准，所有测过的里最准；约 1.8 元/小时（带词库）。
  密钥存 keys\\elevenlabs.key，要在 ElevenLabs 后台给密钥开 Speech to Text 权限。
- 阿里云百炼 qwen3-asr-flash：中国大陆直连，约 0.8 元/小时。密钥就是百炼（DashScope）的 API Key，
  和设置里「阿里云百炼」接口共用 keys\\qwen.key。
- Google Gemini 3.8 Flash：约 0.9 元/小时（2027-01-01 起翻倍），和设置里「Google Gemini」接口共用 keys\\gemini.key。
- xAI Grok Voice Transcribe 2.0：2026-12 加入待测，xAI 2026-04 公布的价格是 0.10 美元/小时（约 0.7 元）。密钥存 keys\\xai.key。

接口地址：设置里加过同一家服务商的接口时用那个接口的地址（比如百炼的国际站），否则用默认地址。
"""
import base64
import re
import time

import httpx

from . import store

# 模型编号 -> (服务商 = 密钥文件名, 模型名, 默认接口地址)
SERVICES = {
    "scribe": ("elevenlabs", "scribe_v3", "https://api.elevenlabs.io/v1"),
    "bailian": ("qwen", "qwen3-asr-flash", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    "gemini": ("gemini", "gemini-3.8-flash", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "grok": ("xai", "grok-voice-transcribe-2.0", "https://api.x.ai/v1"),
}
TIMEOUT = 120
# Gemini 是对话模型，要写清楚只转写：不写语气词、不改写、不翻译（第一版提示它会把语气词全写上、换成意思相近的说法）
PROMPT = ("把这段音频转写成字幕文字（可能中日混说）。要求：\n"
          "1. 用说话人的原话，一个词一个词照写，不改写、不润色、不翻译、不总结；\n"
          "2. 不写单独出现的语气词和附和（うん、あ、え、えっと、あの、嗯、啊、呃 这类）；\n"
          "3. 听不清的地方不要猜着补写，也不要写重复的内容；没有人说话就什么都不输出；\n"
          "4. 用正常的汉字假名写法，加上标点；不加时间、不加说话人。只输出转写的文字。\n"
          "题目：{title}\n可能出现的词：{terms}")


def key_of(name):
    return store.get_key(SERVICES[name][0])


def ready(name):
    return bool(key_of(name))


def base_url(cfg, name):
    prov, _, url = SERVICES[name]
    for a in cfg.get("apis", []):
        if a.get("provider") == prov and a.get("url"):
            return a["url"].rstrip("/")
    return url


def _post(client, *args, **kw):
    """被限流（429）时按提示等一会儿再发，最多 5 次。"""
    for n in range(5):
        r = client.post(*args, **kw)
        if r.status_code != 429:
            return r
        m = re.search(r"retry in (\d+(?:\.\d+)?)s", r.text)
        time.sleep(float(m.group(1)) + 1 if m else 5 * (n + 1))
    return r


def _fail(name, r):
    hint = ""
    if r.status_code in (401, 403):
        hint = "（密钥不对或没有权限" + ("：ElevenLabs 的密钥要开 Speech to Text 权限" if name == "scribe" else "") + "）"
    return RuntimeError(f"{SERVICES[name][1]} 返回 {r.status_code}{hint}：{r.text[:200]}")


def transcribe(client, cfg, name, audio, terms=(), title=""):
    """把一段 wav（bytes）交给云端转写，返回 (文字, usage)。usage 是 OpenAI 格式的 token 数，按秒计费的服务给空 dict。"""
    prov, model, _ = SERVICES[name]
    key = key_of(name)
    if not key:
        raise RuntimeError(f"没有保存 {model} 的密钥")
    url = base_url(cfg, name)
    terms = [t for t in terms if t]
    if name == "scribe":
        # 不指定语言（中日混说自动识别），不标笑声等声音事件；词库给 keyterms（每个不超过 50 字，最多 100 个）
        data = {"model_id": model, "tag_audio_events": "false", "diarize": "false"}
        kt = [t for t in terms[:100] if len(t) <= 50]
        if kt:
            data["keyterms"] = kt
        r = _post(client, url + "/speech-to-text", headers={"xi-api-key": key}, files={"file": ("a.wav", audio, "audio/wav")}, data=data)
        if r.status_code != 200:
            raise _fail(name, r)
        return r.json().get("text", "").strip(), {}
    if name == "grok":
        # 不指定语言（中日混说自动识别），语气词默认去掉；词库每个一项 keyterm（最多 100 个、每个不超过 50 字）。
        # 文件必须是最后一个字段（之后的字段可能被忽略）：httpx 先写 data 再写 files，正好
        data = {"model": model}
        kt = [t for t in terms[:100] if len(t) <= 50]
        if kt:
            data["keyterm"] = kt
        r = _post(client, url + "/stt", headers={"Authorization": f"Bearer {key}"}, files={"file": ("a.wav", audio, "audio/wav")}, data=data)
        if r.status_code != 200:
            raise _fail(name, r)
        return r.json().get("text", "").strip(), {}
    if name == "bailian":
        # 题目和词库放 system 当上下文；不做数字规整（ITN），和本机 Qwen 一样
        body = {"model": model, "stream": False, "asr_options": {"enable_itn": False},
                "messages": [{"role": "system", "content": [{"text": f"{title}\n" + "、".join(terms[:100])}]},
                             {"role": "user", "content": [{"type": "input_audio", "input_audio": {
                                 "data": "data:audio/wav;base64," + base64.b64encode(audio).decode()}}]}]}
        r = _post(client, url + "/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body)
        if r.status_code != 200:
            raise _fail(name, r)
        return r.json()["choices"][0]["message"]["content"].strip(), {}
    prompt = PROMPT.format(title=title or "（无）", terms="、".join(terms[:40]) or "（无）")
    body = {"model": model, "temperature": 0, "reasoning_effort": "low", "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "input_audio", "input_audio": {"data": base64.b64encode(audio).decode(), "format": "wav"}}]}]}
    r = _post(client, url + "/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body)
    if r.status_code == 400 and "reasoning" in r.text:  # 有的模型不认思考档位
        body.pop("reasoning_effort")
        r = _post(client, url + "/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body)
    if r.status_code != 200:
        raise _fail(name, r)
    d = r.json()
    return (d["choices"][0]["message"].get("content") or "").strip(), d.get("usage") or {}


def client():
    return httpx.Client(timeout=TIMEOUT)
