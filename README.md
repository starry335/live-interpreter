# Live Interpreter — 电脑画面和声音同声传译工具

**v0.8.1（macOS）/ v0.8.0（Windows）**：推出 **Tauri v2 + `session_supervisor` Sidecar** 跨端统一现代桌面客户端（Windows / macOS 共用同一套 5 页侧栏 UI 与 Rust 原生壳），并引入 **版本升级配置自动回退默认（`SETTINGS_VERSION = 7`）**、主识别引擎精简（保留 **Qwen3.1** 与 **本地识别（Haas-ja v1.5）**，Paraformer 专注自动热备）、更新至 **Qwen3.1 ASR** 的收费对比表，以及全端 **+25% 宽屏字幕**（默认 `1350×260`）。`v0.8.1` 补充了经过实机验证的 macOS 安装包并修复了系统音频采集静音、进程组回收与打包链路问题。默认配置为 **Qwen3.1** + **Paraformer 自动热备** + **`qwen3.8-max`**。[下载 macOS v0.8.1](https://github.com/starry335/live-interpreter/releases/tag/v0.8.1) · [下载 Windows v0.8.0](https://github.com/starry335/live-interpreter/releases/tag/v0.8.0) · [查看更新日志](RELEASE_NOTES.md)。

本工具可采集电脑系统声音、单个应用音频或浏览器标签页音频，实时识别并翻译日语直播内容，把字幕输出到透明置顶浮窗、OBS 透明源或浏览器扩展中。支持 Windows（WASAPI Loopback / 单应用直采）与 macOS（CoreAudio Process Tap），双端共享统一现代桌面界面。

### 核心特性

- **双端统一现代桌面 UI（`desktop/`，Tauri v2）**：Windows 与 macOS 共享同一套五页侧栏界面（**直播控制** / **音频与引擎** / **字幕外观** / **热词词库** / **运行日志**），内置单应用音频选择器、实时 Alpha 字幕预览台、成员色卡、本地引擎一键安装进度条与浅/深色自适应主题，全部通过 `LiveInterpreterBackend --supervisor` 本地 HTTP+Token 控制面交互。
- **精简引擎组合与版本升级自动回退（`SETTINGS_VERSION = 7`）**：主识别引擎聚焦 **Qwen3.1 streaming ASR**（分块连续字幕、专名判定层、精确热词）与零成本 **本地识别（Haas-ja v1.5）**，自动挂载 **Paraformer** 或 **本地离线引擎** 作断线/卡顿热备。程序升级且本地 `settings.json` 版本滞后时，已下线选项（如 Paraformer/Gummy 主引擎）及旧版默认参数自动平滑回退至新版默认，同时保留有效个人配置。
- **宽屏流畅字幕（加宽 +25%）**：采用「一个 VAD 句 = 一个显示块」，默认浮窗宽度 **`1350×260`**（老用户已存窗口首次启动自动等比拓宽 `1.25×`），浏览器扩展同步拓宽至 `1225px`、网页字幕至 `1300px`，字数容量提升 25% 显著减少长句换行。支持背景卡片/逐行背景、成员配色/梦限大渐变、透明度、对齐、描边实时热调。
- **六种云端翻译模型与 Qwen3.1 ASR 收费对比**：支持 `qwen3.8-max`（默认）、`qwen3.8-flash`、`qwen-mt-plus`、`qwen-mt-flash`、`qwen-mt-lite`、`deepseek-v4.1-flash-1214`，内置北京地域收费对比窗口，统一展示 **Qwen3.1 ASR（流式）** 与本地识别费用及每小时组合估算。
- **双端凭证安全存储**：API Key 仅加密保存在本机（Windows DPAPI / macOS 钥匙串），写密不读密、不落盘明文、不进入日志。

实时会话的最终原文、译文、翻译耗时、请求 Token 和用量汇总保存到工作目录 `paraformer_mt.jsonl` / `qwen_asr.jsonl`（2 MB 轮换，保留两个备份）；重连原因记录在 `cloud_recovery.log`。汇总中的 `audio_sent_seconds` 是本机上传量，`asr_billed_seconds` 是服务端最后报告的时长，最终扣费以阿里云账单为准。鉴权或模型配置错误会停止本模式；临时翻译失败会显示原文并记入日志。

“翻译模型”旁的“收费对比”可查看已接入模型的输入/输出单价与统一样本（887 秒音频、9,390 输入 / 2,008 输出 Token）每小时费用估算。估算未计免费额度或缓存优惠，最终扣费以阿里云账单为准。DeepSeek 忙/闲时价格按北京时间自动生效。

## OBS / 直播姬透明字幕输出（v0.3.1）

新增“直播透明窗口（免抠像）”：背景像素的 Alpha 为 0，文字和抗锯齿边缘具有各自的 Alpha；使用 Windows 原生逐像素透明窗口，不依赖 Edge 扩展。窗口标题固定为 `Live Interpreter Subtitles`，后台进程是 `LiveInterpreterBackend.exe`，并作为普通应用窗口参与枚举。

1. 音频设备选“默认电脑声音 (WASAPI Loopback)”，勾选“桌面字幕窗口”，字幕模式选“直播透明窗口（免抠像）”。
2. 字号可先调到 32，点击“预览字幕窗口”。预览只是本地中英文样例，不需要 API Key、不采集声音、不调用模型。
3. OBS 添加“窗口捕获”，选 `[LiveInterpreterBackend.exe]: Live Interpreter Subtitles`，捕获方法明确选择 Windows 10 / Windows Graphics Capture（WGC），不要使用旧式 BitBlt 或自动猜测。移除之前的色度键和颜色键滤镜；如所用软件提供“捕获透明度/保留 Alpha”，请启用。是否有该选项以软件版本为准。
4. 在直播预览下方放一张非黑色图片或视频，确认字幕以外的区域能透出底层画面。单独的黑色预览底板无法判断透明是否生效。
5. 配好后填写自己的北京 API Key，点击“启动同传”。预览会关闭，由同名真实字幕窗口接替；如捕获源未自动重连，请重新选择窗口。

透明窗口无标题栏或悬浮按钮；按住文字可移动位置，尺寸和字号在主窗口设置，任务栏关闭窗口或 Alt+F4 会停止该次同传。不要最小化字幕窗口。位置保存到 `alpha_window.json`，与原桌面悬浮窗分开保存。无字幕时输出完全透明，错误信息只显示在主窗口日志。

**直播姬仍出现黑底时：** 其所用的窗口捕获链路可能没有保留 Alpha，不能仅靠输出窗口解决。可点击“复制透明源地址”，先启动同传，再把地址添加到直播软件内置的“浏览器/网页来源”；默认地址为 `http://127.0.0.1:8765/overlay`。这个页面直接输出透明背景和当前字幕，不显示状态、历史列表或等待提示，不需要打开 Edge、不需要安装扩展、也不需要抠像。可按 1350×260 设置来源尺寸，或按直播布局调整。若直播姬版本不支持网页来源，可在 OBS 使用该透明来源完成合成。检查实际直播合成画面，而不只是窗口本身。

字幕模式仅保留“桌面透明悬浮窗”和“直播透明窗口（免抠像）”。透明网页来源也可通过“复制透明源地址”使用。

源码窗口预览：`python live_interpreter.py --preview-overlay --overlay-window-mode alpha --overlay-font-size 32`。预览不会启动 HTTP 服务，透明网页来源需在实际同传服务运行时使用。

## Windows 便携版 / 安装版 & macOS 应用

- **Windows（统一现代 UI 便携版）**：从 [v0.8.0 发行版](https://github.com/starry335/live-interpreter/releases/tag/v0.8.0) 下载 `LiveInterpreter-v0.8.0-desktop-portable.zip` 解压后直接运行 `LiveInterpreter.exe`（基于 Windows 内置 WebView2 + Tauri v2）。自带后端运行时（`LiveInterpreterBackend.exe`）、透明字幕窗、单应用音频采集（`ProcessAudio.exe`）与浏览器扩展，无需安装 Python 或 FFmpeg。源码构建：`.\build_desktop_win.ps1`。
- **macOS（14.2+ Apple Silicon）**：从 [v0.8.1 发行版](https://github.com/starry335/live-interpreter/releases/tag/v0.8.1) 下载 `LiveInterpreter-v0.8.1-desktop-macOS-arm64.dmg`，拖入「应用程序」即可运行（首次打开如遇系统拦截，请在「系统设置 → 隐私与安全性」点「仍要打开」或在终端执行 `xattr -dr com.apple.quarantine "/Applications/Live Interpreter.app"`）。源码构建：`./build_desktop_mac.sh`（正式发布包可加 `LIVE_INTERPRETER_RELEASE=1`）；原 SwiftUI 构建脚本 `./build_mac.sh` 亦同步保留。

升级前请先停止同传并关闭旧版软件，免安装版完整解压到目录后启动即可；用户配置保留在系统应用数据目录（Windows `%LOCALAPPDATA%\LiveInterpreter\` / macOS `~/Library/Application Support/LiveInterpreter/`），升级不丢失配置与本地识别运行时；若本地配置落后于新版默认结构（`SETTINGS_VERSION = 7`），软件会自动将已下线引擎与旧版默认参数安全回退到新版默认。Edge/Chrome 扩展更新后请在扩展管理页重新加载并刷新视频标签页。

更新公告可在仓库 Releases 查看；也可在 GitHub 点击 Watch → Custom → Releases 订阅发布通知。旧版没有内置推送通道，发布不会自动更新已安装的软件。

`v0.2.2` 支持云端工作进程异常后的自动重连，退避间隔为 1、2、4、8、16、30 秒，稳定运行一分钟后重置退避。重连期间本地 HTTP 服务和字幕窗口持续运行，已有字幕的停留计时暂停；恢复后从当前实时音频继续翻译，不补播断线期间的音频。每次新连接使用独立会话编号，重复句子不会覆盖旧字幕。

桌面窗口拖动和缩放后会自动保存位置与尺寸到工作目录的 `overlay_window.json`，下次启动恢复原位置；Edge 字幕使用扩展本身保存的位置，云端重连不会重新创建页面字幕。重连原因记录在工作目录的 `cloud_recovery.log`，日志达到 512 KB 时轮换，最多保留两个备份。

便携版 / 安装版支持：

- 阿里云 `Qwen3.1-audio` 流式识别 + 六种可选文本翻译模型（默认主识别引擎，分块连续字幕、专名判定层、精确热词）。
- 本地离线日语识别引擎 **Haas-ja v1.5**（可作零成本主识别引擎或离线热备，首次选用时按需下载 ~330 MB 独立运行时与权重）。
- 阿里云 `Paraformer-Realtime-V2` 自动热备（云端主引擎断线/卡顿时自动切换兜底）。
- Windows 默认电脑声音（WASAPI Loopback）与单应用独立音频采集（`ProcessAudio.exe`）。
- Edge / Chrome 当前标签页独立音频、网页内字幕和可选画面辅助。
- 桌面透明字幕悬浮窗与 OBS / 直播姬逐像素 Alpha 透明窗口（免抠像）。

启动后直接填写阿里云百炼 API Key；Qwen3.1 streaming 可填写同地域的 Workspace ID 以获得更稳定的专属连接（不填也可走公共域名）。凭证只传给本次后台进程，不写入安装目录或仓库。

安装版不包含 FunASR、Nemotron、本地 Qwen 模型和屏幕录制所需的 FFmpeg。这些本地开发功能仍可从源码运行，并通过环境变量指定已有环境：

```powershell
$env:LIVE_INTERPRETER_ENV = "C:\path\to\python-env"
$env:FUNASR_ROOT = "C:\path\to\FunAsr"
```

不要把真实凭证写入仓库；环境变量方式可参考 [`.env.example`](.env.example)。

## 0. 安装并打开

安装后从开始菜单或桌面快捷方式打开：

```text
Live Interpreter
```

图形界面可以选择 Edge 当前标签页或 Windows 默认电脑声音、填写凭证并启动/停止同传。点击“打开字幕页”时，如果后台尚未启动，启动器会先启动服务，等 `127.0.0.1:8765` 可访问后再打开浏览器。

## Edge 当前标签页模式

这个模式只识别当前选择的 Edge 标签页，并把字幕直接显示在网页内，适合直播软件按窗口采集：

1. 在启动器的“音频设备”中选择“Edge 当前标签页 (浏览器扩展)”。
2. 填写阿里云 API Key 和 Workspace ID，并启动同传。
3. 点击“Edge插件目录”。
4. 打开 `edge://extensions`，开启“开发人员模式”，选择“加载解压缩的扩展”，加载该目录。
5. 打开需要翻译的视频标签页，点击扩展，再点击“翻译当前标签页”。

扩展只发送当前标签页的 16 kHz 单声道音频，不会采集桌面或其他软件的声音。直播软件只需选择该 Edge 窗口；字幕已在网页内部，因此无需显示器采集。原生全屏同样支持，画中画窗口不支持页面字幕覆盖。

Qwen3.5/Qwen3.8 LiveTranslate 已从产品移除；当前标签页音频可配合 Paraformer 或 Qwen3.1 streaming / Gummy 使用。插件字幕会同步主程序的背景、颜色、字体、描边、字距、字宽和对齐设置。

优先选择音频设备：

```text
默认电脑声音 (WASAPI Loopback)
```

这个模式直接捕获 Windows 当前默认播放设备的声音，不需要 VoiceMeeter。如果“测试音量”显示没有声音，请检查浏览器标签页没有静音，并在 Windows 音量合成器里确认浏览器输出设备是当前默认扬声器/耳机。

## 1. 查看可用音频设备

```powershell
.\run_live_interpreter.bat --list-devices
```

从输出里选择一个 `(audio)` 设备。当前机器检测到的可用设备包括：

- `麦克风阵列 (Realtek(R) Audio)`
- `麦克风阵列 (网易虚拟音频设备)`
- `VoiceMeeter Aux Output (VB-Audio VoiceMeeter AUX VAIO)`
- `VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)`

如果使用 VoiceMeeter/麦克风等 DirectShow 设备，需要把系统声音路由到对应录音设备；否则会录到静音。推荐优先使用 `默认电脑声音 (WASAPI Loopback)`。

## 2. 启动透明字幕窗口

```powershell
.\run_live_interpreter.bat --audio-device "VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)"
```

启动后会出现一个透明置顶字幕窗口：

- 字幕窗口是深色半透明面板，默认同时显示原文和译文。
- 左键拖动整块窗口。
- 右键关闭窗口并停止同传，也可以点面板右上角 `×`。
- 浏览器字幕页仍会同时启动，地址是 `http://127.0.0.1:8765`。

Qwen3.1 streaming、Paraformer 和 Gummy 模式会持续发送 16 kHz 单声道 PCM，并直接显示云端返回的中间翻译和最终翻译。FunASR/Qwen 本地模式首次加载模型会比较慢。

## 3. 原文显示

新版默认显示原文。如果要隐藏原文：

```powershell
.\run_live_interpreter.bat --audio-device "__wasapi_loopback__" --overlay-hide-source
```

## 自动保存配置（v0.3.2）

修改界面设置后会自动保存，正常退出时立即写入；重新打开软件会恢复上次配置，启动后不会自动调用模型。
保存范围包括 API Key、Workspace ID、地域、模型、源/目标语言、音频设备、断句静音、分段秒数、字号、停留秒数、字幕位置、端口、字幕模式、各项开关、工作目录和外部热词表路径。
配置文件为 `%LOCALAPPDATA%\LiveInterpreter\settings.json`，与安装目录分开，覆盖安装不会覆盖该文件。
API Key 使用当前 Windows 用户的 DPAPI 加密保存，文件中不写入明文 Key；换电脑或 Windows 用户后可能需要重新填写。
清空 API Key 后也会保存清空状态；当上次音频设备不可用时会提示并选择可用设备。

## 热词记忆（v0.3.2）

主窗口点击“热词记忆”，每行填写 `原词 = 固定译法`，例如 `山田リョウ = 山田凉`。
安装后默认启用 PR 原有词表，无需选择文件。自行添加的词会叠加到内置词表，同名原词优先采用自定义译法。
编辑窗口只显示自行添加的词；清空自定义词不会清空内置词表。可以单独取消“使用内置 PR 词表”，或关闭全部热词功能。
支持最多 200 条自定义词，可编辑、删除或停用；保存后下次启动同传生效。同传运行时请先停止再保存。
词表保存在当前 Windows 用户的 `%LOCALAPPDATA%\LiveInterpreter\hotwords.json`，重启和更换工作目录后仍保留。
只保存用户确认的词条，不会自动学习字幕，也不保存 API Key。词表按目标语言编写，切换目标语言时请检查译法。

- Qwen 3.5／3.8 LiveTranslate：通过官方 `translation.corpus.phrases` 配置会话热词。
- Paraformer：自动创建并缓存识别热词词库，通过 `vocabulary_id` 使用；创建失败会提示并降级，继续使用翻译术语。
- Paraformer + Qwen-MT：通过官方 `translation_options.terms` 提供当前句子命中的术语，最长匹配优先，单次最多 48 条。
- Paraformer + 普通大模型：把当前句子命中的原词和译法作为术语参考。
- Gummy：外部词表仅用于已配置的禁写词纠正；本地模型暂不使用热词表。

吸收 [PR #1](https://github.com/starry335/live-interpreter/pull/1) 的统一热词链路、示例词库和评测工具。
主窗口的“外部热词表”支持 UTF-8 文本和 `kb-terms/v1` JSON，选择后优先使用外部词表；点击“恢复默认”恢复内置词表与个人记忆设置。
当前默认词表为 `hotwords/yumemita_bangdream_strict.txt`；`hotwords/yumemita_bangdream.txt` 是历史 expanded 词表，保留识别词、翻译别名和禁写纠正，针对日语直播翻译成中文的场景。

```text
あられ => 阿拉蕾
ユノ
~戦国ユーノ => 由乃
!战国由乃 => 由乃
```

以上分别表示识别与翻译热词、仅识别词、仅翻译别名和输出禁写纠正。识别误写应标记为 `~`，避免注册进 ASR 强化错误。
完整格式、限制及作者的离线评测见 [热词设计说明](docs/hotwords.md)；作者的评测结果未在本地重新调用付费模型验证。

启用后相应热词会发送至所选翻译服务，可能增加输入 Token；不会额外增加翻译请求次数。
热词用于引导译法，无法保证纠正所有语音识别错误或强制每次使用指定译法。
接口依据：[实时同传热词](https://help.aliyun.com/zh/model-studio/qwen3-5-livetranslate-flash-realtime)、[Qwen-MT 术语干预](https://help.aliyun.com/zh/model-studio/machine-translation)。

## 4. 调整透明窗口

```powershell
.\run_live_interpreter.bat --audio-device "VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)" --overlay-geometry 1200x260+80+680 --overlay-font-size 40
```

常用窗口参数：

```text
--overlay-geometry 1350x260+45+620    宽x高+左上角X+左上角Y
--overlay-font-size 32                字幕字号
--overlay-hold-seconds 8              实时字幕和批量字幕的最短停留秒数
--overlay-batch-min-chars 100         累积到接近两行后再刷新
--overlay-batch-max-chars 215         单批字幕最大字符数
--overlay-color "#ffffff"             字幕颜色
--overlay-alpha 0.94                  窗口整体透明度
--overlay-show-source                 同时显示识别原文
--no-overlay                          不显示透明窗，只保留浏览器字幕页
```

## 5. 同时录制屏幕

此功能仅供源码开发模式使用，需要 FFmpeg；独立安装版中该选项为禁用状态。

```powershell
.\run_live_interpreter.bat --audio-device "VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)" --record-screen
```

屏幕录制会保存到 `runtime\recordings`。音频识别分段会保存到 `runtime\chunks`。

## 6. 校准双语 SRT 时间轴（WhisperX）

已有“原文在第一行、译文在第二行”的 SRT 时，用原声重新强制对齐原文，再保留译文：

```powershell
.\make_aligned_bilingual_srt.ps1 -Audio .\video.mp4 -SourceSrt .\subtitle.srt -Language ja
```

结果在 `outputs\subtitle.aligned.srt`。模型保存在 `models\whisperx`；日语对齐模型已预置在 `align-ja-ivy`，后续运行不需要联网下载。

```powershell
.\.whisperenv\Scripts\python.exe -m pip install whisperx
```

## 其他参数

```text
--source-language auto      源语言，支持 auto/zh/en/ja/ko/yue
--target-language Chinese   翻译目标语言
--asr-engine qwen3.1-audio 阿里云 Qwen3.1 streaming ASR + MT（默认，分块字幕）
--asr-engine local-asr     本地离线日语识别引擎 Haas-ja v1.5（零成本，可选配文本翻译）
--asr-engine paraformer-mt 阿里云 Paraformer-Realtime-V2 + 文本 MT（CLI 兼容 / 热备引擎）
--aliyun-workspace-id xxx   阿里云百炼 Workspace ID
--aliyun-region beijing     服务地域，可选 beijing/singapore
--visual-input              启用 Edge 当前标签页低频画面辅助
--no-visual-input           禁用画面上传
--asr-engine gummy          阿里云 Gummy 实时识别和翻译
--gummy-max-end-silence 500 云端 VAD 句末静音阈值，范围 200-6000 ms
--asr-engine sensevoice     使用本地多语言 SenseVoice
--translation-engine qwen   使用本地 Qwen 翻译；可设为 none 只显示识别文本
--chunk-seconds 1           仅本地模型使用；云端实时模式不按该秒数分段
--translation-max-new-tokens 72  限制单次翻译输出长度，降低等待时间
--overlay-live-mode         低延迟显示：先显示原文和“翻译中”，翻译完成后原地更新
--overlay-live-events 3     至少保留最近三句
--overlay-live-max-events 6 最多同时显示六句，防止窗口无限堆积
--overlay-batch-mode        批量停留显示：更稳定但延迟更高
--device auto               FunASR 设备，auto/cpu/cuda:0
--translate-device auto     Qwen 设备，auto/cpu/cuda:0
--port 8765                 浏览器字幕页端口
```

## 测试与复现（gold-v0.3）

流式翻译的公开测试集在
[bangdream-hotword-bench](https://github.com/HudsonHuang/bangdream-hotword-bench)：
32 条人工精标高光、92.4 分钟、16 kHz WAV + 中文 SRT，同时评**回显节奏 / 翻译质量 / 热词**。

本仓库现在包含评测代码、口径、小型 manifest 和可复现入口，见
[`bench/README.md`](bench/README.md) 与 [`docs/BENCHMARK_V03.md`](docs/BENCHMARK_V03.md)。
音频不提交 git，用 `python bench/download_data.py --with-audio` 从 Hugging Face 下载；
`tools/replay_stream.py` 负责按 1× 回放 WAV，`bench/eval/run_profile.py` 跑完整 32 条并聚合。

2–5 分钟参考结果：3.1 reference 首次中文 p50 **1.34 s**、charF1 **0.445**、人名召回 **92.3%**、成本 **2.74 元/h**；
Paraformer 基线分别是 1.77 s / 0.430 / 76.9% / 2.71 元/h。

## 维护与 Agent 入口

后续维护者或 Agent 修改词表前，请先阅读：

- [AGENTS.md](AGENTS.md)：维护入口、任务路由、冲突处理
- [docs/HOTWORD_RULES.md](docs/HOTWORD_RULES.md)：带稳定 ID 的规则、映射决策和例外

代码和测试是行为的最终来源；规则文档只维护决策，不复制代码结构。

## 依赖说明

独立安装版自带 Python 3.11 运行时、`websocket-client`、`certifi` 和 Tcl/Tk，只使用云端实时模型，不要求显卡。

`v0.2.1` 起安装版使用目录式运行时，不再在每次启动时把程序解压到 `%TEMP%`，更适合未安装开发环境、启用 Defender 或限制临时目录的电脑。云端工作进程使用 ASCII 安全的 JSON 传输字幕，因此不受 Windows GBK、UTF-8 等系统代码页影响；系统代理仍可用于访问阿里云，仅本机 `127.0.0.1` 字幕服务绕过代理。

源码开发模式可以继续复用本机环境和模型：

- Python：`E:\ANACONDA\envs\funasr_py38\python.exe`
- FFmpeg：`E:\ANACONDA\envs\funasr_py38\Library\bin\ffmpeg.exe`
- ASR：`E:\FunAsr\models\models\iic\SenseVoiceSmall`
- 本地翻译：`E:\FunAsr\models\Qwen\Qwen2___5-3B-Instruct-GPTQ-Int4`
- 云端实时翻译：阿里云百炼 Paraformer-Realtime-V2、Qwen3.1 streaming 或 `gummy-realtime-v1`
- 云端连接：`websocket-client 1.8.0`

云端实时模式需要联网并按阿里云百炼实际用量计费；本地模式不消耗云端调用额度。
