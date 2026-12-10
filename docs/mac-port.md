# Mac 版移植清单

2026-12-07 按 v0.3.1 的代码盘点。方向和先后见 `docs/roadmap.md` 阶段 4：只支持苹果芯片，先确认 CrispASR 能在 macOS arm64 上跑（没有现成的就用 Metal 自己编译），在 Mac 上实测各模型的速度和内存，能接受再继续。

下面列出代码里所有只能在 Windows 上用的地方，以及建议的替代做法。行号会随代码变化，以函数名为准。

## 建议的做法
- 加一个 `core/platform.py`（或按功能拆几个小模块），把下面这些差异收进去：子进程参数、数据目录、密钥加密、打开文件夹和链接、可执行文件名、暂停进程。其他模块只调它，不再自己判断 `sys.platform`。
- 先让开发版 `python app.py` 在 Mac 上跑通文件转写（不含实时和悬浮窗），再做实时录音，最后做打包。文件转写（2026-12-10）和实时转写（2026-12-11）已经能用，剩打包。
- 统一内存小于 16 GB 的 Mac 本机识别用 SenseVoiceSmall（文件转写和实时都是，`models.sensevoice_main`），见 decisions。
- CI 加一个 `macos-latest`（arm64）跑单元测试；现在两个工作流都是 `windows-latest`。

## 必须改的地方

| 位置 | Windows 上的做法 | Mac 上的做法 |
|---|---|---|
| `core/store.py` `HOME`、`OLD_HOME` | `%LOCALAPPDATA%\CaptionJury`，没有这个环境变量会直接 KeyError | `~/Library/Application Support/CaptionJury`；旧目录迁移（`migrate`）只在 Windows 上做 |
| `core/store.py` 密钥加密（`win32crypt` 的 DPAPI） | `CryptProtectData` 加密后存在 `keys\*.key` | 存进钥匙串（`keyring` 库或调 `security` 命令）；文件里只留占位，或者整个改成按服务商名字从钥匙串取。迁移和「共用密钥」的逻辑（`_migrate_custom_key`、`keys\custom<id>.key`）要跟着改 |
| `core/store.py` `BUNDLED_FFMPEG` | 程序目录下的 `ffmpeg\ffmpeg.exe` | 打包进 .app 的 `ffmpeg`（不带 `.exe`），开发时用 Homebrew 的 |
| `NO_WINDOW = 0x08000000`（`app.py`、`core/bench.py`、`core/live.py`、`core/pipeline.py`、`core/runtime.py` 各定义一份） | 传给 `subprocess` 的 `creationflags`，不弹黑窗口 | Mac 上 `creationflags` 必须是 0，否则报 ValueError。统一成一个 `platform.SUBPROCESS_KW` |
| `core/runtime.py` `exe()`、`core/download.py` 解压时找 `crispasr.exe` | 可执行文件名写死 `crispasr.exe` | `crispasr`，解压后要 `chmod +x`；从网上下载的还会被加上隔离属性（`com.apple.quarantine`），要去掉 |
| `core/runtime.py` 候选运行库 | CUDA 13 / CUDA 12.6 / Vulkan / CPU / CPU Legacy，用 `nvidia-smi` 查驱动，`IsProcessorFeaturePresent` 查 AVX2 | 只有 Metal 和 CPU；不查 NVIDIA、不查 AVX2；`--diagnostics` 的输出格式要在 Mac 上确认 |
| `core/models.py` `RUNTIMES` | CrispASR 官方 Release 的 Windows zip，固定 SHA-256 | 加 macOS arm64 的包（官方没有就自己编译后放进本项目的 Release） |
| `core/pipeline.py` 暂停（`ntdll.NtSuspendProcess` / `NtResumeProcess`） | 挂起 crispasr 子进程 | `os.kill(pid, signal.SIGSTOP)` / `SIGCONT` |
| `core/pipeline.py` 找 ffprobe（`with_name("ffprobe")`） | Windows 上靠系统补 `.exe` | 两边都能用，确认打包进去的有 ffprobe |
| `app.py` 打开所在文件夹（`explorer /select,`） | 资源管理器选中文件 | `open -R <路径>` |
| `app.py` `open_url`（`os.startfile`） | 系统浏览器打开 https 链接 | `open <链接>`（`webbrowser.open` 两边都能用） |
| `app.py` 查显存（`nvidia-smi`） | 设置页显示显存占用 | 苹果芯片是统一内存，改显示内存，或者不显示 |
| `core/live_audio.py` 录音（PyAudioWPatch） | WASAPI loopback 录系统声音 + 麦克风 | **已做（2026-12-11）**：`native/mac/audiocap.swift`，麦克风用 Core Audio IOProc，系统声音用 Process Tap（14.2 以上），各一个子进程；第一次用时弹麦克风、系统录音的授权框 |
| `core/live_audio.py` 重采样和混音（`audioop`） | Python 3.11 自带 | 两边都能用，但 3.13 会去掉；升级 Python 时一起换掉（numpy 或 `audioop-lts`） |
| `core/winpos.py` 整个文件 | 悬浮窗按物理像素摆放、程序跟着光标拖动、预览框，全是 Win32 API | **已做（2026-12-11）**：`core/macwin.py`，同名函数用 Cocoa；拖动时边拖边改（Mac 的透明窗口改大小不会变灰），所有桌面和全屏应用上都显示 |
| `app.py` 悬浮窗（`transparent=True`、`on_top=True`、`frameless=True`） | WebView2 的透明窗口，改大小后要 `reshow` 才恢复透明 | Cocoa 下透明和置顶要实测；全屏应用上方能不能显示要单独处理（窗口层级） |
| `packaging/` | PyInstaller + Inno Setup 出 exe 安装包 | PyInstaller 出 .app，再做 dmg；第一版不签名，README 写怎么绕过 Gatekeeper |
| `.github/workflows/release.yml` | Windows 上构建安装包、上传到 Release | 加一个 macOS 的 job，上传 dmg；Release 说明模板要写两种安装方式 |

## 不用改、两边都能用的
- 前端（`ui/`）、HTTP 服务、pywebview 本身。
- SenseVoiceSmall（sherpa-onnx 有 macOS arm64 的 wheel）：没有显卡时的轻量模式在 Mac 上可以直接用，甚至可以作为 Mac 第一版的主力，等 CrispASR 跑通再换回 Qwen。
- 云端转写、云端实时识别（`core/cloud_asr.py`、`core/live_cloud.py`、`core/ws.py`）、校对和翻译接口：纯网络请求。
- 分词（jieba、TinySegmenter）、断句、字幕导出、任务文件读写。

## 要先确认的事
1. CrispASR 0.8.50 有没有 macOS arm64 的发布包；没有的话 Metal 版能不能编译，Qwen3-ASR、ForcedAligner、MOSS、Whisper 在 Metal 上能不能跑。
2. 在一台苹果芯片的 Mac 上实测名言集：Qwen 1.7B、0.6B、SenseVoice 的速度、内存和字错率。
3. pywebview 在 Mac 上的透明置顶窗口能不能满足悬浮字幕的要求。
4. 系统声音录制选哪条路（Process Tap / ScreenCaptureKit / 虚拟声卡）。
