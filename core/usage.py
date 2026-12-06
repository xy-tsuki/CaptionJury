"""AI 接口的用量和费用估算。

每个 deepseek.Chat 可以挂一个 Meter（chat.meter）和用途（chat.purpose），每次请求从回复的 usage 里取输入、
命中缓存的输入和输出 token 数记下来。任务结束时 summary() 存进 job["usage"]，界面显示用了多少 token、大约多少钱。

价格（元 / 百万 token）只是估算：按服务商官方价格的高峰时段写的，DeepSeek 非高峰时段半价；免费模型记 0；
不认识的模型不估钱，只给 token 数。价格变了改 PRICES，或在设置里填 prices（同样的格式）覆盖。
"""
import threading

USD = 7.2  # 美元换人民币，粗估

# (服务商, 模型名里包含的字) -> (输入未命中缓存, 输入命中缓存, 输出)，元 / 百万 token。按顺序匹配第一个。
PRICES = [
    # DeepSeek：deepseek-flash（V4.1 Flash）高峰 0.30 / 0.006 / 1.20 美元，2026-12 第三方价格页（未核对官方）
    ("deepseek", "flash", (0.30 * USD, 0.006 * USD, 1.20 * USD)),
    ("deepseek", "chat", (0.30 * USD, 0.006 * USD, 1.20 * USD)),
    ("deepseek", "", (0.30 * USD, 0.006 * USD, 1.20 * USD)),
    # 免费模型
    ("siliconflow", "GLM-4-9B", (0, 0, 0)),
    ("zhipu", "flash", (0, 0, 0)),
    # Gemini 3.8 Flash（云端转写）：0.75 / 3.75 美元（2026-12-01 官方价格页；2027-01-01 起翻倍）
    ("gemini", "3.8-flash", (0.75 * USD, 0.075 * USD, 3.75 * USD)),
    # Gemini 3.5 Flash-Lite（实时定稿、纪要常用）：0.30 / 缓存 0.03 / 2.50 美元（2026-12-02 官方价格页，输出含思考 token）
    ("gemini", "3.5-flash-lite", (0.30 * USD, 0.03 * USD, 2.50 * USD)),
    # 以下 2026-12-02 按官方价格页（输出含思考 token）
    ("gemini", "4-hydrogen", (1.50 * USD, 0.075 * USD, 7.50 * USD)),
    ("openai", "gpt-6-luna", (0.10 * USD, 0.01 * USD, 0.50 * USD)),
    ("openai", "gpt-6.2-sol", (2.00 * USD, 0.10 * USD, 10.0 * USD)),
    ("openai", "gpt-6.1-terra", (1.00 * USD, 0.05 * USD, 5.00 * USD)),  # 2026-12-03 补上：以前没有，历史页算不出花费
    ("qwen", "qwen-flash", (0.15, 0.03, 1.5)),  # 百炼北京，输入 128K 以内，元
]

# 按音频时长计费的云端转写：(服务商, 模型名里包含的字) -> 元 / 秒
AUDIO_PRICES = [
    ("elevenlabs", "live", 0.27 / 3600 * USD),  # Scribe v3 Live / v2 Realtime $0.22/小时 + 词库 $0.05（2026-12-02 价格页核实；要排在下一行前面）
    ("elevenlabs", "realtime", 0.27 / 3600 * USD),
    ("elevenlabs", "scribe", 0.25 / 3600 * USD),  # Scribe v3 / v2 批量 $0.20/小时 + 词库 $0.05/小时（2026-12-02 价格页核实）
    ("xai", "grok-voice-stream", 0.20 / 3600 * USD),  # 流式（实时转写），要排在下一行前面
    ("xai", "grok-voice", 0.10 / 3600 * USD),  # Grok Voice Transcribe 批量 $0.10/小时、流式 $0.20/小时（docs.grok.com 价格表，2026-12-02 核实）
    ("qwen", "asr-flash-realtime", 0.00033),  # 实时版北京地域 0.00033 元/秒（要排在下一行前面）
    ("qwen", "asr", 0.00022),  # 阿里云百炼 qwen3-asr-flash，北京地域 0.00022 元/秒
]

PURPOSE = {"asr": "云端转写", "proof": "校对", "outline": "大纲", "terms": "词库", "translate": "翻译", "names": "专有名词",
           "tr": "实时译文", "fix": "实时修正", "final": "实时定稿", "sum": "实时纪要", "src": "实时改原文", "draft": "实时草稿译文"}


