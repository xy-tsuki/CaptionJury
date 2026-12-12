"""程序能用的所有模型：用途、需要哪些文件、去哪里下载、CrispASR 怎么调用。

文件默认放在模型目录（store.MODELS_DIR）下，每个路径都可以在设置里手动改。
每个文件都记了 Hugging Face 仓库、大小和 SHA-256，从任何来源下载都能校验。
"""
import math
from pathlib import Path, PureWindowsPath

from . import platform

GITHUB_BACKUP = "https://github.com/xy-tsuki/CaptionJury/releases/download/models-v1/"
PART = 1_900_000_000  # GitHub Release 附件单个最大 2 GB，更大的文件在备份里分成编号的几卷


def _f(path, repo, size, sha256, rev="main"):
    """rev：Hugging Face 上的分支或提交号。上游会原地替换文件（同名、内容变了），SHA-256 就对不上，
    这时固定到当初记下 SHA-256 的那个提交。"""
    return {"path": path, "repo": repo, "size": size, "sha256": sha256, "rev": rev}


# role："main" 必装；"diarize" 只在区分说话人时需要；"backup" 是用户按语言勾选的备用模型，
# 多出一份识别结果给 DeepSeek 投票；"light" 是轻量模式换用的小主模型。
# vram：大约要多少显存（MiB，含对齐模型），runtime 选显卡时按它筛。
MODELS = {
    "qwen": {
        "label": "Qwen3-ASR 1.7B", "role": "main",
        "files": {"qwen_model": _f(r"Qwen3-ASR-1.7B\qwen3-asr-1.7b-q8_0.gguf", "cstr/qwen3-asr-1.7b-GGUF", 2506723200,
                                 "9851ab996591a2d0cb0efb216002764b509c86bd40c95e613d7b65b8e69c8a6e")},
        "desc": "主识别模型，中日混说都能听，带标点。", "vram": 4000,
    },
    "qwen06": {
        "label": "Qwen3-ASR 0.6B（轻量）", "role": "light",
        # 不进 GitHub 备份 models-v1（备份发布之后才加），只有 Hugging Face 和 hf-mirror 两个来源。
        # 上游 2026-12-08 重新量化了 q4_k（同名，669367968 字节），固定到之前的提交
        "files": {"qwen06_model": _f(r"Qwen3-ASR-0.6B\qwen3-asr-0.6b-q4_k.gguf", "cstr/qwen3-asr-0.6b-GGUF", 631026336,
                                   "f63771c02dfa486d9399d41ab6ab8cd2d8ca24e077cd32130ea1f67f4fd8dade",
                                   rev="58bd3202f835f46b24b17142cb503b0860c737a5")},
        "desc": "轻量模式用的小模型，内存和显存不够、或者只想快点出个草稿时用。比 1.7B 快，错字多一些。", "vram": 2000,
    },
    "sensevoice": {
        "label": "SenseVoiceSmall（无显卡轻量）", "short": "SenseVoice", "role": "light", "cpu": True,
        # 也能当备用模型（as_backup）：纯 CPU、不占显卡，错误和 Qwen 不同，适合投票；它自己当主模型时不再当备用
        "as_backup": True, "langs": ("zh", "ja"),
        # sherpa-onnx 转换的 int8 版，在本进程里跑（core/sensevoice.py），不走 CrispASR；不进 GitHub 备份
        "files": {"sensevoice_model": _f(r"SenseVoiceSmall\model.int8.onnx", "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
                                       239233841, "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
                  "sensevoice_tokens": _f(r"SenseVoiceSmall\tokens.txt", "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
                                        315894, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc")},
        "desc": "没有可用显卡时轻量模式用它代替 Qwen 0.6B：纯 CPU 快近十倍（10 分钟音频二三十秒），错字略多一点。", "vram": 0,
    },
    "aligner": {
        "label": "Qwen3 强制对齐", "role": "main",
        "files": {"aligner_model": _f(r"Qwen3-ForcedAligner-0.6B\qwen3-forced-aligner-0.6b-q8_0.gguf", "cstr/qwen3-forced-aligner-0.6b-GGUF", 985594624,
                                    "539df5dd0fe1721e378ac13bfac9a26b1260dafb62d892c518c1f21244762636")},
        "desc": "给 Qwen 的每个字标上时间，字幕时间轴靠它。",
    },
    "moss": {
        "label": "MOSS 说话人", "role": "diarize",
        "files": {"moss_model": _f(r"MOSS-Transcribe-Diarize\moss-transcribe-diarize-0.9b-q4_k.gguf", "cstr/MOSS-Transcribe-Diarize-GGUF", 1190110816,
                                 "1801a463daffd3c4f40d7178c75425fc75260362b6f2653815f0a16a508c932e")},
        "desc": "区分说话人，顺带写出一份文字供校对参考。",
    },
    "mimo": {
        "label": "MiMo-V2.5-ASR", "short": "MiMo", "role": "backup", "langs": ("zh", "ja"),
        # 这些语言里它单独听到、Qwen 没有的段落不插进字幕（日语字错率约 56%，单独听到的多半是乱字）
        "weak": ("ja",),
        "files": {"mimo_model": _f(r"MiMo-V2.5-ASR\mimo-asr-q4_k.gguf", "cstr/mimo-asr-GGUF", 4517988832,
                                 "12dbc7cc7a20c7add6ff00bf8b12bca1c46304e0100a5c5a6e74bdecfc57a306"),
                  "mimo_codec": _f(r"MiMo-V2.5-ASR\mimo-tokenizer-q4_k.gguf", "cstr/mimo-tokenizer-GGUF", 395594656,
                                 "3f3a903b10294ead4ef6a4afec035639fd2113b1d307d42f649a97cc85670e3f")},
        "desc": "中文备用，识别质量不错但很慢，偶尔漏掉一段开头的话。也能听日语，但日语里的汉字会写成简体字形，准确率不如 Whisper。",
    },
    "whisper": {
        "label": "Whisper large-v3", "short": "Whisper", "role": "backup", "langs": ("zh", "ja"),
        "files": {"whisper_model": _f(r"whisper\ggml-large-v3-q5_0.bin", "ggerganov/whisper.cpp", 1081140203,
                                    "d75795ecff3f83b5faa89d1900604ad8c780abd5739fae406de19f23ecd98ad1")},
        "desc": "中日都能当备用，速度快，错误和 Qwen 不同，适合投票；单独用时会凭空编句子。",
    },
    # 云端转写（core/cloud_asr.py）：不用下载，填了密钥就能用；不占显卡，和本机模型同时跑。cloud 是 cloud_asr.SERVICES 的编号
    "scribe": {
        "label": "ElevenLabs Scribe v3（云端）", "short": "Scribe", "role": "backup", "langs": ("zh", "ja"), "cloud": "scribe",
        "files": {},
        "desc": "云端转写，2026-12 实测最准（名言集字错率 3.74%），约 1.8 元/小时。中国大陆以外推荐；音频会上传到 ElevenLabs。",
    },
    "bailian": {
        "label": "阿里云百炼 qwen3-asr-flash（云端）", "short": "百炼", "role": "backup", "langs": ("zh", "ja"), "cloud": "bailian",
        "files": {},
        "desc": "云端转写，阿里的千问语音识别托管版，中国大陆直连，约 0.8 元/小时；密钥和「阿里云百炼」接口共用。音频会上传到阿里云。",
    },
    "gemini": {
        "label": "Google Gemini 3.8 Flash（云端）", "short": "Gemini", "role": "backup", "langs": ("zh", "ja"), "cloud": "gemini",
        "files": {},
        "desc": "云端转写，实测准确度和 Scribe 接近，约 0.9 元/小时（2027 年起翻倍）；密钥和「Google Gemini」接口共用。音频会上传到 Google。",
    },
    "grok": {
        "label": "xAI Grok Voice Transcribe 2.0（云端）", "short": "Grok", "role": "backup", "langs": ("zh", "ja"), "cloud": "grok",
        "files": {},
        "desc": "云端转写，xAI 的语音识别，约 0.7 元/小时，最便宜；2026-12 实测名言集字错率 6.57%，和百炼差不多。密钥在 console.x.ai 申请；音频会上传到 xAI。",
    },
}

BACKUPS = tuple(k for k, m in MODELS.items() if m["role"] == "backup" or m.get("as_backup"))
# 本机主模型（设置 asr_main）：qwen 是 Qwen3-ASR 1.7B 加对齐模型，sensevoice 是 SenseVoiceSmall（纯 CPU，不用运行库）。
# 统一内存小于 MAIN_MIN_GB 的 Mac 推荐 SenseVoice：8 GB 的 MacBook Neo 上 Qwen 0.6B 加对齐在 Metal 上就显存不足，
# 1.7B 更不用说（2026-12-10 实测，见 decisions）；多模型对照改用云端模型，不再在本机跑第二个大模型。
MAIN_MIN_GB = 16


def recommend_main(mem_gb=None, is_mac=None):
    mem = platform.memory_gb() if mem_gb is None else mem_gb
    mac = platform.IS_MAC if is_mac is None else is_mac
    return "sensevoice" if mac and mem and mem < MAIN_MIN_GB else "qwen"


LOW_MEMORY = recommend_main() == "sensevoice"
# 小内存的 Mac 默认用云端的 Gemini 做对照（中日都行，一个密钥），本机只跑 SenseVoice
DEFAULT_BACKUPS = {"zh": ["gemini"], "ja": ["gemini"]} if LOW_MEMORY else {"zh": ["mimo"], "ja": ["whisper"]}


SOURCES = {
    "hf": "Hugging Face（原始项目）",
    "mirror": "hf-mirror（中国大陆镜像）",
    "github": "本项目 GitHub 备份",
}


# CrispASR 运行库：从官方 GitHub Release 下载 zip，解压到数据目录。key 和设置里的 gpu_backend 一致（另有 "auto"）。
# backend 是传给 --gpu-backend 的值；min_driver 是 NVIDIA 驱动主版本下限，只用来在自动模式里筛候选（runtime.order）。
# CUDA 12.6 按 CUDA 12 的小版本兼容，驱动 528 以上就能用；CUDA 13 要 580 以上。
CRISPASR_RELEASE = "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.50/"


def _rt(label, short, dir_, desc, gpu, backend, path, size, sha256, min_driver=0):
    return {"label": "CrispASR 0.8.50 · " + label, "short": short, "dir": dir_, "desc": desc, "gpu": gpu,
            "backend": backend, "min_driver": min_driver, "file": {"path": path, "size": size, "sha256": sha256}}


WIN_RUNTIMES = {
    "cuda": _rt("CUDA 13", "CUDA 13", "crispasr-cuda13", "NVIDIA 显卡用，速度最快。需要 580 以上版本的显卡驱动。", True, "cuda",
                "crispasr-windows-x86_64-cuda13.zip", 569609379, "f26ded177372f584f87f2644340d94ece7346ce7b7b8bc4c068a09333bd6b120", 580),
    "cuda12": _rt("CUDA 12.6", "CUDA 12.6", "crispasr-cuda126", "较老驱动（528 以上）的 NVIDIA 显卡用，速度和 CUDA 13 相近。", True, "cuda",
                  "crispasr-windows-x86_64-cuda126.zip", 714189192, "51f3a55831fcc021eb4b7cfc096d1c876d0fd6b2c6ee8242072e3bec5ab15e34", 528),
    "vulkan": _rt("Vulkan", "Vulkan", "crispasr-vulkan", "AMD、Intel 显卡和核显用，NVIDIA 显卡也能用，比 CUDA 慢一些。", True, "vulkan",
                  "crispasr-windows-x86_64-vulkan.zip", 37063304, "ac6fbfd527d782d7b999a135721dd131d76b18016283256c842b8f12411b1978"),
    "cpu": _rt("CPU", "CPU", "crispasr-cpu", "没有可用显卡时用，比显卡慢很多。需要支持 AVX2 的 CPU（2013 年以后的大多数电脑）。", False, "cpu",
               "crispasr-windows-x86_64-cpu.zip", 9417729, "03565a3c60249ead81b6934f719af3ef09f48d28121d4231490db1c43522c53e"),
    "cpu_legacy": _rt("CPU Legacy", "CPU Legacy", "crispasr-cpu-legacy", "不支持 AVX2 的老电脑用，最慢。", False, "cpu",
                      "crispasr-windows-x86_64-cpu-legacy.zip", 8836447, "4f5d6ef087a6bd6ba5d88fcecb4485320a88c7b762aee1a4b856350484f39ba7"),
}
# Mac（苹果芯片）：官方的 macos-arm64 包，同一个程序带 Metal 和 CPU 后端，只用 Metal（统一内存，不会显存不够换 CPU）
MAC_RUNTIMES = {
    "metal": _rt("Metal", "Metal", "crispasr-metal", "苹果芯片的 Mac 用，在 GPU 上跑。", True, "metal",
                 "crispasr-macos-arm64.tar.gz", 18613233, "5a09eb645748a060a6c2c40e74df95ab61390374e2e11100889ce4cbc1b0fc97"),
}
RUNTIMES = MAC_RUNTIMES if platform.IS_MAC else WIN_RUNTIMES
# 运行库的下载来源：官方 GitHub，以及几个 GitHub 加速镜像（第三方服务，中国大陆下载快）。
# 镜像只是转发官方文件，下完一样按 SHA-256 校验，内容对不上就删掉重下，不会装上被改过的文件。
RUNTIME_SOURCES = {
    "official": "CrispASR 官方 GitHub",
    "ghfast": "ghfast.top 加速镜像（中国大陆）",
    "ghproxy": "gh-proxy.com 加速镜像（中国大陆）",
    "ghproxynet": "ghproxy.net 加速镜像（中国大陆）",
}
GH_PROXIES = {"ghfast": "https://ghfast.top/", "ghproxy": "https://gh-proxy.com/", "ghproxynet": "https://ghproxy.net/"}
for _r in RUNTIMES.values():
    _r["file"]["url"] = CRISPASR_RELEASE + _r["file"]["path"]


def default_paths(models_dir):
    """每个模型文件的配置键 -> 默认路径。"""
    # 清单里的路径按 Windows 写法（反斜杠），拆开再拼，Mac 上才是子文件夹而不是带反斜杠的文件名
    return {key: str(Path(models_dir).joinpath(*PureWindowsPath(f["path"]).parts))
            for m in MODELS.values() for key, f in m["files"].items()}


def installed(cfg, name):
    """本机模型：文件都在；云端转写：保存了密钥。"""
    if MODELS[name].get("cloud"):
        from . import cloud_asr  # 放在这里：cloud_asr 经 store 反过来要用 models
        return cloud_asr.ready(MODELS[name]["cloud"])
    return all(Path(cfg[key]).is_file() for key in MODELS[name]["files"])


def urls(f, source):
    """从某个来源下载一个文件要用的 URL，按顺序排列（只有 GitHub 分卷时才有多个）。"""
    if "url" in f:  # 运行库：官方地址，或者加速镜像前缀加官方地址
        return [f["url"]] if source == "official" else [GH_PROXIES[source] + f["url"]]
    name = PureWindowsPath(f["path"]).name
    if source == "hf":
        return [f"https://huggingface.co/{f['repo']}/resolve/{f.get('rev', 'main')}/{name}"]
    if source == "mirror":
        return [f"https://hf-mirror.com/{f['repo']}/resolve/{f.get('rev', 'main')}/{name}"]
    if source == "github":
        n = math.ceil(f["size"] / PART)
        return [GITHUB_BACKUP + name] if n == 1 else [f"{GITHUB_BACKUP}{name}.{i:03d}" for i in range(1, n + 1)]
    raise KeyError(source)


def light_model(cfg, gpu):
    """轻量模式的主模型：用不上显卡（或没装 Qwen 0.6B）时用 SenseVoiceSmall，否则 Qwen 0.6B。都没装时返回 None。

    显卡上两者差不多快，Qwen 0.6B 更准；纯 CPU 上 SenseVoice 快近十倍（见 core/sensevoice.py）。"""
    from . import sensevoice  # 放在这里：只有轻量模式才要检查 sherpa-onnx
    sv = installed(cfg, "sensevoice") and sensevoice.available()
    q = installed(cfg, "qwen06")
    if sv and (not gpu or not q):
        return "sensevoice"
    return "qwen06" if q else None


def sensevoice_main(cfg):
    """设置里本机主模型选了 SenseVoice，并且已经装好、能用。"""
    from . import sensevoice
    return cfg.get("asr_main") == "sensevoice" and installed(cfg, "sensevoice") and sensevoice.available()


def size(name):
    return sum(f["size"] for f in MODELS[name]["files"].values())


def args(cfg, name):
    """让 CrispASR 使用这个模型的命令行参数。"""
    if name == "qwen":
        return ["--backend", "qwen3-1.7b", "-m", cfg["qwen_model"]]
    if name == "qwen06":
        return ["--backend", "qwen3", "-m", cfg["qwen06_model"]]
    if name == "mimo":
        return ["--backend", "mimo-asr", "-m", cfg["mimo_model"], "--codec-model", cfg["mimo_codec"]]
    if name == "whisper":
        return ["--backend", "whisper", "-m", cfg["whisper_model"]]
    if name == "moss":
        return ["--backend", "moss-diarize", "-m", cfg["moss_model"]]  # -n（最多输出多少 token）按窗口长度在流水线里给
    raise KeyError(name)


def backups_for(cfg, lang):
    """用户为这种语言勾选、并且已经装好的备用模型，按固定顺序排列。"""
    picked = (cfg.get("backups") or DEFAULT_BACKUPS).get(lang, [])
    return [k for k in BACKUPS if k in picked and lang in MODELS[k]["langs"] and installed(cfg, k)]
