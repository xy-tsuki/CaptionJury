"""SenseVoiceSmall（sherpa-onnx 的 int8 版）：没有可用显卡时轻量模式的主模型。

纯 CPU、模型 229 MB、内存约 450 MB。2026-12-06 名言集实测（R7 5800H）：10 分钟音频 4 线程解码 26 秒、8 线程 20 秒，
读音字错率 18.7%；同样纯 CPU 的 Qwen3-ASR 0.6B 是 16.9%、要 205 秒。所以只在用不上显卡时代替 0.6B（见 decisions）。
不走 CrispASR，在本进程里跑；切块沿用流水线的人声检测和切块。
"""
import re
import unicodedata
import wave
from array import array

RATE = 16000
TAG = re.compile(r"<\|[^|]*\|>")
# 两边都是汉字、假名（或全角标点）时中间的空格去掉：ITN 在日语、中文的词组之间加空格，字幕里不要
CJK = r"[　-ヿ㐀-鿿＀-￯]"
CJK_GAP = re.compile(rf"(?<={CJK}) +(?={CJK})")


def available():
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


def _keep(tok):
    """事件标记（🎼 😊 这类表情、<|BGM|>）不要。"""
    tok = TAG.sub("", tok)
    return "".join(c for c in tok if unicodedata.category(c) != "So")


def tidy(tokens, stamps, start, end):
    """sherpa-onnx 的结果换成流水线用的 (文字, 逐词时间)。

    tokens / stamps 是逐 token 的文字和开始时间（相对这一块，秒）；start / end 是这一块在整段录音里的起止（秒）。
    逐词时间的格式和 CrispASR 的 words 一样：{"text", "t0", "t1"}，单位是百分之一秒、从录音开头算。
    """
    words = []
    for k, (tok, t) in enumerate(zip(tokens, stamps)):
        tok = _keep(tok.replace("▁", " "))  # 先换掉词首记号 ▁：它本身也算符号（So），会被当成表情去掉
        if not tok.strip():
            continue
        t0 = start + t
        t1 = start + stamps[k + 1] if k + 1 < len(stamps) else min(end, t0 + 0.3)
        words.append({"text": tok, "t0": round(t0 * 100), "t1": round(max(t1, t0 + 0.02) * 100)})
    text = CJK_GAP.sub("", "".join(w["text"] for w in words)).strip()
    return text, words


def text_between(words, a, b):
    """逐词时间里中点落在 [a, b) 秒的词拼成文字。SenseVoice 当对照模型时按语音检测的段识别，再按 Qwen 的句组分。"""
    picked = sorted((w for w in words if a <= (w["t0"] + w["t1"]) / 200 < b), key=lambda w: w["t0"])
    return CJK_GAP.sub("", "".join(w["text"] for w in picked)).strip()


class Recognizer:
    def __init__(self, model, tokens, threads=4, lang="auto"):
        import sherpa_onnx
        # 中日混说时让它自己判断语言；只有一种时定死，免得把日语写成中文
        self.rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model), tokens=str(tokens), num_threads=threads, language=lang if lang in ("zh", "ja") else "auto",
            use_itn=True, provider="cpu")

    def transcribe(self, pcm, start, end):
        """pcm 是这一块的 16 kHz 单声道 float 列表；返回 (文字, 逐词时间)。"""
        s = self.rec.create_stream()
        s.accept_waveform(RATE, pcm)
        self.rec.decode_stream(s)
        return tidy(list(s.result.tokens), list(s.result.timestamps), start, end)


def read_wav(path):
    """整段 16 kHz 单声道 16 位 wav 读成 array('h')（流水线抽出的 audio.wav 就是这个格式）。"""
    with wave.open(str(path), "rb") as w:
        if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("音频不是 16 kHz 单声道 16 位")
        data = array("h")
        data.frombytes(w.readframes(w.getnframes()))
    return data


def piece(data, a, b):
    """录音 a 到 b 秒的部分，换成 -1..1 的 float 列表。"""
    return [x / 32768 for x in data[int(a * RATE):int(b * RATE)]]
