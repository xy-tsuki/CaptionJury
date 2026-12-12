# 命令行（CLI）

字幕对照组的命令行版，用来批量转写，或者让 Codex、Claude Code 这类 Agent 在本机驱动整个流程（issue #22、#24）。

- 和桌面端共用数据目录（任务历史、设置、模型、密钥）和全部转写、导出代码。命令行提交的任务在桌面端历史页照样能打开、校对、导出，带「命令行」标记。
- 显卡同一时间只给一边用：桌面端在转写、实时识别或测速时，命令行的任务排队等；命令行在跑时，桌面端开始转写会提示「命令行转写正在用显卡」。
- 每个命令只往标准输出写一个 JSON 对象（UTF-8）。`ok` 为 `false` 时 `error` 写原因。进度之类给人看的文字写到标准错误。

## 怎么运行

- 安装版：安装目录里的 `CaptionJury-cli.exe`（和 `CaptionJury.exe` 在一起，默认在 `%LOCALAPPDATA%\Programs\CaptionJury`）。
- 源码：`python cli.py <命令>`（用开发的虚拟环境）。Mac 上只能这样跑（还没有安装包），和桌面端一样只能做文件转写。

下面的例子都写成 `cli`。每个命令加 `-h` 看全部参数。模型、运行库和密钥要先在桌面端装好、填好。

- 数据目录默认和桌面端同一个（`%LOCALAPPDATA%\CaptionJury`，`cli models` 的 `data_dir`）。想单独试、不混进历史记录时，设环境变量 `CAPTIONJURY_HOME` 指向别的文件夹（模型路径、密钥要在那份设置里另配）。
- 后台进程的报错写在数据目录的 `cli.log`。
- 意料之外的错误也只输出一个 JSON（`"error": "程序出错：…"`，退出码 1），详细的报错写到标准错误。

## 退出码

| 退出码 | 意思 |
|---|---|
| 0 | 成功（等的任务都做完了） |
| 1 | 出错：找不到任务、参数不能用、交回的结果格式不对、任务失败 |
| 2 | 命令写错了 |
| 3 | 有任务停在等 Agent 交回校对结果（见下面的「Agent 校对交接」） |
| 4 | `wait` 等到超时，任务还在跑 |
| 5 | 任务被取消或中断（可以 `resume`） |

## 任务状态

`queued` 排队（可能在等显卡）、`running` 在跑、`waiting` 等 Agent 交回校对结果、`done` 做完、`stopped` 取消或中断、`failed` 出错。
后台进程被结束或电脑重启时，任务算 `stopped`，`resume` 接着跑，已经跑完的步骤不重跑。

判断后台进程还在不在：它每秒往任务目录的 `progress.json` 写一次进程号和时间（等显卡、排在同一批后面时也写）。进程不在了、超过 2 分钟没写，或者排队超过 2 分钟一次都没写（后台进程没起来），都算 `stopped`。

## 批量转写

```powershell
cli submit a.mp4 b.mp4 c.mp4 --lang mix --mode accurate --formats SRT,ASS --layout tall --out D:\字幕
cli wait 3a03a5d46ad6 d42078fd0298 --timeout 600
cli status 3a03a5d46ad6
```

`submit` 先建好每个文件的任务、返回任务 ID，然后在后台起一个进程依次转写，命令马上返回。加 `--wait` 在前台跑完才返回（进度写到标准错误）。

```json
{"ok": true, "jobs": [{"id": "3a03a5d46ad6", "source": "D:\\视频\\a.mp4"}, …], "worker": 18244, "gpu_busy": null,
 "next": "python cli.py wait 3a03a5d46ad6 …"}
```

`gpu_busy` 不为空时是别的程序（桌面端、另一个命令行）正在用显卡，后台进程先排队等。同一次 `submit` 的文件按顺序跑；分几次 `submit` 时，各批谁先拿到显卡不一定。

