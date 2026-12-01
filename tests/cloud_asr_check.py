"""实测云端转写模型（Gemini、OpenAI）在一段录音上的效果和花费，和本机的 Qwen 对比。会把录音发给这两家，每次先问用户。

    PY tests/cloud_asr_check.py <任务编号> <输出目录> [gemini-3.5-transcribe gemini-3.5-transcribe:smart gemini-3.8-flash gpt-4o-transcribe ...]

- 用设置里「校对 AI」加的接口：服务商是 Google Gemini、OpenAI、阿里云百炼的那几个（密钥经 DPAPI 读出，不打印）；
  ElevenLabs Scribe（scribe_v2）不是对话接口，密钥另外经 DPAPI 存在 keys\\elevenlabs.key（store.set_key(密钥, "elevenlabs")），
  密钥要开 Speech to Text 权限。
- 把任务的 audio.wav 在 2 分钟左右最安静的地方切开，一块一块发，结果写成 <输出目录>/<模型>.srt（每块一条），
  之后用 tests/cer_kana.py 按读音算字错率。
- 给模型的提示带任务名和词库（本机 Qwen 也有这些提示），要求逐字转写、不翻译、不加时间。
- 打印每个模型的用时、token 用量和按公开价格估的花费（元，汇率 7.2）。
"""
import audioop
import base64
import io
import json
import re
import sys
import time
import wave
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")
from core import engines, store  # noqa: E402

RATE = 7.2
CHUNK, SLACK = 120.0, 10.0  # 每块约 2 分钟，在前后 10 秒里找最安静的 300 毫秒切开
# 美元：OpenAI 按分钟；Gemini 按百万 token（音频输入, 文字输出）
PER_MIN = {"gpt-4o-transcribe": 0.006, "gpt-4o-mini-transcribe": 0.003,
           # gpt-transcribe 2026-07 发布，取代 Whisper 成为默认（官方模型页 $0.0045/分钟）
           "gpt-transcribe": 0.0045,
           # ElevenLabs Scribe v2：$0.20/小时，加词库（keyterms）再 $0.05/小时（2026-12 价格页）
           "scribe_v2": 0.25 / 60,
           # 硅基流动这两个语音识别模型免费（2026-12 价格页）
           "FunAudioLLM/SenseVoiceSmall": 0.0, "TeleAI/TeleSpeechASR": 0.0,
           # 阿里云百炼按秒计费：北京 0.00022 元/秒，换成美元/分钟
           "qwen3-asr-flash": 0.00022 * 60 / RATE}
# Gemini 价格按 2026-12-01 的官方价格页（2.5 系列已下线、自动转到新模型）；3.8 / 3.6 Flash 2027-01-01 起翻倍
PER_TOK = {"gemini-3.5-transcribe": (2.0, 12.0), "gemini-3.5-flash-lite": (0.3, 2.5), "gemini-3.1-flash-lite": (0.5, 1.5),
           "gemini-3-flash-preview": (1.0, 3.0), "gemini-3.8-flash": (0.75, 3.75), "gemini-3.1-pro-preview": (2.0, 12.0),
           "gemini-4-hydrogen": (1.5, 7.5), "gemini-4-neon": (3.0, 15.0)}
# 第一版要求「照说的话原样写」，Gemini 把「うん」「あの」「え」这些语气词全写上了，还会换成意思相近的说法；
# 字幕习惯不写语气词（参考稿也没有），所以第二版明确去掉语气词、不许改写
PROMPT = ("把这段音频转写成字幕文字（日语直播，中间可能夹着中文）。要求：\n"
          "1. 用说话人的原话，一个词一个词照写，不改写、不润色、不换成意思相近的说法，不翻译、不总结；\n"
          "2. 不写语气词和附和：单独出现的「うん」「あ」「え」「えっと」「あの」「まあ」「ね」「へえ」「はい」这类不写；\n"
          "3. 听不清的地方不要猜着补写，也不要写重复的内容；\n"
          "4. 日语用正常的汉字假名写法，加上标点；不加时间、不加说话人。只输出转写的文字。\n"
          "题目：{title}\n可能出现的词：{terms}")


