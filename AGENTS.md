# 字幕对照组（英文 CaptionJury，日文 字幕くらべラボ；仓库 xy-tsuki/CaptionJury）

原名「听写 / Tingxie」，2026-11-13 改名。数据目录从 `%LOCALAPPDATA%\Tingxie` 搬到 `%LOCALAPPDATA%\CaptionJury`，程序启动时自动迁移（`store.migrate`，设置里写死的旧路径一起改），代码里只有这一处还认旧名；对外文档（README、界面、安装包）不再提旧名。安装包的 `AppId`（一串 GUID）没变，按升级处理。本地开发目录 `E:\Documents\Tingxie` 暂未改名。

## 项目是什么
Windows 桌面工具：把中日混说的视频或音频转成带时间轴的字幕（SRT / ASS / VTT / TXT）。在本机 GPU 上跑语音识别，再由大语言模型对照几份识别结果校对（默认 DeepSeek，也可以换别家接口，或者复制给用户订阅的 Agent）。用户自己用，暂未发布。
目标用户和分阶段计划见 `docs/roadmap.md`：视频创作者优先，其次是字幕组、会议和课程记录。

## 技术栈
- Python 3.11，界面用 pywebview（WebView2 窗口）加一个本机 HTTP 服务；前端是原生 HTML / CSS / JS，没有构建步骤。
- 语音识别通过 CrispASR 0.8.50（ggml；CUDA 13、CUDA 12.6、Vulkan、CPU、CPU Legacy 五个版本，按需下载）的命令行调用：
  - 主模型 Qwen3-ASR 1.7B q8_0，配 Qwen3-ForcedAligner 0.6B 出字级时间戳；轻量模式换成 Qwen3-ASR 0.6B q4_k（可选下载，不在 GitHub 备份 models-v1 里）；
  - 备用模型（用户按语言勾选，可多选）：MiMo-V2.5-ASR q4_k（中日，日语较弱：汉字写成简体字形，字错率约 59%，Whisper 约 17%）、Whisper large-v3 q5_0（中日）。Parakeet CTC 1.1B ja 试过，日语字错率约 46%，已去掉（见 decisions）；
  - 云端转写（也当备用模型勾选，填了密钥就能用，不占显卡）：ElevenLabs Scribe v3、阿里云百炼 qwen3-asr-flash、Google Gemini 3.8 Flash、xAI Grok Voice Transcribe 2.0（`core/cloud_asr.py`）；实时转写也可以改用云端流式识别：ElevenLabs Scribe v3 Live、百炼 qwen3-asr-flash-realtime、Grok Voice Transcribe 2.0（`core/live_cloud.py`，WebSocket 用标准库自己写的 `core/ws.py`，不加依赖）；
  - 说话人区分：MOSS-Transcribe-Diarize 0.9B q4_k。
- 校对：OpenAI 兼容格式的 chat/completions 接口（预置 DeepSeek、OpenAI、通义千问、Kimi、智谱、硅基流动、OpenRouter、Gemini、Claude，也可以填自定义地址），用 httpx 直接调用，设置里可以加好几个；免费大模型（硅基流动 GLM-4-9B、智谱 glm-4-flash）；或者"复制给 Agent"：程序给出提示词，用户粘贴回复。翻译另有谷歌网页接口、微软 Azure 翻译和百度翻译。
- 音频处理：ffmpeg。实时转写录音用 PyAudioWPatch（带 WASAPI loopback 的 PyAudio 分支），重采样和混音用标准库 audioop（3.13 会去掉，升级 Python 时要换）。
- 分词（只用来决定字幕在哪里断行）：中文 jieba 0.42.1，日语 TinySegmenter 0.4。
- 密钥用 Windows DPAPI（pywin32 的 win32crypt）加密保存。