| 参数 | 说明 |
|---|---|
| `--lang` | `mix` 中日混说（默认）、`zh`、`ja` |
| `--mode` | `accurate` 精准（默认：多模型对照 + AI 精度优化）、`fast` 快速、`light` 轻量、`custom`（配合 `--opt`、`--compare`） |
| `--diarize` | 区分说话人（要装 MOSS） |
| `--backups` | 这次用哪些对照模型，逗号分开，例如 `grok,sensevoice`（`cli models` 的 `backup_models`：本机的 `sensevoice`、`mimo`、`whisper`，云端的 `scribe`、`bailian`、`gemini`、`grok`）。给了就跑多模型对照，不看设置里按语言的勾选；`""` 表示这次不跑 |
| `--layout` | 字幕布局：`wide` 横屏、`tall` 竖屏、`full` 不限，`custom` 配合 `--line-zh`、`--line-ja`；不给时用设置里的 |
| `--formats` | `SRT`、`ASS`、`VTT`、`TXT`、`WORDS`，逗号分开。`WORDS` 是逐字时间码（`视频名.words.json`，见下） |
| `--out` | 字幕写到这个文件夹；不给时写在源文件旁边 |
| `--terms` | 词库：直接写词，或 `@词库.txt`；可以给多次 |
| `--proof` | 校对方式：`agent`（交给你的 Agent，见下），或 `cli engines` 列出的接口编号；不给时用设置里的 |
| `--batch` | 交给 Agent 时每批几句（默认 60，`0` 表示全文一次） |
| `--opt`、`--compare` | 只在 `--mode custom` 时有用：AI 精度优化、多模型对照（设置里勾选的备用模型） |
| `--line-zh`、`--line-ja` | `--layout custom` 时中文、日语每条最多几个字 |
| `--wait` | 在前台跑完才返回 |

其他命令：

- `cli status [ID...]`：状态、进度（各步骤的百分比）、警告、失败原因、各状态的条数；不给 ID 时列出全部（`--limit` 条，默认 50）。退出码和 `wait` 一样按这几个任务的状态算。
- `cli list [--limit N]`：和历史页一样的列表。
- `cli wait ID... [--timeout 秒]`：等到任务做完、停在等 Agent 或出错；超时还在跑时退出码 4。
- `cli cancel ID...`：取消排队、正在跑或等 Agent 的任务；已经做完、出错或停下的放在 `skipped` 里，不算取消。
- `cli resume ID... [--wait] [--force]`：接着跑取消、出错、中断的任务。还有没交的 Agent 材料时会拒绝，`--force` 照样接着跑（材料重新登记）。
- `cli models`：能用的识别模型、备用模型，显卡现在被谁占着。
- `cli engines`：能用的校对方式（`--proof` 的取值）。

`status` 的一个任务：

```json
{"id": "3a03a5d46ad6", "name": "a.mp4", "state": "running", "error": null, "lang": "mix", "duration": 8089.6,
 "segments": 0, "status_counts": {}, "warnings": [], "written": [], "device": "CUDA 13 · RTX 3060 Laptop GPU",
 "usage": null, "params": {…},
 "progress": {"pct": 48.0, "remaining": 1830, "elapsed": 1700,
              "lanes": [{"key": "qwen", "name": "Qwen3-ASR", "pct": 100, "state": "完成"}, …]}}
```

做完以后 `written` 是写出的字幕文件，`usage` 是 AI 和云端转写的用量合计（`yuan` 是估算花费，元）；`waiting` 时多一项 `agent`（还有几批没交、下一步命令）。

## 读结果、导出

```powershell
cli segments 3a03a5d46ad6 --status ask          # 只看存疑的
cli segments 3a03a5d46ad6 --from 60 --to 120     # 某个时间范围
cli segments 3a03a5d46ad6 --ids 12-14,20 --brief # 某几条，不带各模型的写法
cli export 3a03a5d46ad6 --formats SRT --layout wide --out D:\字幕 --content both
```

`segments` 每条带时间（秒）、文字、状态、存疑原因、说话人，`candidates` 是各模型的写法（`qwen` 主模型、`qwen2` 复核、`moss`、备用模型和云端转写），`tr_stale` 表示原文改过、译文需要重翻。

逐字时间码（`--formats WORDS`，`export` 也能单独导出）：每条字幕一项，`words` 里是每个字（英文单词、数字算一个，标点跟在前一个字后面）的 `start` / `end`（秒）。时间来自对齐模型；AI 改过、对不上的字在前后两个有时间的字之间按字数均分，标 `"est": true`。

```json
{"id": 12, "start": 63.4, "end": 66.1, "text": "今天聊聊京都。", "words": [{"text": "今", "start": 63.4, "end": 63.62}, …]}
```