def cut_points(frames, sr):
    """按每 300 毫秒的音量，在 CHUNK 秒附近挑最安静的地方切，返回切点（秒）。"""
    step = int(sr * 0.3)
    rms = [audioop.rms(frames[i * 2:(i + step) * 2], 2) for i in range(0, len(frames) // 2, step)]
    total, out, at = len(frames) / 2 / sr, [], 0.0
    while total - at > CHUNK + SLACK:
        lo, hi = int((at + CHUNK - SLACK) / 0.3), int((at + CHUNK + SLACK) / 0.3)
        best = min(range(lo, min(hi, len(rms))), key=lambda k: rms[k])
        at = best * 0.3 + 0.15
        out.append(at)
    return out


def wav_bytes(frames, sr):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(frames)
    return b.getvalue()


def post(client, *args, **kw):
    """被限流（429）时按提示的秒数等一会儿再发，最多 6 次。"""
    for _ in range(6):
        r = client.post(*args, **kw)
        if r.status_code != 429:
            return r
        m = re.search(r"retry in (\d+(?:\.\d+)?)s", r.text)
        wait = float(m.group(1)) + 2 if m else 30
        print(f"  被限流，等 {wait:.0f} 秒", flush=True)
        time.sleep(wait)
    return r


def api_of(cfg, provider):
    if provider == "siliconflow":  # 免费大模型的密钥（设置里「免费大模型」那一栏），不在接口列表里
        key = store.get_key("siliconflow")
        return ({"url": "https://api.siliconflow.cn/v1"}, key) if key else (None, None)
    if provider == "elevenlabs":  # 不是对话接口，不在设置的接口列表里；密钥另外经 DPAPI 存在 keys\elevenlabs.key
        key = store.get_key("elevenlabs")
        return ({"url": "https://api.elevenlabs.io/v1"}, key) if key else (None, None)
    for a in cfg.get("apis", []):
        if a.get("provider") == provider:
            key = store.get_key(engines.key_name(a))
            if key:
                return a, key
    return None, None


def gemini(client, api, key, model, audio, prompt):
    url = (api.get("url") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/") + "/chat/completions"
    body = {"model": model, "temperature": 0, "reasoning_effort": "low", "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "input_audio", "input_audio": {"data": base64.b64encode(audio).decode(), "format": "wav"}}]}]}
    r = post(client, url, headers={"Authorization": f"Bearer {key}"}, json=body)
    if r.status_code == 400 and "reasoning" in r.text:  # 有的模型不认思考档位
        body.pop("reasoning_effort")
        r = post(client, url, headers={"Authorization": f"Bearer {key}"}, json=body)
    if r.status_code != 200:
        raise RuntimeError(f"{model} 返回 {r.status_code}：{r.text[:300]}")
    d = r.json()
    u = d.get("usage") or {}
    out = (u.get("total_tokens") or 0) - (u.get("prompt_tokens") or 0)  # 含思考 token
    return d["choices"][0]["message"]["content"].strip(), u.get("prompt_tokens", 0), max(out, u.get("completion_tokens", 0))


def transcribe(client, api, key, model, audio, prompt, terms=(), smart=False):
    """gemini-3.5-transcribe 走 Interactions 接口（不认 OpenAI 兼容格式），音频内联 base64；词库放 custom_vocabulary，不指定语言（中日混说自动识别）。"""
    body = {"model": model, "input": [{"type": "audio", "data": base64.b64encode(audio).decode(), "mime_type": "audio/wav"}]}
    conf = {}
    if terms:
        conf["custom_vocabulary"] = list(terms)[:100]
    if smart:  # smart 模式：官方说会整理成通顺的文字（去掉口误、语气词）；verbatim（默认）逐字照写
        conf["mode"] = "smart"
    if conf:
        body["generation_config"] = {"transcription_config": conf}
    r = post(client, "https://generativelanguage.googleapis.com/v1beta/interactions", headers={"x-goog-api-key": key}, json=body)
    if r.status_code != 200:
        raise RuntimeError(f"{model} 返回 {r.status_code}：{r.text[:300]}")
    d = r.json()
    texts = [c.get("text", "") for st in d.get("steps", []) if st.get("type") == "model_output"
             for c in st.get("content", []) if c.get("type") == "text"]
    u = d.get("usage") or d.get("usage_metadata") or {}
    tin = u.get("total_input_tokens") or u.get("input_tokens") or u.get("prompt_token_count") or 0
    tout = u.get("total_output_tokens") or u.get("output_tokens") or u.get("candidates_token_count") or 0
    if not texts:
        raise RuntimeError(f"{model} 没有返回文字：{json.dumps(d, ensure_ascii=False)[:300]}")
    return "".join(texts).strip(), tin, tout


def qwen_asr(client, api, key, model, audio, terms, title):
    """阿里云百炼 qwen3-asr-flash：上下文（题目和词库）放 system，音频用 data URL；不做数字规整（ITN），和本机 Qwen 一样。"""
    url = (api.get("url") or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/") + "/chat/completions"
    ctx = f"{title}\n" + "、".join(list(terms)[:100])
    body = {"model": model, "stream": False, "asr_options": {"enable_itn": False},
            "messages": [{"role": "system", "content": [{"text": ctx}]},
                         {"role": "user", "content": [{"type": "input_audio", "input_audio": {
                             "data": "data:audio/wav;base64," + base64.b64encode(audio).decode()}}]}]}
    r = post(client, url, headers={"Authorization": f"Bearer {key}"}, json=body)
    if r.status_code != 200:
        raise RuntimeError(f"{model} 返回 {r.status_code}：{r.text[:300]}")
    d = r.json()
    u = d.get("usage") or {}
    return d["choices"][0]["message"]["content"].strip(), u.get("prompt_tokens", 0), u.get("completion_tokens", 0)


def openai(client, api, key, model, audio, prompt):
    url = (api.get("url") or "https://api.openai.com/v1").rstrip("/") + "/audio/transcriptions"
    r = post(client, url, headers={"Authorization": f"Bearer {key}"}, files={"file": ("a.wav", audio, "audio/wav")},
                    data={"model": model, "prompt": prompt, "response_format": "json", "temperature": "0"})
    if r.status_code != 200:
        raise RuntimeError(f"{model} 返回 {r.status_code}：{r.text[:300]}")
    d = r.json()
    u = d.get("usage") or {}
    return d.get("text", "").strip(), u.get("input_tokens", 0), u.get("output_tokens", 0)


def scribe(client, key, model, audio, terms):
    """ElevenLabs Scribe：multipart 上传，不指定语言（中日混说自动识别），不标笑声等声音事件，词库给 keyterms。"""
    data = {"model_id": model, "tag_audio_events": "false", "diarize": "false"}
    kt = [t for t in list(terms)[:100] if 0 < len(t) <= 50]
    if kt:
        data["keyterms"] = kt  # 同名字段重复多次
    r = post(client, "https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key},
             files={"file": ("a.wav", audio, "audio/wav")}, data=data)
    if r.status_code != 200:
        raise RuntimeError(f"{model} 返回 {r.status_code}：{r.text[:300]}")
    return r.json().get("text", "").strip(), 0, 0


def srt_time(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main():
    jid, out = sys.argv[1], Path(sys.argv[2])
    models = sys.argv[3:] or ["gemini-3.5-transcribe", "gemini-3.8-flash"]
    out.mkdir(parents=True, exist_ok=True)
    job = store.load_job(jid)
    with wave.open(str(store.JOBS / jid / "audio.wav")) as w:
        sr, frames = w.getframerate(), w.readframes(w.getnframes())
    edges = [0.0] + cut_points(frames, sr) + [len(frames) / 2 / sr]
    pieces = [(a, b, wav_bytes(frames[int(a * sr) * 2:int(b * sr) * 2], sr)) for a, b in zip(edges, edges[1:])]
    print(f"{job['name']}：{edges[-1]:.0f} 秒，切成 {len(pieces)} 块")
    cfg = store.load_config()
    prompt = PROMPT.format(title=Path(job["name"]).stem, terms="、".join((job.get("terms") or [])[:40]) or "（无）")
    with httpx.Client(timeout=300) as client:
        for model in models:
            # 「模型:smart」表示 Transcribe 用 smart 模式；结果文件名里的冒号换成横线
            spec, model, smart = model, model.split(":")[0], model.endswith(":smart")
            prov = ("siliconflow" if "/" in model else "openai" if model.startswith("gpt")
                    else "qwen" if model.startswith("qwen") else "elevenlabs" if model.startswith("scribe") else "gemini")
            api, key = api_of(cfg, prov)
            if not api:
                print(f"{model}：设置里没有 {prov} 的接口或密钥，跳过")
                continue
            t0, tin, tout, cues = time.time(), 0, 0, []
            for n, (a, b, audio) in enumerate(pieces, 1):
                if prov == "elevenlabs":
                    text, i, o = scribe(client, key, model, audio, job.get("terms") or ())
                elif prov == "qwen":
                    text, i, o = qwen_asr(client, api, key, model, audio, job.get("terms") or (), Path(job["name"]).stem)
                elif "transcribe" in model and prov == "gemini":
                    text, i, o = transcribe(client, api, key, model, audio, prompt, job.get("terms") or (), smart)
                else:
                    text, i, o = (gemini if prov == "gemini" else openai)(client, api, key, model, audio, prompt)
                    text = re.sub(r"<\|[^|]*\|>", "", text)  # SenseVoice 带语言、情绪、事件标签：<|ja|><|NEUTRAL|>…
                print(f"  {model} 第 {n}/{len(pieces)} 块：{len(text)} 字", flush=True)
                tin, tout = tin + i, tout + o
                text = re.sub(r"\s*\n\s*", " ", text)  # 模型分段的空行会被当成字幕条的分界，读 SRT 时丢字：压成一行
                cues.append(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n")
            (out / f"{spec.replace(':', '-').replace('/', '_')}.srt").write_text("\n".join(cues), encoding="utf-8")
            mins = edges[-1] / 60
            if model in PER_MIN:
                usd = PER_MIN[model] * mins
            elif model in PER_TOK:
                if not tin:  # 接口没回用量时按官方的估算：音频每秒 25 token，输出每分钟 175 token
                    tin, tout = int(25 * edges[-1]), int(175 * mins)
                    print(f"  {model} 没有返回用量，按估算算钱")
                usd = (tin * PER_TOK[model][0] + tout * PER_TOK[model][1]) / 1e6
            else:
                usd = None
            cost = f"约 ¥{usd * RATE:.3f}（每小时约 ¥{usd * RATE * 60 / mins:.2f}）" if usd is not None else "价格未知"
            print(f"{model}：{time.time() - t0:.0f} 秒，输入 {tin} token、输出 {tout} token，{cost}")


if __name__ == "__main__":
    main()