## 目录结构
- `app.py`：程序入口。启动本机 HTTP 服务和 WebView2 窗口，`Api` 类是前端可调用的全部接口。
- `core/version.py`：版本号。发版时改这里，tag 必须是 `v` 加这个版本号。
- `packaging/`：打包和安装包。`build.ps1` 是唯一的构建入口（本机和 CI 共用）；`captionjury.spec` 是 PyInstaller 配置；`installer.iss` 是 Inno Setup 安装包脚本；`collect_licenses.py` 收集第三方许可证；`make_icon.py` 生成 `icon.ico`；`release-notes.md` 是 Release 说明模板。
- `core/pipeline.py`：任务队列和整条流水线（抽音频 → 检测人声 → 切块 → MOSS → Qwen → 断句 → 备用模型 → AI 大纲 → Qwen 复核 → AI 校对 → 写字幕），也负责调用 crispasr.exe。
- `core/bench.py`：本机测速。用最近一个任务的 30 秒音频，比较能用的运行库，最快的存进设置 `bench`，自动模式把它排第一。
- `core/runtime.py`：挑选运行库和显卡。自动模式按显卡和驱动排候选，用 `crispasr --diagnostics` 确认枚举到了 GPU；跑任务失败时判断是不是运行库或显卡的问题（`failure`）。
- `core/models.py`：模型清单。每个模型的用途、所需文件（含 Hugging Face 仓库、大小、SHA-256）、默认路径、下载来源、CrispASR 参数，以及每种语言用哪些备用模型。加新模型从这里开始。
- `core/download.py`：模型和运行库下载器。断点续传、SHA-256 校验、失败自动换源；GitHub 备份里超过 2 GB 的文件分卷下载；运行库 zip 下完后解压到数据目录。可以暂停（保留 .part，继续时接着下）和取消（删掉下了一半的文件）；界面在 `#downloads` 页。
- `core/chunks.py`：把音频切成约 30 秒、长度均匀的块，前后重叠，每块只"拥有"切点之后的部分。
- `core/sentences.py`：按字级时间戳把各块的结果拼成全文，再按标点和停顿全局断句；把其他模型的文字按句对齐挂上去。
- `core/speakers.py`：把 MOSS 的说话人编号按文字对齐到 Qwen 的每个字上。
- `core/engines.py`：可选的 AI 和翻译服务（「引擎」）。编号 `api:<id>`（设置里加的接口，`cfg["apis"]`）、`free:<服务商>`（免费大模型）、`agent`、`google` / `microsoft` / `baidu`；`choices` 给各处下拉框，`make_chat` / `make_mt` 建客户端，`apply_proof` 把 `proof_engine` 展开成旧的 `proof_mode` / `proof_provider` 等字段，`migrate` 把旧设置换成接口列表。
- `core/cloud_asr.py`：云端转写（Scribe v2 / 百炼 qwen3-asr-flash / Gemini 3.8 Flash）。`SERVICES` 是模型编号 → (密钥文件名, 模型名, 默认地址)，密钥和同一家服务商的校对接口共用（`keys\elevenlabs.key`、`qwen.key`、`gemini.key`），设置里加过同一家的接口时用那个接口的地址；`transcribe` 发一段 wav 返回文字。
- `core/usage.py`：AI 用量和估算费用。`Meter` 挂在 `Chat` 上（`chat.meter` / `chat.purpose`）按服务商、模型、用途记 token（含命中缓存的），`summary` 存进 `job["usage"]`，`merge` 合并转写和之后翻译的；价格 `PRICES`（元 / 百万 token，设置 `prices` 可改）；按音频时长计费的云端转写用 `add_audio` 记秒数，价格在 `AUDIO_PRICES`（元 / 秒）。
- `core/deepseek.py`：校对 AI 的全部逻辑（文件名是历史原因）。服务商清单 `PROVIDERS`、接口客户端 `Chat`、大纲和术语提取、分批并发校对、对输出的结构校验和内容校验，以及 Agent 方式用的 `prompt_text` / `parse_reply` / `check_shape`。
- `core/progress.py`：按历史运行时间估算进度和剩余时间。进度条里 AI 大纲和校对一共固定占一成（`AI_SHARE`，AI 耗时看网络，按时间算会让进度条在 AI 之前只到一半），剩余时间仍按真实的预计耗时算。等用户粘贴 Agent 回复时和暂停一样停住计时（`Queue._hold`），AI 大纲和校对之间的 Qwen 复核不算 AI 的时间（`Tracker.hold`）；以前这两段都算进了 AI，学到的 AI 速度偏大，所以读取时不超过 `AI_RATE_MAX`。
- `core/subtitles.py`：把句子排成字幕条并写出各种格式，包括双语（`render` / `units`）和只要译文。
- `core/words.py`：分词。`bounds(text)` 返回词的分界（有假名用 TinySegmenter，否则 jieba），库不能用时返回 None，断行退回按字形猜的规则；启动时 `warm()` 在后台读 jieba 词典。
- `core/lines.py`：校对页按每条字数把长句拆成一条条，换字数时拼回再拆（译文跟着拼回、重新分段）；校对页手动合并两条（`join`）、把一条拆成两条（`cut`）。
- `core/translate.py`：翻译（中译日、日译中）。哪些句子要翻（`pick`）、需要重翻的判断（`stale`）、译文分段（`split_parts` / `place`）、免费接口（`Google`、`Baidu`）和术语占位符（`protect` / `restore`）、校对 AI 翻译的提示词和校验（`SYSTEM`、`ai`、`check_items`），以及翻一个任务的 `run`。后台线程和 Agent 粘贴在 `app.Translator`。
- `core/live.py`：实时转写（issue #8）。`AsrServer` 起 `crispasr --server` 常驻进程；`Session` 管录音 → 切段 → 识别 → 显示，结束后 `to_job` 存成普通任务。`core/live_audio.py`：按音量的人声检测和切段（`Segmenter`，不依赖录音库）、音源列表和多音源录音混音（`Capture`）。`core/live_ai.py`：实时的 AI 层（`LiveAI`：即时译文、定稿（修正 + 翻译）、纪要）。`core/live_cloud.py`：实时的云端识别（`Stream`：一条流式连接，推录音、收草稿和定稿、断线重连）。`core/ws.py`：只用标准库的最小 WebSocket 客户端。
- `core/winpos.py`：悬浮窗按物理像素摆放（混合缩放的多屏下不经过 pywebview 的坐标换算），`place` 是可单测的纯函数。
- `core/store.py`：配置、加密密钥和任务文件，全部在 `%LOCALAPPDATA%\CaptionJury`（可用环境变量 `CAPTIONJURY_HOME` 改位置；设了它就不做旧目录迁移）。
- `ui/`：前端页面（`ui/vendor/` 是导图用的第三方库 markmap-view 和 d3，带许可证；首次运行引导、新建、进度、校对和逐句对照各模型结果、历史记录、设置）。左侧导航，没有构建步骤；颜色变量都在 `app.css` 开头，字幕状态（一致 / 已确认 / 已修正 / 存疑 / 初稿）在列表、筛选和时间轴上用同一套颜色。
- `ui/guide.js`：「怎么获取密钥？」教程弹层。`GUIDES` 是每家服务商的推荐语、价格和分步教程（注册 → 实名或充值 → 创建密钥 → 复制 → 粘贴到哪一栏），`GUIDE_PICK` 是按地区（中国大陆 / 以外）和用途（`proof` 服务商接口、`free` 免费大模型、`cloud` 云端转写）推荐哪几家。任何带 `data-guide="用途[:服务商]"` 的按钮都打开它；带 `data-ext` 的链接经 `Api.open_url` 用系统浏览器打开（`app.open_ok` 只放行 https）。链接和价格是 2026-12-02 按官方页面核实的，官方改版时改这里。
- `tests/`：单元测试和各种手动检查脚本，见下面"常用命令"。
- `参考稿_*.txt`：测试视频的人工校对稿，用来算字错率。内容是私人录音，只放在本机，不进仓库（已写进 .gitignore）。

## 常用命令
命令里的 `PY` 指 `%LOCALAPPDATA%\CaptionJury\venv\Scripts\python.exe`（开发用的虚拟环境，第一次用 `python -m venv %LOCALAPPDATA%\CaptionJury\venv` 建好，再 `PY -m pip install -r requirements.txt`）。
- 开发运行：`PY app.py`。需要图形界面；运行库和模型可以在程序的引导页下载，也可以在设置里指向已有文件。
- 构建安装包：`powershell -ExecutionPolicy Bypass -File packaging\build.ps1`，输出 `build\installer\CaptionJury-Setup-<版本>.exe`。需要 Python 3.11 和 Inno Setup 6.5 以上；本机没有 Inno Setup 时加 `-SkipInstaller` 只出 `build\dist\CaptionJury\CaptionJury.exe`（目录结构和安装后一样，可以直接运行）。
- 发版：改 `core/version.py` → 合并到 main → 推送 `vX.Y.Z` tag，`.github/workflows/release.yml` 会构建安装包并发 Release。在 Actions 页面手动运行同一个流程只构建、不发版，安装包在构建产物里，用来发版前试装。
- 语法检查：`PY -m compileall -q app.py core tests`
- 单元测试（不需要模型和网络）：`PY tests/speakers_unit.py`、`PY tests/deepseek_unit.py`、`PY tests/backups_unit.py`、`PY tests/download_unit.py`、`PY tests/extras_unit.py`、`PY tests/align_unit.py`、`PY tests/runtime_unit.py`、`PY tests/resume_unit.py`、`PY tests/migrate_unit.py`、`PY tests/translate_unit.py`、`PY tests/translate_app_unit.py`、`PY tests/live_unit.py`、`PY tests/winpos_unit.py`、`PY tests/live_ai_unit.py`、`PY tests/live_cloud_unit.py`、`PY tests/rename_unit.py`、`PY tests/engines_unit.py`、`PY tests/open_url_unit.py`、`PY tests/regroup_unit.py`（`translate_unit` 和 `translate_app_unit` 是翻译和双语导出，假的翻译接口；`translate_app_unit` 自己用临时数据目录）
- 字错率：`PY tests/cer.py 参考稿_VID_1001.txt 结果.srt [job.json ...] [-v]`
- 按读音的字错率（写法不同、读音相同不算错，日语内容用这个）：`PY tests/cer_kana.py 参考稿.txt 结果.srt job.json [-- 参考稿2.txt 结果2 ...] [-v]`，多段时给出加权合计。需要另装 `pykakasi`（不进 requirements.txt）。宣传和比较用的精度数字以它为准。
- 需要本机模型的检查（不进 CI）：
  - `PY tests/e2e.py 音频 zh 1`：真模型加本地假校对接口跑完整流程（`AGENT=1` 改走复制给 Agent，脚本自己粘贴假回复，`DIARIZE=1` 开启说话人区分，`BACKUPS='{"zh": ["mimo", "whisper"]}'` 指定备用模型）；
  - 这些脚本用临时数据目录，通过 `tests/local_models.py` 沿用本机设置里的模型路径；
  - `PY tests/live_check.py 音频 [zh|ja|mix] [倍速]`：把文件当成录音按实时速度喂给实时转写，打印每段延迟，最后存成任务；`PY tests/overlay_check.py`：用假数据打开悬浮字幕窗（要图形界面，不要模型）；
  - `PY tests/speaker_run.py`、`tests/pause_check.py`、`tests/window_check.py`、`tests/ui_server.py`。
