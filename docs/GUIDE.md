# 进阶使用与开发指南

本页收纳 Live Interpreter 的直播推流集成、浏览器标签页扩展、自定义词表格式、配置文件路径、命令行参数以及源码构建方式。日常看播上手请直接看根目录 [README.md](../README.md)。

---

## 目录

- [OBS / 直播姬免抠像透明字幕](#obs--直播姬免抠像透明字幕)
- [Chrome / Edge 当前标签页扩展模式](#chrome--edge-当前标签页扩展模式)
- [自定义词表格式](#自定义词表格式)
- [配置、密钥、日志与断线重连](#配置密钥日志与断线重连)
- [源码运行与双端打包](#源码运行与双端打包)
- [命令行参数参考](#命令行参数参考)
- [WhisperX 双语 SRT 时间轴校准](#whisperx-双语-srt-时间轴校准)

---

## OBS / 直播姬免抠像透明字幕

Live Interpreter 提供逐像素透明字幕窗（背景像素 Alpha 为 0，文字与抗锯齿边缘保留各自 Alpha），不需要色度键或绿幕抠像。

### 方式一：OBS 窗口捕获（Windows）

1. 字幕模式选择「直播透明窗口（免抠像）」，字号建议先设为 `32`。
2. 点击顶部「预览字幕窗」，会弹出一个仅展示本地样例的透明窗口（不采集音频，也不产生模型费用）。
3. 在 OBS 添加「窗口捕获」，目标选择 `[LiveInterpreterBackend.exe]: Live Interpreter Subtitles`。
4. 捕获方法明确选 **Windows 10 / Windows Graphics Capture (WGC)**，不要用旧式 BitBlt 或自动判断；去掉所有色度键/颜色键滤镜，如果 OBS 版本提供「捕获透明度 / 保留 Alpha」请勾选。
5. 在字幕源下方放一张非黑色图片或视频，确认文字以外的区域能正常透出底层画面。
6. 填好阿里云百炼 API Key 后点击「启动同传」，预览窗会自动关闭并由同名真实字幕窗接管；如果捕获源未自动重连，重新选一次窗口即可。

按住字幕文字可以直接拖动窗口位置，坐标会写入工作目录的 `alpha_window.json`；不要最小化字幕窗口。

### 方式二：OBS / 直播软件透明网页源（Windows & macOS 通用）

如果所用直播软件的窗口捕获不保留 Alpha（出现黑底），直接改用浏览器/网页来源：

1. 启动同传后，点击主界面顶部的「复制 OBS 源」，默认地址为 `http://127.0.0.1:8765/overlay`（如果你修改了端口，对应端口会自动更新）。
2. 在 OBS 或直播姬添加「浏览器 / 网页来源」，粘贴该地址，建议宽度 `1350`、高度 `260`。
3. 该页面只渲染透明背景与实时字幕，没有状态栏或历史列表，不需要安装浏览器扩展，也不需要抠像。

---

## Chrome / Edge 当前标签页扩展模式

如果你希望只采集单个浏览器标签页并在网页内直接叠加字幕（适合全屏看播或单窗口录屏），可以使用内置浏览器扩展：

1. 在「音频与引擎」将音频设备选为「Chrome/Edge 当前标签页 (浏览器扩展)」。
2. 填写阿里云百炼 API Key（及可选 Workspace ID），点击「启动同传」。
3. 在「直播控制」页面点击「浏览器扩展目录」打开扩展所在文件夹（源码在 `edge_extension/`）。
4. 在 Chrome 打开 `chrome://extensions`（Edge 打开 `edge://extensions`），开启「开发者模式」，点击「加载解压缩的扩展程序」并选中该目录。
5. 打开直播视频标签页，点击浏览器工具栏的扩展图标，点击「翻译当前标签页」。

扩展只发送当前标签页的 16 kHz 单声道音频，网页内字幕条会同步主程序的配色、字体、描边、字宽和对齐设置（默认最大宽度 `1225px`，支持原生全屏，画中画暂不支持页面叠加）。注意：扩展模式需要云端实时识别引擎（`Qwen3.1`），不支持离线本地引擎。

---

## 自定义词表格式

主界面「热词词库」内置三个可独立勾选的分组：

- **梦限大通用**：本团五位成员、团名与高频词（默认开启）。
- **邦多利其他**：MyGO!!!!!、Ave Mujica、millsage、一家Dumb Rock! 等关联团体及成员。
- **更远关系**：家人、梗与联动词。

你也可以直接在编辑器中修改并点击「保存为个人词表」，或在「外部词表」里加载自定义 UTF-8 文本或 `kb-terms/v1` JSON 文件。外部词表格式示例如下：

```text
[hotwords]
あられ => 阿拉蕾
千石ユノ => 千石由乃

[aliases]
~戦国ユーノ => 由乃

[asr]
夢限大みゅーたいぷ

[asr-warm]
ガルパ

[forbidden]
!战国由乃 => 由乃
```

各分区说明：

| 分区 / 前缀 | 作用 |
|---|---|
| `[hotwords]` | 标准词条映射（原词 => 目标译法）。 |
| `[aliases]` 或 `~` | 补充映射词条（原词 => 目标译法）。 |
| `[asr]` / `[asr-warm]` | 原文侧补充词条，不限定目标译法。 |
| `[forbidden]` 或 `!` | 输出替换规则，译文出现左侧写法时替换为右侧写法。 |

---

## 配置、密钥、日志与断线重连

### 数据目录与密钥保护

用户配置、热词与本地模型保存在系统应用数据目录，覆盖升级或更换软件目录不会丢失：

- **macOS**：`~/Library/Application Support/LiveInterpreter/`
- **Windows**：`%LOCALAPPDATA%\LiveInterpreter\`

阿里云百炼 API Key 通过系统原生能力加密存储（macOS 钥匙串 / Windows DPAPI），`settings.json` 中不保存明文密钥，日志也不会打印密钥。应用升级时若本地配置版本低于当前 `SETTINGS_VERSION = 7`，旧版已下线引擎与旧版窄屏尺寸（`980×280`、`1080×260`）会自动平滑迁移至当前默认（`1350×260`），其余个人设置完整保留。

### 运行日志与用量统计

实时会话的原文、译文、翻译耗时与 Token 用量记录在工作目录（默认为应用数据目录下的 `runtime/`）：

- `qwen_asr.jsonl` / `paraformer_mt.jsonl`：字幕与用量明细（单文件 2 MB 自动轮换，保留两份备份）。
- `cloud_recovery.log`：云端连接异常与自动重连记录（512 KB 轮换，保留两份备份）。

汇总里的 `audio_sent_seconds` 为本机发送时长，`asr_billed_seconds` 为服务端报告时长，最终费用以阿里云百炼账单为准。

### 断线重连与自动热备

云端实时连接中断后会按 `1 / 2 / 4 / 8 / 16 / 30` 秒指数退避自动重连，稳定运行满 1 分钟重置退避。重连期间本地字幕服务与透明浮窗保持运行，已有字幕停留计时暂停；恢复后直接承接当前实时音频，不补播断线积压音频。开启「ASR 自动热备」后，主引擎卡顿或不可用时可自动切换至 `Paraformer` 或离线 `本地识别` 兜底。详细机制见 [STABILITY.md](STABILITY.md)。

---

## 源码运行与双端打包

### 依赖准备

- Python 3.12（macOS 推荐通过 `uv venv --python 3.12 .venv312` 创建）与 `pip install -r requirements-cloud.txt pyinstaller`
- Node.js 22+ 与 Rust stable 工具链（构建 Tauri v2 桌面壳 `desktop/`）
- macOS 需 Xcode Command Line Tools（Swift 编译器，用于编译 `ProcessAudio` 与 `SubtitleOverlay`）

### 构建安装包

```bash
# macOS (Apple Silicon / Intel, macOS 14.2+)
# 开发构建（使用本地稳定开发签名，重编译不丢失系统音频权限）
./build_desktop_mac.sh

# 正式发布构建（ad-hoc 签名，产出 dist/LiveInterpreter-v*-desktop-macOS-*.dmg）
LIVE_INTERPRETER_RELEASE=1 ./build_desktop_mac.sh

# 如需构建旧版原生 SwiftUI 客户端
./build_mac.sh
```

```powershell
# Windows 10/11 64 位便携包（产出 dist\LiveInterpreter-v*-desktop-portable.zip）
.\build_desktop_win.ps1
```

### 运行测试

```bash
# 全量 Python 单元测试
.venv312/bin/python -m unittest discover -p "test_*.py"

# 桌面前端类型检查与构建
cd desktop && npm ci && npm run build
```

不要把真实凭证或测试音频提交进仓库；环境变量参考 [`.env.example`](../.env.example)。

---

## 命令行参数参考

直接从源码调试后端（`python live_interpreter.py ...` 或 Windows `.\run_live_interpreter.bat ...`）支持以下常用参数：

```text
--list-devices                      列出可用音频设备
--test-audio                        采样 3 秒探测所选设备是否有声
--preview-overlay                   仅启动本地字幕预览窗，不采音、不调模型
--audio-device __wasapi_loopback__  系统默认音频（macOS CoreAudio / Windows WASAPI）
--audio-device __edge_tab_audio__   Chrome / Edge 浏览器扩展音频
--source-language ja                源语言：ja / auto / en / zh / ko / yue
--target-language Chinese           目标语言
--asr-engine qwen3.1-audio          主引擎：qwen3.1-audio / local-asr / paraformer-mt
--mt-model qwen3.8-max              翻译模型：qwen3.8-max / qwen3.8-flash / qwen-mt-* / deepseek-v4.1-flash-1214
--translation-engine none           关闭翻译，仅显示识别原文（适合纯离线模式）
--aliyun-workspace-id ws-xxx        阿里云百炼 Workspace ID（工作空间级 Key 必填）
--aliyun-region beijing             地域：beijing / singapore
--gummy-max-end-silence 500         句末静音断句阈值（200–6000 ms）
--overlay-window-mode alpha         alpha（免抠像透明窗）或 desktop（桌面悬浮窗）
--overlay-geometry 1350x260+45+620  浮窗尺寸与坐标（WxH+X+Y）
--overlay-font-size 32              字号
--overlay-hold-seconds 8            字幕最短停留秒数
--overlay-show-source               同时显示日文原文（隐藏用 --overlay-hide-source）
--no-overlay                        关闭桌面浮窗，仅保留本地网页字幕服务
--port 8765                         本地字幕网页与事件服务端口
--record-screen                     源码开发模式同时录屏（需本机 FFmpeg）
```

源码模式下也可通过环境变量接入本地 FunASR / Qwen 离线翻译或指定模型路径：

```powershell
$env:LIVE_INTERPRETER_ENV = "C:\path\to\python-env"
$env:FUNASR_ROOT = "C:\path\to\FunAsr"
```

---

## WhisperX 双语 SRT 时间轴校准

已有「第一行原文、第二行译文」的双语 SRT 时，可用原声音频通过 WhisperX 重新强制对齐原文时间轴并保留译文：

```powershell
.\.whisperenv\Scripts\python.exe -m pip install whisperx
.\make_aligned_bilingual_srt.ps1 -Audio .\video.mp4 -SourceSrt .\subtitle.srt -Language ja
```

输出文件生成在 `outputs\subtitle.aligned.srt`，对齐模型缓存在 `models\whisperx`（日语对齐模型预置在 `align-ja-ivy`）。

## 导出转写日志与隐私自查（用于问题排查与效果评测）

软件运行期间会自动在运行目录（默认 Windows 为 `%LOCALAPPDATA%\LiveInterpreter\runtime\logs\YYYY-MM-DD\events_YYYYMMDD.jsonl`）按天记录结构化事件（不含任何 API Key）。如需将实际运行的**UTC 时间、日文原文、中文译文、Decision 判定明细与热词命中**分享给开发者排查或评测：

1. **软件内一键导出（`v0.9.2+`，推荐）**：
   - 在 **「直播控制」** 或 **「运行日志」** 页面点击 **「导出转写日志」**；
   - 选择导出格式（默认 Markdown `.md`，可切纯文本 `.txt`）与时间范围（全部记录 / 今天 / 最近 7 天），点击 **「一键导出到桌面」**；
   - 导出内容已自动脱敏本机用户名路径（`<USER>`）与 Workspace ID，不含任何 API Key；点击 **「用记事本打开检查隐私」** 快速核查（如有误录到的私人对话可直接删行并保存），确认无误后点击 **「打开文件位置」** 将该文件发给开发者即可。
2. **Windows 零 Python 双击导出脚本（兼容 `v0.8.x` / `v0.9.1` 历史版本）**：
   - 直接双击便携包内的 `tools\export_transcript_logs.bat`（基于 Windows 原生 PowerShell，无需安装 Python），会自动读取本机历史日志、换算 UTC 时间、完成脱敏后在桌面生成可读 `.md` 文件并用记事本自动打开供检查。
   - 如自定义过工作目录，可直接将工作目录文件夹拖到 `export_transcript_logs.bat` 图标上运行；支持命令行参数 `-Format txt` / `-Days 7`。
