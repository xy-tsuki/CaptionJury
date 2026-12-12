"""Progress for one file: time-based weights learned from past runs, plus smooth creep between real updates."""
import math

# Seconds of fixed start-up per step, then seconds per second of audio. Rates are refined after every run.
STARTUP = {"extract": 0.3, "vad": 1.0, "qwen": 6.0, "qwen2": 6.0, "mimo": 12.0, "whisper": 3.0, "deepseek": 1.0, "moss": 5.0,
           "scribe": 2.0, "bailian": 2.0, "gemini": 3.0, "grok": 2.0, "sensevoice": 2.0}
RATES = {"extract": 0.005, "vad": 0.004, "qwen": 0.22, "qwen2": 0.22, "mimo": 0.75, "whisper": 0.12, "deepseek": 0.15, "moss": 0.12,
         "scribe": 0.05, "bailian": 0.08, "gemini": 0.15, "grok": 0.08, "sensevoice": 0.04}  # SenseVoice 纯 CPU 10 分钟二三十秒；云端：4 段同时发，按实测 10 分钟 30–120 秒估
AI_RATE_MAX = 0.5  # AI 速度的上限（秒 / 秒音频）：以前把等粘贴、Qwen 复核的时间算进了 AI，学到过 1.1
LEARN_MIN_AUDIO = 30.0  # short files are dominated by start-up, so they teach nothing about rates
AI_SHARE = 0.1  # AI 大纲和校对在进度条里一共占一成（不按耗时算）
SPEECH_GUESS = 0.8  # share of a file assumed to be speech until detection has run


class Tracker:
    def __init__(self, keys, duration, cur, rates, clock):
        self.keys, self.cur, self.rates, self.clock = keys, cur, dict(RATES, **rates), clock
        self.rates["deepseek"] = min(self.rates["deepseek"], AI_RATE_MAX)
        self.t0 = clock()
        self.since = {}  # 每一步这一段开始干活的时间
        self.busy = {}  # 每一步之前几段干活的时间合计（AI 大纲和校对中间隔着 Qwen 复核）
        self.sim = None
        self.reused = set()  # 断点续跑时沿用上次结果的步骤：显示“沿用上次结果”，不拿来估算速度
        guess = duration * SPEECH_GUESS
        self.audio = {
            "extract": duration, "vad": duration, "qwen": guess, "qwen2": guess, "deepseek": guess, "moss": guess * 2,
            "mimo": guess, "whisper": guess, "scribe": guess, "bailian": guess, "gemini": guess, "grok": guess, "sensevoice": guess,
        }
        cur["lanes"] = [{"key": k, "name": k, "pct": 0, "state": "等待"} for k in keys]

    def predicted(self, key):
        return STARTUP[key] + self.rates[key] * self.audio[key]

    def set_audio(self, key, seconds):
        self.audio[key] = seconds

    def _lane(self, key):
        return next(x for x in self.cur["lanes"] if x["key"] == key)

    def set(self, key, pct, label=None):
        self.since.setdefault(key, self.clock())
        lane = self._lane(key)
        lane["pct"] = max(lane["pct"], pct)
        lane["state"] = label or f"{int(lane['pct'])}%"
        self._refresh()

    def hold(self, key):
        """这一步先停下（之后还会接着做），中间的时间不算它的。"""
        if key in self.since:
            self.busy[key] = self.busy.get(key, 0.0) + self.clock() - self.since.pop(key)

    def creep(self, key, target, seconds, label=None):
        """Eases towards target over about `seconds`, never reaching it, until a real update arrives."""
        self.sim = {"key": key, "base": self._lane(key)["pct"], "target": target, "seconds": max(0.2, seconds), "t": self.clock(), "label": label}

    def tick(self):
        s = self.sim
        if s:
            done = 1 - math.exp(-2 * (self.clock() - s["t"]) / s["seconds"])
            self.set(s["key"], s["base"] + (s["target"] - s["base"]) * done, s["label"])
        self._refresh()

    def finish(self, key, label="完成", learn=True):
        if key in self.reused:
            learn = False
            label = "沿用上次结果" if label == "完成" else label
        self.sim = None
        lane = self._lane(key)
        lane["pct"], lane["state"] = 100, label
        self.hold(key)
        taken = self.busy.get(key, 0.0)
        if learn and self.audio[key] >= LEARN_MIN_AUDIO:
            observed = max(0.0, taken - STARTUP[key]) / self.audio[key]
            self.rates[key] = self.rates[key] * 0.5 + observed * 0.5
        self._refresh()

    def weight(self, key):
        """进度条里每一步占的份量。AI 校对（大纲加逐句校对）固定占 AI_SHARE，其余按预计耗时分：
        AI 的耗时看网络和服务商，常常比本机识别还久，按时间算会让进度条在 AI 之前只走到一半。"""
        keys = [x["key"] for x in self.cur["lanes"]]
        if "deepseek" not in keys or len(keys) == 1:
            return self.predicted(key)
        rest = sum(self.predicted(k) for k in keys if k != "deepseek")
        return rest * AI_SHARE / (1 - AI_SHARE) if key == "deepseek" else self.predicted(key)

    def _refresh(self):
        lanes = self.cur["lanes"]
        # 进度条按份量走（AI 只占一成），剩余时间按真实的预计耗时算
        w_total = sum(self.weight(x["key"]) for x in lanes) or 1
        w_done = sum(self.weight(x["key"]) * x["pct"] / 100 for x in lanes)
        total = sum(self.predicted(x["key"]) for x in lanes) or 1
        done = sum(self.predicted(x["key"]) * x["pct"] / 100 for x in lanes)
        elapsed = self.clock() - self.t0
        # 份量会随真实的人声时长变化，进度条本身不往回走
        self.cur["pct"] = max(self.cur.get("pct", 0), min(100.0, w_done / w_total * 100))
        self.cur["elapsed"] = elapsed
        pace = min(2.5, max(0.5, elapsed / done)) if done > 3 else 1.0
        self.cur["remaining"] = (total - done) * pace if elapsed > 2 else None