- 会把数据发给设置里的校对接口的脚本（每次先问用户）：`tests/real_deepseek.py`、`tests/proof_only.py`。
- lint：目前没有配置。

## 架构要点
- **切块**：Qwen 常漏掉块开头的话，所以每块从切点前 3 秒开始，但只保留切点之后的字（按字级时间戳判断归属），全文拼好以后再统一断句。切点放在目标长度附近最安静的 300 毫秒。断句后，前一句没有句末标点、同一个人停顿不到 0.3 秒就接着说的，合成一句（合起来不超过 28 字，`sentences.merge_fragments`）：这类切口多半来自说话人编号短暂跳动。
- **四种模式和两个开关**：新建页让用户选模式（`cfg["mode"]`）：轻量（主模型换成 0.6B，两个开关和说话人区分都关，只导出 TXT 时连对齐也省掉；`Queue.main` / `Queue.align`）、快速（两个开关都关）、精准（都开，默认）、自定义（自己勾）；前端按模式算出两个开关再调 `start`，旧设置没有 `mode` 时按开关推出来（`store.load_config`）。选了模式但缺校对 AI 密钥或备用模型时，新建页直接提示。新建页的"多模型对照"（`compare`）只决定跑不跑备用模型；"AI 精度优化"（`opt`）决定跑不跑 AI 大纲、Qwen 复核和 AI 校对。两个可以单开，任务里分别记成 `job["compare"]` 和 `job["opt"]`；旧任务没有 `compare` 字段，按 `opt` 算。新建页不选字幕格式：转写完自动写出的字幕沿用上次在导出菜单里选的格式（`cfg["formats"]`，导出时存），好让词库框不用滚动就能看到。
- **多份结果**：每句可能有好几份文字：`qwen`（主结果）、`qwen2`（换了切点再识别一遍，带术语提示，AI 精度优化时才有）、`moss`，以及每个启用的备用模型各一个字段（`mimo` / `whisper` / 云端的 `scribe` / `bailian` / `gemini`，多模型对照时才有；旧任务里可能还有 `parakeet`，校对页照样显示）。校对 AI 按多数一致来纠错。校对页有几份就列几份给用户对照（名单来自 `config()['backup_names']`）。
- **云端备用模型**：`models.MODELS` 里带 `cloud` 的条目，`files` 为空，`installed` 看有没有密钥。设置页把它们放在第一栏「API 接口」（和服务商接口、免费大模型一起，各家的密钥都在这一栏；以前叫「校对 AI」），「本地模型」一栏只放本机模型。流水线先在后台线程里把每个句组切成 wav 发出去（`Queue._cloud`，同时 `CLOUD_PAR` 段），和本机备用模型同时跑，最后再挂到句子上；结果按段的起止时间存在 `out_<名字>.json`，接着跑时不重复发（不重复花钱）。出错的段留空写警告，不让任务失败。几份写法都不一致时默认先取云端的（`sentences.EXTRA_ORDER`）。花费记进 `job["usage"]`（用途 `asr`）。
- **字幕状态**：`ok` 一致、`keep` 已确认、`fix` 已修正、`ask` 存疑、`raw` 初稿。任何条目用户改过文字（手动填写或采用某个写法）或点了"标为已确认"，就变成 `keep`（以前只有存疑的会变，校对已修正、初稿的条目没法标记）。
- **历史记录**：历史页改任务名后，源文件是用户自己的视频或音频、名字不一样时弹窗问要不要一起改（`store.source_rename_target` / `Api.rename_source`，用同一文件的其他任务跟着改 `source`；实时转写的录音改任务名时已经自动一起改）。导出菜单里有「导出时去掉标点」「字幕前面带说话人」（`exportOpts`，只影响导出的文件）。`store.list_jobs` 读每个任务的 job.json 做概要；删除只删任务目录（`store.delete_job`），不动源文件和导出的字幕，正在跑的任务不能删。名字旁的笔可以改名（`store.rename_job`）：改的是 `job["name"]`（扩展名沿用），历史页显示、导出字幕的文件名（`subtitles.export` 用它的文件名、仍写在源文件旁边）和交给 AI 的标题都跟着变，导出过的路径（`exports`）清掉。源文件是实时转写的录音（数据目录的 `recordings\`，`store.REC_DIR`）时录音文件一起改名，用这份录音的其他任务（从它重新转写的）`source` 跟着改，重名时报错；用户自己的视频和音频不改名。实时转写的录音名是时间码，主要靠它改成能认的名字。历史页的列按列表实际宽度（container query）逐步收起「处理」「时间」「时长」，缩放比例大时文件名那一栏也留得下。
- **逐字时间对不上时**：Qwen 漏听一段时，对齐模型会把一串字的时间堆在同一点（常是块开头的 0 秒）。连续 3 个以上长度为 0、时间相同的词当作没有时间（`sentences._collapsed`），这些字按每字 0.2 秒排在最近的有时间的字旁边，任务里加一条警告提醒检查。
- **Qwen 漏掉的段落**：其他模型（Qwen 复核、备用模型、MOSS）的文字按句切分时，对不上任何 Qwen 句子的部分不丢，按字数估个时间，插到前后两句之间，Qwen 一栏为空、标成存疑，默认采用几份写法里一致最多的那份（`sentences.place_extras`）。不让模型重听，多出来的由用户删。前后两句空隙不到 0.5 秒、少于 2 个有效字或只有语气词的不插；只有在这种语言上不可靠的模型（`models.MODELS` 里的 `weak`，目前是日语的 MiMo）听到的也不插；大部分字已在前后各两句出现过的（MOSS 会把同一段听写两遍）、只有 Whisper 听到的客套话（`WHISPER_JUNK`）不插；插入的段落最长 6 秒。这类重复多半出在 Qwen 切块交界处，别的模型的时间和 Qwen 对不齐：开了 AI 校对时，校对前由 `sentences.absorb_repeats` 并进对得最多的那句（记在 `alts`），作为“另一遍”写法交给 AI；不开时直接丢弃。开了 AI 校对时，剩下的补插段在校对前插入（带 `extra` 标记，交给 AI 时是 `only_others`），由 AI 并进前后句、保留或删掉；AI 没动的保持存疑。不开 AI 校对时在最后插入。
- **校对 AI 的几种方式**：设置里的 `proof_engine` 选一个引擎（`core/engines.py`）：`api:<id>`（设置里加的某个接口，可以加好几个，名字自己起或按地址认出服务商）、`free:<服务商>`（免费大模型）或 `agent`（复制给 Agent）。读设置时 `engines.apply_proof` 展开成 `proof_mode`（`api` / `agent`）、`proof_provider`、`proof_url`、`proof_model`、`proof_key`，下面的代码照旧用这几个字段；存设置时旧字段的改动由 `store._proof_changes` 换回接口列表。翻译、实时的各项也从同一份 `engines.choices` 里选。
  - 接口方式：`proof_provider` 选服务商，`proof_url`、`proof_model` 是地址和模型；模型列表从接口的 `GET /models` 取。有的接口不认 `response_format`、`temperature` 或 `max_tokens`，报错时去掉那个参数重试，并记住（`Chat.drop`）。密钥按服务商分开保存：DeepSeek 沿用原来的 `deepseek.key`，其他在 `keys\<服务商>.key`，自定义地址的接口是 `keys\custom<id>.key`。旧设置里的 `deepseek_url` / `deepseek_model` 读设置时改名。
  - Agent 方式：流水线线程停在 `Queue._wait_agent`，任务状态里有 `current["agent"]`（`k` 每次不同，`step` 是 `outline` 或 `proof`）；进度页拿 `agent_prompt` 显示提示词，用户粘贴后 `agent_submit` 先在 app 里解析和检查格式，不对直接告诉用户，对了才交给流水线。全文一次给完（不分批），结构不对的条目不追问、直接丢掉；可以跳过大纲或校对。等粘贴的时间不计入速度统计。
- **AI 用量**：流水线（`Queue.meter`）、校对页翻译和实时转写都用 `usage.Meter` 记每个请求的 token，合计存在 `job["usage"]`；历史页条目一栏显示估算花费，悬停看 token 数。目标是每 5000 字的稿子转写、翻译、校对加起来一块钱左右。
- **校对 AI 的输出不直接信任**：结构不合法的条目（编号不相邻、跨说话人合并、删掉有内容的句子）会打回重写一次，还不行就丢掉；内容和各份识别结果对不上的条目不丢，而是标成存疑并写明原因，交给用户选。reason 为空表示只调整断句，这时改了字（去掉标点后和原文不一致）也打回重做一次，最后还这样就照用但标成存疑（`deepseek.silent_change`）。改写后的字和原来对不上一半以上（多半是把乱字整句改成正确的说法）时，照用 AI 的文字、时间在整组里按字数均摊，标成存疑（`sentences.rough_edit`）。提示词要求逐对检查相邻句：没说完的合并，分界不在自然停顿处的一起列出、用换行重新分成两条，不留三四个字的半句碎片。
- **任务词库**：新建页的词库框只对这次转写生效，`Queue._one` 把它并进 `cfg["glossary"]`（设置里的术语表），所以 Qwen 提示、大纲、校对和校验都会用到；任务里记成 `job["terms"]`。词库可以导入多个 txt（首尾相连）、保存成 txt，也可以在 `#terms` 页让 AI 生成（`deepseek.terms_prompt` / `make_terms`，Agent 方式要求回纯词表，`clean_terms` 去掉编号和重复）。
- **源文件名是专有名词的依据**：文件名（不含扩展名）作为 `title` 交给大纲和校对，里面常有主播名、作品名；校验修改时文件名和术语表里的字算作有依据。
- **大纲放在备用模型之后**：大纲的输入除了 Qwen 的文字，还附上备用模型和 MOSS 写法不同的地方，便于认出专有名词；找到的词作为提示交给 Qwen 复核。
- **Qwen 的上下文提示**要写成一句话。写成词表时，Qwen 会把它原样读出来；近乎静音的块还会把提示读出来，所以有 `_echoes` 过滤。提示最多 `HINT_MAX`（40）个词：试过近 300 个词，Qwen 并没有因此写对，反而带偏读音相近的话；完整词库只交给 AI。
- **模型下载**：每个文件有三个来源：Hugging Face 原始仓库、hf-mirror（中国大陆镜像）、本项目 GitHub Release（发布附件）备份 `models-v1`。先下到 `.part`，大小和 SHA-256 都对上才改名成正式文件，所以半截文件不会被当成已安装。
- **安装版和数据分开**：程序装在 `%LOCALAPPDATA%\Programs\CaptionJury`（只为当前用户）或 Program Files（所有用户），里面只有 exe、依赖、自带的 FFmpeg 和许可证；运行库、模型、设置和任务都在数据目录，升级和卸载不会动它们（卸载时会问要不要删）。打包后 `sys._MEIPASS` 指向界面文件所在目录，`store.load_config` 在配置里的 ffmpeg 还是默认值时改用自带的那份。
- **首次运行引导**：运行库或必装模型缺一个，启动时就进 `#setup` 页。运行库从 CrispASR 官方 Release 下载 zip（`models.RUNTIMES`，固定版本和 SHA-256），按 `nvidia-smi` 查到的驱动版本推荐（`runtime.recommend`）。设置一律存成自动，下载哪个由用户选。
- **校对页按导出的样子拆好**：任务结束时和打开任务时（`app.Api.job`），`lines.ensure` 按 `job["line_max"]` 把长句拆成一条条（`job["split"]` 记着按哪种字数拆的），每条有自己的文字、`qwen`、`ct`、时间和各模型的写法（`sentences.cut_at` 按位置切），同一句拆出来的几条 `src` 相同，第一条的 `full` 存着各模型的整句写法。换每条字数时先拼回原句（状态取最需要注意的那个），再按新字数拆；拼回时各条手动改过的内部时间会丢掉。用户把一条改长了，导出时照样再拆，校对页在拆开处画一条竖线（`subtitles.breaks`）。
- **翻译和双语字幕**（issue #6）：只做中译日、日译中，在校对页点「翻译」时做（不在转写流水线里），用的是校对好的文字。
  - 目标语言记在 `job["tr_lang"]`：`zh`、`ja` 或 `mutual`（中日互译，默认：日语句子翻成中文、中文句子翻成日语，每条都是双语；`translate.target_of`，`run` 按目标分成两份各跑一遍，复制给 Agent 时要粘贴两次；两种目标各存一份专有名词译法）。翻成某一种语言时逐句看语言（有假名就是日语，否则看 `lang`），已经是目标语言的句子不送翻译，`tr_st` 记成 `keep`，导出双语时只出一行。
  - 译文存在每条字幕上：`tr` 是这一条对应的那段，`tr_by` 翻译方式，`tr_st`（ok / ask / keep / user），`tr_src` 翻译时整句原文的指纹，`tr_why` 存疑原因；分不开时整句挂在第一条上、这句每条带 `tr_whole`。原文改了（指纹对不上、只改标点不算）就是需要重翻，`Api.job` / `Api.cuts` 每次现算（`tr_stale`，不存）。
  - 翻译方式 `tr_engine`：`proof` 跟着校对 AI，或者直接是 `engines` 的编号（某个接口、免费大模型、`agent`、`google` / `microsoft` / `baidu`；`app.tr_eid` 换算，旧值 `llm` 换成 `free:<tr_llm_provider>`）。AI（接口和 Agent）带上大纲、词库和源文件名，按原文拆出的条数分段；结果按句存在 `ai_translate.json` 里（键是 `translate.row_key`：原文、分段、说话人加上目标语言、源文件名、大纲、词库和模型，不含编号和前后文），每翻完一批就存、报一次进度，中途取消接着用；「全部重新翻译」（`fresh`）不沿用。要分好几批时先让 AI 从全文定好专有名词的译法（`translate.names`，`NAMES_SYSTEM`），作为 `names` 交给每一批，也存在缓存里，原文没变就沿用）；`google` 谷歌网页接口（不用密钥）；`microsoft` 微软 Azure 翻译官方接口（`translate.Microsoft`，密钥和区域两行存在 `keys\mstr.key`，每月 200 万字免费；不用 Edge 的免费网页接口：要冒充浏览器）；`baidu` 百度翻译（APP ID 和密钥两行一起经 DPAPI 存在 `keys\baidutr.key`）；免费大模型（`translate.FREE_LLM`：硅基流动 GLM-4-9B-0414、智谱 glm-4-flash-250414，`engines.chat_cfg` 换掉服务商、地址和模型，走和校对 AI 一样的提示词，每批 `LLM_BATCH` 句）。AI 译文过一遍 `translate.bad_translation`（原样抄回、短得离谱、混着 JSON 字符、语言不对），不对的再要一次，还不对就算没翻；一批始终解析不了只丢这一批，没拿到的再分小批、最后逐句补翻，全部失败才报错；沿用缓存时没翻成的照样补。AI 的分段拼起来和整句差几个字的按字对回整句（`fit_parts`，以整句为准，差太多的不要）。拆成几条的句子没给对分段的，专门再要一次分段（`ai_parts`），还不行 `force_parts` 在比例位置附近按词的分界硬切（几个切点一起挑，规则见 decisions），只有字比条数还少才整句挂第一条（`tr_whole`）。谷歌和百度把词库里的词换成 `{0}` 占位符，翻完换回，没保住的标成存疑。谷歌接口用标准库 urllib 发 POST（`translate.StdClient`）：httpx 的请求会被判成机器人、返回 429。选这几家的理由见 decisions。
  - `app.Translator` 在后台线程里翻任务的一份副本，翻完重新读最新的任务，只把几条编号和原文都没变的句子写回去，所以翻译期间用户在校对页的修改不会被盖掉。进度通过 `Api.status()["translate"]` 轮询。
  - 校对页「最终字幕」旁边：原文改过、译文跟不上时出现「原文改了 · 更新译文」按钮（还没翻的是「翻译这一句」），改完原文也会弹提示；点了只重翻这一句（`startTr({ids})`）。
  - 导出：`job["tr_export"]`（orig / both / tr）、`tr_top`（译文在上）、ASS 译文字号 `tr_size` 和颜色 `tr_color`。双语文件名是「视频名.双语.srt」，只要译文是「视频名.中文.srt」，原文的文件名不变。