`export` 可以换格式、布局、文件夹；`--content both` 双语、`tr` 只要译文（要先在桌面端校对页翻译），`--tr-top orig|tr` 双语时哪行在上，`--no-punct` 去掉标点，`--speaker-tags` 字幕前面带说话人。同一个任务导出到同一个文件夹会覆盖它自己上次写的文件，不覆盖别人的。

注意：`--layout` 和这几个开关会记进任务，和在桌面端校对页换每条字数、勾导出选项一样。比如用 `--layout tall` 导一份竖屏版，校对页也会按竖屏重新拆；想换回来，再用原来的布局导一次。

## Agent 校对交接

用 `--proof agent` 时，转写跑到 AI 大纲和 AI 校对这两步不调用接口，而是把材料交给你的 Agent（Codex、Claude Code 等，用它自己的会话模型处理，不另外花 API 的钱）：

1. 任务停下，状态是 `waiting`，`wait` / `status` 的退出码是 3。
2. `cli proof-next ID` 取下一批材料：`prompt` 是完整提示词（说明 + 输入数据），`reply_format` 是要回的 JSON 格式，`batch` 是这一批的编号。加 `--all` 一次取出全部没交的批；`--prompt-only` 只给 `prompt`，不另附拆开的 `system` 和 `input`。
3. Agent 处理后，把回复交回：`cli proof-submit ID --batch <编号> --file 回复.json`（或从标准输入读）。格式不对时退出码 1、`error` 写原因，这一批还在，改好再交。回复可以带说明文字、```json 代码块。还有别的批没交时退出码 3，`next` 是下一步的命令。
4. 全部交齐后自动接着跑（`--no-resume` 不接着跑，`--wait` 在前台跑完）。识别结果沿用，不重跑。

校对按批交接，每批 `--batch` 句。交回的条目先过和桌面端一样的校验：

- 结构上套用不了的（编号不在这批、不相邻、跨说话人合并、删掉有内容的句子），`proof-submit` 的 `will_retry` 里先列出来；接着跑时会再要一次**只有这几条**的材料（`retry: true`，提示词里附上上一次的回复和要改的地方），再 `proof-next` / `proof-submit` 一轮。第二次还不对的丢掉。
- 内容上和各份识别结果对不上的照用，但标成存疑，写明原因，交给用户在校对页选。

桌面端也能接着跑 `waiting` 的任务：历史页「继续转写」，在进度页复制提示词、粘贴回复；命令行已经交过的批直接沿用。

## 局部重听

识别错了人名、日期，或者漏了半句时，只把那几秒重新识别一遍，结果作为候选，比对后再决定用不用。

```powershell
cli relisten 3a03a5d46ad6 --ids 12-14 --model whisper        # 相邻的几条字幕
cli relisten 3a03a5d46ad6 --from 63.5 --to 70 --model qwen    # 一段时间（可以是没有字幕的空隙）
cli candidates 3a03a5d46ad6
cli apply 3a03a5d46ad6 b4160f68
cli discard 3a03a5d46ad6 fd485a72            # 保留原稿；加 --delete 从列表里删掉
```

- `--model`：`cli models` 里 `relisten_models` 列出的（本机装好的、填了密钥的云端），默认 `qwen`。
- `--pad`：前后各多听几秒当上下文（默认 1 秒）。只对能给出逐字时间的模型（Qwen、SenseVoice）有效，识别完按时间只留范围里的字；其他模型只听范围本身。
- 候选存在任务里，关掉、重新打开照样能比对；输出里 `orig` 是重听时的原稿，`now` 是现在这段的文字。
- 采用只改范围里的字幕文字，出入点不动，范围外的字幕（包括已确认的邻句）一条都不碰；按时间选时和范围重叠超过一半的字幕才算选中。范围里原来没有字幕时插一条新的，时间夹在前后两条之间。原文改了以后，译文照常标成需要重翻。
- 重听失败或取消时原稿不变。`--apply` 识别完直接采用。
- 用本机显卡的模型（Qwen、MiMo、Whisper）时要拿显卡锁：显卡被占着时直接报错，加 `--wait-gpu` 排队等。云端模型和 SenseVoice（纯 CPU）不占显卡，桌面端在转写时也能用。

桌面端校对页的「局部重听」是同一个功能：选这一条或连同后面几条，或者在波形上按住 Shift 拖动框选一段时间。