def price(provider, model, table=None):
    """这个模型的价格 (未命中, 命中, 输出)，元 / 百万 token；不认识返回 None。"""
    for p, part, v in (table or []) + PRICES:
        if p == provider and part.lower() in (model or "").lower():
            return tuple(v)
    return None


def parse(usage):
    """从接口回复的 usage 取 (输入, 命中缓存的输入, 输出含思考)。DeepSeek 用 prompt_cache_hit_tokens，
    OpenAI 兼容的多数接口用 prompt_tokens_details.cached_tokens。"""
    u = usage or {}
    inp = int(u.get("prompt_tokens") or 0)
    hit = u.get("prompt_cache_hit_tokens")
    if hit is None:
        hit = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    out = int(u.get("completion_tokens") or 0)
    # Gemini 的 OpenAI 兼容接口：completion_tokens 不含思考，思考只算在 total_tokens 里（按输出价计费），补上
    extra = int(u.get("total_tokens") or 0) - inp - out
    return inp, min(int(hit or 0), inp), out + max(0, extra)


class Meter:
    """累计用量，按 (服务商, 模型, 用途) 分开。线程安全（实时的几条线同时在记）。"""

    def __init__(self, prior=None, prices=None):
        self.lock = threading.Lock()
        self.rows = {}  # (provider, model, purpose) -> [请求数, 输入, 命中, 输出, 音频秒数]
        self.prices = prices or []
        for r in (prior or {}).get("rows", []):  # 断点续跑、翻译时接着上次的记
            self.rows[(r["provider"], r["model"], r["purpose"])] = [r["calls"], r["in"], r["hit"], r["out"], r.get("sec", 0)]

    def add(self, provider, model, purpose, usage):
        inp, hit, out = parse(usage)
        with self.lock:
            row = self.rows.setdefault((provider or "", model or "", purpose or ""), [0, 0, 0, 0, 0])
            row[0] += 1
            row[1] += inp
            row[2] += hit
            row[3] += out

    def add_audio(self, provider, model, purpose, seconds, usage=None):
        """记一次云端转写：按音频秒数计费的（Scribe、百炼）记秒数，按 token 计费的（Gemini）同时记 usage。"""
        inp, hit, out = parse(usage)
        with self.lock:
            row = self.rows.setdefault((provider or "", model or "", purpose or ""), [0, 0, 0, 0, 0])
            row[0] += 1
            row[1] += inp
            row[2] += hit
            row[3] += out
            row[4] += seconds

    def summary(self):
        """存进任务的样子：每行一个 (服务商, 模型, 用途)，加上合计和估算的钱（元，不认识的模型不算）。"""
        with self.lock:
            rows = []
            total = {"calls": 0, "in": 0, "hit": 0, "out": 0, "yuan": 0.0, "unknown": False}
            for (p, m, u), (n, i, h, o, sec) in sorted(self.rows.items()):
                per_sec = next((v for ap, part, v in AUDIO_PRICES if ap == p and part in (m or "").lower()), None) if sec else None
                if per_sec is not None:
                    yuan = sec * per_sec
                else:
                    pr = price(p, m, self.prices)
                    yuan = None if pr is None else ((i - h) * pr[0] + h * pr[1] + o * pr[2]) / 1e6
                rows.append({"provider": p, "model": m, "purpose": u, "calls": n, "in": i, "hit": h, "out": o,
                             "sec": round(sec, 1), "yuan": None if yuan is None else round(yuan, 4)})
                for k, v in (("calls", n), ("in", i), ("hit", h), ("out", o)):
                    total[k] += v
                if yuan is None:
                    total["unknown"] = True
                else:
                    total["yuan"] += yuan
            total["yuan"] = round(total["yuan"], 4)
            return {"rows": rows, "total": total}


def merge(*summaries):
    """把几份 summary 合成一份（比如转写时的和之后翻译的）。"""
    m = Meter()
    for s in summaries:
        for r in (s or {}).get("rows", []):
            row = m.rows.setdefault((r["provider"], r["model"], r["purpose"]), [0, 0, 0, 0, 0])
            for j, k in enumerate(("calls", "in", "hit", "out", "sec")):
                row[j] += r.get(k, 0)
    return m.summary()


def attach(chat, meter, purpose):
    """给一个接口连接挂上计量；返回 chat 方便链式用。"""
    chat.meter, chat.purpose = meter, purpose
    return chat