- **改出入点**：只在校对页底部时间条上改（左边对照栏只读显示出入点和时长），每个方块左右边缘可以拖动；和相邻一条首尾相连时，交界处一起移动（先改让出位置的那条：拖入点往右、拖出点往左是这条变短，先改这条）。拖动时暂停着的视频跟着跳到那一帧，松手才调 `set_times`，服务器把时间夹在前后两条之间。时间条的起点 `S.w0` 只在选中的条目或播放位置跑出去时才挪（以前跟着选中的条目走，拖完、点一下方块整条就跳）。
- **校对页的进度条**（issue #9）：底部总览条（整段录音）和波形都能点击、拖动跳转（`scrubber`），拖动时只跳播放位置、时间条不翻页，松手选中那里的条目（落在空隙里选最近的一条）；总览条上有一条红线标播放位置。点视频本身播放 / 暂停。
- **校对页边播边改**：播放时跟着换句会把左边重画成下一句，所以光标在输入框里（`editing()`：最终字幕、译文、说话人名、查找替换等文字输入框）时不换句；列表里的原文和译文都只显示，点了选中这一条、在左边改。光标不在文字输入框里时，空格键在校对页是播放 / 暂停（按钮、列表条目有焦点时也是）。保存文字、采用写法、标为已确认、改时间、删除都用画面上那一条（drawCmp 里的 `s`），不用 `current()`。
- **撤销**：原文、采用写法、标为已确认、译文、出入点、删除、查找替换、说话人、合并和拆分都能撤销（播放栏的「撤销」按钮，或光标不在输入框里时按 Ctrl+Z；在输入框里交给浏览器自己的撤销）。前端改之前记下那几条原来的字段（`snap` / `pushUndo`），撤销时 `Api.restore_fields` 改回去（字段见 `UNDO_FIELDS`，说话人改名连名单一起换回），再重新读任务。最多 100 步，换任务、换每条字数（会重新拆、重新编号）时清空。
- **改说话人**：没开说话人区分的任务也能给条目标说话人（选「新说话人」后接着能改名），改成已有的名字会把两人合并。
- **改断句**：「并入上一条」「和下一条合并」「在光标处拆开」（`Api.merge_segments` / `split_segment`，逻辑在 `lines.join` / `cut`）。同一句拆出来的几条（`src` 相同）是一组、一组就是一句话：合并跨两组时两句并成一句，同一组里的两条合成一条（太长导出时照样再拆）；拆开一条时这句话在那里断成两句（拆开处的标点留在前一条，时间用那个字的 `ct`，`qwen`、`ct` 和各模型写法按 `sentences.cut_at` 跟着切）。各组第一条的 `full` 重新算（合并时用原来两组的 `full` 接起来）。译文：按条分好的接起来或在标点处按字数切开（切不开硬切），整句挂在第一条上的重新分；拆开过的标成译文存疑；原来需要重翻的改完照样需要重翻；没翻过的那句并进来时也标存疑。改完整个任务按位置重新编号，撤销时（`Api.replace_segments`）连编号一起换回去，所以撤销栈里更早的几步对得上。正在翻译时不能改断句（后台翻译按编号写回）。
- **导出切条**：每句保留每个字的开始时间（`ct`，和 `qwen` 逐字对应，任务结束时由 `times` 转来）；导出时按 `job["line_max"]`（横屏 18 字、竖屏 12 字、不限 28 字，`subtitles.LINE_MAX`；带假名的句子按 1.5 倍算，`char_limit` / `JA_RATIO`；`custom` 自定义时中文、日语分开设 `line_zh` / `line_ja`，`line_max(job)` 返回两个数，`split_key` 带上这两个数，改了就重拆；ASS 里日语那行用 `s` 标签小一号，`JA_SCALE`）拆长句，拆开处的时间用那个字的开始时间，改过的文字靠 difflib 对回 `qwen`，对不上或旧任务没有 `ct` 时按字数分摊。断点优先句末标点、逗号，其次词的分界（`subtitles._score`）：切在分词器说的词中间重扣分；中文以 jieba 为准，日语在 TinySegmenter 的分界上照样用按字形猜的规则（它把词尾、助动词也切开，口语里平假名连着的地方也常切错，两个平假名之间只轻扣），另外不切括号里、英文单词和数字中间，不把「ます」「ない」这类活用的后半截、「的、了」放在条首；再看停顿。几个切点一起挑（`split_line` / `_best_cuts`，动态规划）：条数先取最少，挤得太紧时可以多一两条（每多一条扣 `EXTRA_PIECE`），各条长短别差太多，最后剩一小截扣分。分词器不能用时全按字形猜。译文硬切（`translate.force_parts`）共用同一套打分。
- **运行库自动选择**（issue #4）：`gpu_backend` 是 `auto` 或 `models.RUNTIMES` 里的某一个，`gpu_device` 是 `auto`（总显存最大且不少于 `MIN_VRAM_MB` 的那块）或显卡编号。自动模式的顺序：NVIDIA 驱动 580 以上 CUDA 13 → 528 以上 CUDA 12.6 → Vulkan → CPU（不支持 AVX2 时只有 CPU Legacy），驱动版本只用来筛选，真正能不能用看 `--diagnostics` 有没有枚举到 GPU（CUDA 初始化失败时 CrispASR 不报错、直接在 CPU 上跑，所以必须先诊断）。任务开始时选一次（`Queue._pick_runtime`），每次调 crispasr 都经过 `Queue._crispasr`：stderr 里是初始化失败、显存不足，或退出码是缺 DLL、指令集不支持时，自动模式换下一个运行库从头重跑这一步；手动模式直接报错，写明原因和已安装的其他运行库。实际设备记在 `job["device"]`（如 `CUDA 12.6 · RTX A6000（CUDA 13 初始化失败）`）和 `job["runtime"]`，进度页显示。速度统计按运行库分开存（`speed_rt`），中途换过运行库的那次不记。没有 `gpu_device` 的旧设置读取时改成自动。
- **断点续跑**：每一步跑完后在输出旁写 `<输出>.key`，内容是输入的指纹（crispasr 命令、切块文件内容、模型文件大小；抽音频看源文件的路径、大小、修改时间；AI 大纲和校对看交给 AI 的数据）。接着跑时指纹一样就沿用（`_reusable`），否则先删 key 再重跑，所以跑到一半的输出不会被沿用。AI 的结果存在 `ai_outline.json` / `ai_proof.json`。任务开始时就存 job.json，带 `state`（running / done / stopped / failed）和 `params`（再跑一遍要的参数和排在后面的文件 `rest`）；`Api.resume_job` 用同一个目录接着跑。沿用的步骤在进度条上显示「沿用上次结果」，不进速度统计。历史页的「重新转写」只是把源文件和当时的设置放进新建页，新建一个任务从头跑。
- **实时转写**（`#live` 页，`core/live.py`）：每次调 crispasr.exe 都要重新加载模型（单段 3–5 秒），所以实时改用 `crispasr --server` 常驻，切段在程序里做（取舍和实测数据见 decisions「实时转写用 crispasr --server 常驻，切段自己做」）。
  - 录音线程每 100 毫秒交一块 16 kHz 单声道 PCM；loopback 没声音播放时不送数据，按真实时间补静音，多个音源才对得齐。
  - `Segmenter` 按 30 毫秒一帧算音量，门限是环境噪声的 3 倍（不低于 `MIN_RMS`）。噪声估计只快降慢升（约 20 秒翻一倍）：按低于门限的帧往上调时，连续讲话的字间弱音会把门限抬过人声，整段被丢（2026-11-30 实测漏掉 2–5 秒的话）。相隔 3 秒内的两段首尾相接，段间音频不丢。满 3 秒碰上 0.3 秒停顿就切，0.7 秒停顿算一句说完，一直不停时最长 8 秒在后半段最安静处切；一段说了 2 秒还没切时每 1.5 秒出一次草稿（`draft`），识别线程只在没有正式段排队时才做草稿。
  - 词库只能在启动服务时用 `--context` 给（请求里的 `prompt` 对 Qwen 无效），所以开始前定好；近乎静音时 Qwen 会读出提示，沿用 `_echoes` 过滤。
  - 两遍识别：每段先出暂定（`st: "tent"`），暂定段攒够 `P2_MIN`（12）秒且识别线程空闲、最晚 `P2_MAX`（25）秒、或停下来 `P2_IDLE`（1.5）秒时，把这段音频整段再识别一遍，`revise` 按句末标点拆开（超过 `LINE_CHARS` 30 字再用 `subtitles.split_line` 拆）、按字数分时间，替换成定稿（`final`）；第二遍字数不到第一遍 `P2_KEEP`（六成）时保留第一遍。原因是短段上下文少，日语同音词、句尾常错（实测 3–8 秒一段写错的，15–28 秒一段都写对了）。每替换一次 `state["rev"]` 加一，界面轮询带上 rev，对不上就整份重取。已知：窗口边界可能落在一句话中间，那句会被拆在两条定稿里。
  - 暂定段整句重识别：连续说话时（和上一条暂定段只隔 `UTT_GAP` 0.5 秒以内、整句不超过 `UTT_MAX` 12 秒），新切下的段不单独识别，而是从这句开头整段再识别一遍，替换掉上一条（`Session.utt` 记着这句；悬浮窗字幕流里同一行原地变长，先留着上一版的译文，新译文到了再换）。3–8 秒的短段常把一句话切成两半、各自缺上下文。太长要另起一行时不硬切在最新的切点：这句里每个切点都记着当时识别到那里的文字（`utt["hist"]`），挑新一行不超过 `UTT_MAX` 的切点里停顿最长的（`Session._cut_at`；分段器一直不停时硬切的切点停顿是 0），上一行退回当时的文字，新一行从那里识别。2026-12-01 和一个转播间的同传字幕对比（录屏 OCR 出对方字幕，同一段直播重放），暂定段读音字错率 10.2% → 8.3%（定稿 7.1%）。
  - 实时不开对齐（省 2 GB 显存），结束后 `to_job` 用 `sentences.stitch` / `build` 重新断句，字按段内字数分摊时间；录音存在数据目录的 `recordings\`，任务目录里的 `audio.wav` 是它的硬链接。需要准确时间时从实时页「补跑完整流程」或历史里重新转写。
  - 转写中可以换音源（`Session.set_sources` / `Api.live_sources`）：关掉旧录音、按关闭耗时补静音（时间轴和录音文件对得上），再开新的，打不开就换回原来的。实时页的样式类都带 `lv-` 前缀，`app.css` 里校对页已经有 `.final` 等通用类名。
  - 识别引擎（实时页「识别引擎」，设置 `live.engine`）：`local` 本机 Qwen（上面这一套），或云端 `scribe` / `bailian` / `grok`（`live_cloud.ENGINES`，密钥和云端备用模型共用）。云端时录音原样流式推上去（`Session._on_pcm` → `Stream.feed`，每 0.1 秒一块），不用本机的 `Segmenter`、不做整句重识别和第二遍：断句用服务端的人声检测，说的过程中回草稿（`_on_partial` → `state["draft"]`），说完一句回定稿（`_on_final`），按句末标点拆开（`split_timed`：Scribe 带逐字时间、Grok 带逐词时间，每条用自己的字的时间；百炼只有整句起止，按字数分）直接记成 `final`，进悬浮窗字幕流，每句一个组号 `g`（没有 `p1`）。时间从录音开头算：每条连接记下建立时已推的样本数（`Stream.base`），服务端的时间加上它；断线自动重连，重连期间的录音排队，连续 `RECONNECT` 次失败就按正常结束存任务、写警告（`_on_cloud_error`）。结束时把排着的推完、等最后一句（Scribe 推一块带 `commit: true` 的，百炼发 `session.finish`，Grok 发 `audio.done`），推上去的秒数按音频计费记进 `job["usage"]`（用途 `asr`）。百炼的词库放 `corpus.text`（文档没写，接口收下了），Scribe 给 `keyterms`，Grok 给 `keyterm`。Grok 的音频是原始 PCM 二进制帧（`ws.Conn.send_bytes`），连上后要等 `transcript.created` 才能推；一句话分几小段回（`is_final`），`speech_final` 时才是整句（`Stream._grok`）。
  - 本机识别时实时转写和文件转写、测速互斥（会抢显卡，`Session.gpu_busy`）；云端识别不占显卡，可以同时跑。关主窗口时等存完任务再退出。悬浮窗是第二个 pywebview 窗口（`overlay.html`，置顶、无边框、透明）。上面是定下来的句子（不再变，译文跟在下面，还没翻好时先空出译文那一行），最下面一行灰色斜体是正在说的话（`Api.live_caption` 的 `open` = 没定下来的整句 + 草稿，只占一行，放不下时显示末尾）。2026-12-02 用户反馈字一直在变、合并又拆开，没法看，所以改成这样：一句话不再长（下一段不接着这句）、或者停了 `IDLE_COMMIT`（1 秒）没有排队的段时这句定下来（`Session._commit`）；整句重识别途中，以前某次识别到的文字以句末标点结尾、现在这次又以它开头时（`stable_end`），前面这截先定下来，后面的接着长。定下来时按句末标点拆成一条条（`revise`），文字稿里也换成拆开的几条，标 `ov`，进 `state["cap"]`。实测（湊あくあ名言集前 120 秒）44 句定下来以后 0 句再变，离说完中位 4.2 秒；`_cut_at` 优先切在当时识别结果以句末标点结尾的切点。云端识别的定稿直接定下来。背景不透明度（滑块，原来叫底色）、句数（1–3）和译文字号（`tr_scale`，原文的几倍，默认 0.8）存在设置 `live.style`。每条原文加译文是一块（`.blk`），块和行都 `flex:none` 不许压扁（以前放不下时行高被压、字被裁掉一半）；放不下时整块拿掉最旧的，只剩最新一块还放不下就把窗口拉高（不超过屏幕六成）。内容靠底排，溢出在上面，scrollHeight 量不到，按第一块的顶边判断。位置不用 pywebview 的坐标：主副屏缩放不同时它的逻辑像素换算会把窗口放到屏幕外（实测只在任务栏里能看到），所以隐藏着建窗，加载后由 `core/winpos.py` 用 `GetWindowRect` / `SetWindowPos` 按各显示器工作区摆好再显示，pywebview 的透明窗口改过大小后会画上一层灰底、变得不透明，所以改完大小（拖手柄松手、自动拉高后，`Api.live_overlay_size_done`）隐藏再显示一次（`winpos.reshow`）就恢复透明（读屏幕像素验证过）。默认大小 960×240。关窗时存矩形 `live.overlay_rect`（同一进程里的屏幕坐标，前后一致即可）；位置不在任何屏幕上时放回主屏下方正中（`winpos.place`）。`easy_drag` 关着：只有字幕区（`.pywebview-drag-region`）能拖，右下角手柄靠 `Api.live_overlay_size` 改大小。
  - AI 层（`core/live_ai.py`，默认全关，实时页右侧开关，转写中也能开关，设置存在 `live.ai`）：分快、准两层，省钱（2026-12-01 前每段、每版草稿都请求付费接口，10 分钟约 900 次请求、两块钱）。设置 `CONF`：`tr` 翻译成什么、`fast` 即时译文用哪个引擎（默认谷歌）、`fix` 修正字幕、`acc` 定稿用哪个 AI、`summary` 纪要、`sum_eng` 纪要用哪个（空跟 `acc`）。旧格式（`engine` / `tr_engine` / `tr_ai` / `sum_engine`）由 `live_ai.conf` 换成新的，快的那层不再用付费接口。实时页上每项一行，缺密钥时提示去设置。三条线（`tr` 即时译文 / `fix` 定稿 / `sum` 纪要）各一个线程、各一个连接，互不等待（一个线程串着跑时，纪要一次十几秒会挡住翻译）。网络出错只记提示（写明哪条线）、这条线隔 `RETRY_AFTER` 秒再试，不影响转写和保存。按条目编号 `k` 对回（暂定段也有 `k`；列表会被第二遍重排，`i` 不可靠）。实时页显示每条线上次请求用了几秒和这次已用的 token、估算费用（`state["ai"]["usage"]`，存任务时进 `job["usage"]`）。
    - 定稿（`fix` 线，`acc` 选了 AI 且开了修正或翻译时）：定稿攒够 `FIN_SEC`（20）秒、或最早一句等了 `FIX_WAIT`（45）秒、或结束时，一批最多 `FIX_MAX` 句一次请求（`FIN_SYS`，开了修正时加 `FIN_FIX` 要 `src`），同时改正原文和给出准的译文，换掉即时译文和第二遍按字数分过来的临时译文（`tr_tmp`）。用户消息是纯文本、按缓存友好的顺序排（`fin_user`）：词库 → 上文（`self.ctx`，之前定好的「原文 => 译文」，只往后加，超过 `CTX_MAX` 字时只留最近 `CTX_KEEP` 字）→ 第一遍写法（`p1`，两遍不同处多半是错处）→ 这批句子；前缀不变，DeepSeek 等接口按命中缓存的低价算。漏回的句子下次再要一次，还没有就留着即时译文（`fin_try`）。改原文只采用改了字（不只是标点）、长度差不多、相似度过半的（`accept_fix`），原来的识别结果存在 `asr`、标 `ai: "fix"`，文字稿上虚线下划线、悬停看原文；存任务时用改过的字，原来的留在 live.json。只修正不翻译时用 `FIX_SYS`（附前 `BEFORE` 句）。复制给 Agent 等不及实时，不支持。带思考的模型太慢（实测 DeepSeek 约半分钟）。
    - 即时译文（`tr` 线）：跟着第一遍的暂定段走，出一段翻一段（定稿要晚 12–25 秒，等定稿悬浮窗就没法用）。只翻定下来的句子（`ov`，见悬浮窗），每句只翻一次（`_need_now`：暂定段没定下来不翻）；悬浮窗显示只追加的字幕流 `state["cap"]`（不随第二遍替换：那几句早已滚出悬浮窗，换掉只会让字和译文闪），这几条优先翻。第二遍定稿先按字数分到暂定段的译文（`carry_tr`，标 `tr_tmp`），开了定稿线就交给定稿线；没开时，快的那层免费（翻译接口、免费大模型）就转写中重翻改过字的，是付费接口就留到结束时补翻（`TR_MAX_END` 一批，单个请求最多等 `TR_END_TIMEOUT` 60 秒，一批出错只算这几句试过一次、接着翻下一批）。不翻草稿和还在变长的句子（以前每版草稿、每次整句重识别都重翻，请求多到谷歌回 429、百度和免费大模型跟不上，2026-12-02 去掉）。同样的原文走缓存；翻译接口两次请求至少隔 `MT_GAP` 秒，429 后歇 30 秒起、每次翻倍、最多 5 分钟（`BACKOFF`）。谷歌（默认，网页接口不用密钥、没有公开的限额，用 urllib 发，httpx 会被回 429；2026-12-01 本机一开始就回 429，不可靠）、微软、百度用 `translate.Google` / `Microsoft` / `Baidu`，`live_ai.MT` 包一层：源语言自动识别（中日混说），行数对不上时谷歌逐行重翻、百度这批算没翻。用 AI 时一次最多 `TR_MAX_AI` 句，带前 `TR_BEFORE` 句的原文和译文、出现在这几句里的词库词，纯文本请求（`TR_FAST`，`Chat.text`，输出一行一句「编号|译文」，`tr_parse`），最多同时 `TR_PAR` 个（`tr_flying`），单个最多等 `TR_TIMEOUT` 12 秒。实测（同一段 10 分钟直播重放）：纯文本请求比 JSON 快（DeepSeek 一句中位 1.26 秒 vs 1.95 秒），加上草稿翻译后译文只比声音晚约 1 秒；AI 结合前文改原文、翻译时，原文专有名词 36/48 → 41/48、译文 13/36 → 32/36；免费的 GLM-4-9B 译文专有名词只有 17/36（不认识游戏名、店名），所以准的那层建议用 DeepSeek 这类接口。悬浮窗原文下面显示译文（样式 `tr` 可关）。结束存任务时译文跟着进任务（`live.attach_tr`）：各段的字按 difflib 对到重新断好的句子上，字段和校对页的翻译一样（`tr` / `tr_by` / `tr_st` / `tr_src`，`job["tr_lang"]`）；一段跨几句时在译文标点处按字数分开，分不开整段给占字最多的那句；没来得及按定稿重翻的（`tr_tmp`）、原文后来改了的、分不开的标存疑；本来就是目标语言的记 `keep`；目标语言是英语时不写（校对页只做中日翻译）。
    - 纪要（界面和代码里有的地方还叫摘要）：攒到 `SUM_FIRST`（30）秒出第一版，之后每 `SUM_SEC`（120）秒按整份文字稿重写一份多层级 Markdown 大纲（`# 标题`、`## 话题 [分:秒]`、`- 要点`、缩进的细节；结尾按场合二选一：会议写“决定”“待办”（只写真有的，没有整节省略），课程、讲座、直播写“结论”（2026-12-02 讲座实测，决定待办 10 版全是“暂无”）；`SUM_SYS`），`check_md` 检查。提示词还要求：说不通的识别错字先按读音推断原词，推不出就不写（实测「自由の闘士」被识别成「党首」后，纪要写成“伯克是自由党首领”）；不写关于文字稿本身的说明；外语汉字词要翻译；全文不超过 `SUM_BUDGET`（2500）字，内容多时压缩早期话题。同一次请求另写一份思维导图 `map`（`check_map`）：按概念不按时间组织，中心主题 → 核心对象、问题、观点、方案 → 原因、对比、例子等关键词，节点是不超过 12 字的短语，不照搬大纲（只把要点换成导图没有意义，2026-12-01 用户反馈）；中心写核心问题或主张，对比的两边放同一父节点。上一版导图（`previous_map`）每次都给，要求沿用中心主题和一级分支，新内容挂到已有分支下（以前只在文字稿超长时给，导图每两分钟换一次结构）；这一版导图不合格时沿用上一版。回复里另有译名表 `names`（原文 → 写法，`check_names`，最多 40 个），存在纪要里、下一版请求照给，人名不再来回换。存成 `{"md", "map", "upto", "names"}`。文字稿超过 `SUM_CHARS` 字时只给最近一段，连同上一版纪要让它补充；上一版里开始时间早于这一段的话题（最后一个除外，可能还没讲完）定稿，交给 AI 时放在 `frozen`，回来后由程序原样接在 AI 写的话题前面（`freeze` / `join_frozen` / `md_parts`，按 `## 标题 [分:秒]` 拆节；超过 `SUM_MD_MAX` 时定稿的话题先只留前两条要点、再只留标题）。原因：只靠提示词“不要删”保不住，1:49 的讲座实测到第 8 版时前 29 分钟的话题整节没了。输出上限：`make_chat` 不再统一压到 4096 个 token（免费模型由 `engines.make_chat` 限 4096）：deepseek-flash 这类带思考的模型思考也算输出，一次纪要五千到八千多个 token，4096 必然截断，讲座实测结束时那版纪要因此丢了。被截断时（`deepseek.Truncated`，`_retry` 不重发：原样重发还是一样长）在请求里加 `limit`，压到 `SUM_TIGHT`（1500）字再要一次，还截断就报错、保留上一版。暂定段也用，不等定稿和修正。纪要可以单独选（`sum_eng`：空跟 `acc`，再空跟快的那层的 AI，`LiveAI.eid`）：纪要不急，适合准但慢的模型。请求里文字稿在上一版纪要前面（只往后加，能命中缓存）。原因：免费小模型按小段增量合并，写得潦草还会把前面的顶掉（2026-11-30 用户实测）；做法参考 Speak2Summary、MeetMap（先让 AI 出层级大纲，再画成导图）。界面：要点视图把大纲画成嵌套列表（`mdTree` 只认标题和列表，内容先转义），导图视图画 `map`（看导图时「复制」复制导图），用 markmap（`ui/vendor/markmap-view.js` 0.18.12 MIT + `d3.min.js` 7.9.0 ISC，许可证在同目录，`collect_licenses.py` 收进清单；本机 HTTP 服务只放行 `vendor/*.js`），默认展开四层、更深的点圆点展开，可「放大」铺满窗口（Esc 收起）。导图的 svg 建好就留着只换数据，拿掉前先 `interrupt()` 动画：整块重写时 d3 读已拿掉的 svg 尺寸会报错，整张图停在透明。点话题或时间跳到文字稿。存任务时写进 `job["live_summary"]`（`md`）和任务目录的 `summary.md`、`mindmap.md`。
    - 结束时识别线程收尾后等 AI 把剩下的做完（最多 90 秒）再存；转写中翻译从不等修正（改过的句子事后补翻）；只有结束时翻译线等修正线做完再退出，把改过的句子再翻一遍。
  - 还没做：对照层（备用模型跟着识别同样的段），见 issue #8。
- **任务文件的读写**：界面的每次调用在各自线程里跑，`store.save_job` / `load_job` 用一把锁排队，临时文件名每次不同，Windows 上 replace 碰到文件被占用时重试（快速连点导出选项时报过 PermissionError）。
- **任务数据**：每个任务一个目录 `%LOCALAPPDATA%\CaptionJury\jobs\<id>\`，里面有 job.json、音频和各模型的原始输出。

## 已知问题
- 翻译：谷歌翻译用的是网页接口，不是官方接口，可能被限流或改掉；双语 SRT 还没有在剪映、Premiere、达芬奇里实际导入过。
- GitHub 备份（Release `models-v1`）已上传（2026-11-10），附件名和分卷必须和 `models.urls(f, "github")` 一致。以后换模型或换版本要开新的 Release（`models-v2`），并同步改 `GITHUB_BACKUP`；许可证见 `docs/model-licenses.md`，Release 说明要附来源和许可证全文。
- CrispASR 运行库只有官方 GitHub 一个来源，中国大陆网络可能下得很慢；以后可以考虑放进本项目的备份（要确认 NVIDIA CUDA 运行库的再分发条款）。
- 安装包没有代码签名，Windows SmartScreen 会提示"未知发布者"。
- 备用模型的文字按句切分靠文字对齐，没有标点的模型（Whisper）在句子边界偶尔会错位。
- 只支持 Windows（DPAPI、WebView2、crispasr.exe）。
- 重叠说话、小声说话识别不出来，是目前字错率的主要来源。
- 只有一段视频有参考稿，评测样本太少，相差一两个百分点不能说明问题。
- `core/pipeline.py` 已有 500 多行，以后继续加功能要考虑拆分。

## 项目约定
- 代码注释和文档字符串一律用中文（全局约定）。较早的代码里还有英文注释，改到哪里顺手改成中文。界面文字和给用户看的提示用中文。
- Agent 自己把识别结果发给 DeepSeek（或任何校对接口）、或者自己下载模型之前，要先问用户，并说明名称、来源和大小。用户在程序里点下载不受这条限制。
- 测试输出不要写到原视频旁边，用临时目录或 `CAPTIONJURY_HOME` 指向的目录。
- API 密钥只能经 DPAPI 加密保存，不能打印，也不能写进日志。
