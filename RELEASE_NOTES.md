# Live Interpreter v0.9.2 — 一键导出脱敏转写日志（UTC / 中日文 / Decision）与隐私自查

本版新增面向用户的**一键转写日志导出**与**隐私自查**能力，提供 **Windows (x64) 便携正式包**（macOS 用户可继续使用 `v0.9.1` 或从本版源码通过 `./build_desktop_mac.sh` 构建）。

## 核心新增与改进

- **界面内一键导出可读转写日志（`.md` / `.txt`，可打开自查隐私）**：
  - 在「直播控制」与「运行日志」页新增 **「导出转写日志」** 入口，支持选择导出格式（默认 Markdown `.md`，可切纯文本 `.txt`）与时间范围（全部记录 / 今天 / 最近 7 天），一键导出至桌面。
  - 每条转写清晰记录：**UTC 时间**、**日文原文**、**中文译文**、**Decision 判定明细**（命中词、keep/drop、identity/kind、误报概率、读音直通/记忆命中、确认与拦截列表及耗时）、热词命中与会话模型配置，并自动过滤心跳与中间识别残片。
  - 导出内容**自动脱敏本机用户名路径与 Workspace ID，绝不包含任何 API Key**；导出完成后弹窗提供内联预览及 **「用记事本打开检查隐私」** / **「打开文件位置」** 按钮，方便用户删掉不想分享的片段并保存后再发送。
- **底层日志完整度与 UTC 时间戳补齐**：
  - `runtime_safety.py`、`qwen_asr_stream_worker.py` 与 `paraformer_mt_worker.py` 每日事件流（`runtime/logs/YYYY-MM-DD/events_*.jsonl`）统一写入毫秒级标准 ISO-8601 UTC 时间戳 `ts_utc`，并补全 `core_name_decision` 的 `term_confirmed` / `term_blocked` / `term_forced_surfaces` 字段；导出器同时向下兼容历史老日志（通过本机时区与 5 秒 UTC 心跳自动还原 UTC 时间）。
  - `haas_local_worker.py`（本地识别引擎）接入每日事件落盘，离线识别同样可导出完整转写日志。
- **随包附带 Windows 零 Python 双击导出脚本**：
  - 仓库与 Windows 便携包内同步附带 `tools/export_transcript_logs.bat`（基于 Windows 原生 PowerShell，无需安装 Python），已安装 `v0.8.x` / `v0.9.1` 的用户无需升级软件，双击脚本即可把历史日志脱敏导出到桌面并用记事本打开检查。

## 交付文件

- Windows (x64)：`LiveInterpreter-v0.9.2-desktop-portable.zip`、`SHA256SUMS-v0.9.2.txt`
- 独立零依赖导出脚本：`tools/export_transcript_logs.bat`

---

# Live Interpreter v0.9.1 — 中日字幕切换开关、可视热词词性与联网标注、字幕样式与稳定性全面升级

本版聚焦实播体验、字幕自定义能力与热词易用性升级，提供 **Windows (x64) 便携正式包** 与 **macOS (Apple Silicon) 正式安装包**。

## 核心新增与改进

- **「同时显示日文」一键开关（零重启实时生效）**：
  - 默认同时显示日文原文与中文译文，满足对照观看需求。
  - 在「直播控制」与「字幕外观」页新增直观的拨动开关，直播中随时一键关闭日文原文；透明字幕浮窗、OBS / 直播姬 `/overlay` 透明网页源、桌面实时监视器与网页字幕页均在 100ms 内同步切换，仅保留中文译文。
- **可视词性热词库 + `Qwen3.8-Max` 联网自动标词性 + 运行中热重载**：
  - 「热词词库」升级为**可视词性标签列表**（保留一键切换纯文本编辑），每个词条直观展示词性标签（人物 / 乐队 / 作品 / 游戏 / 歌曲 / 吉祥物 / 公司 / 梗）、关系层级与简短背景说明，支持搜索、行内调整词性与单条删除。
  - 新增轻量「智能添加热词」入口：输入 1 个或多个词条后，后台并行调用您已配置的百炼 `Qwen3.8-Max` 与联网搜索自动调研背景、标注词性与防误触分区，展示标签确认条供微调，点击「确定添加」即统一写入个人词表与自定义词性库。
  - 支持**同传运行中热词实时重载**，新增或修改热词后无需重启软件即可生效；运行日志同步补充热词命中与 `原文 => 译文` 记录。
  - 内置词表补录仲町あられ常用爱称 `あめち` / `アメチ`，并随仓库及便携安装包一并附带《热词与词性添加指南》（`docs/HOTWORD_GUIDE.md`）与标准热词入库 Skill（`.agents/skills/hotword-onboarding/SKILL.md`）。
- **字幕外观与渲染能力升级**：
  - 支持按成员预设独立保存当前句、上一句历史字幕、描边与背景色，新增「上一句透明度」滑块与自由拖拽位置保存。
  - 统一原生透明浮窗、预览窗、OBS `/overlay` 浏览器源与扩展的三层描边渲染（外黑边 + 成员色描边 + 填充/梦限大渐变）。
  - 单应用音频选择器新增应用真实图标显示，快速辨认 Chrome / Edge / 游戏等音频来源。
- **Windows 高分屏与稳定性专项修复**：
  - 修复 Windows 200% HiDPI 下原生透明字幕浮窗字体、描边与窗口坐标缩放偏小问题，以及外观配置文件并发读写锁竞争。
  - 修复 `/overlay-state` 行数截断、空工作目录路径解析、深色模式切换、Tauri 退出时后台进程树回收（零残留进程）及多项在线识别/翻译边界问题。

## 交付文件

- Windows (x64)：`LiveInterpreter-v0.9.1-desktop-portable.zip`
- macOS (Apple Silicon arm64)：`LiveInterpreter-v0.9.1-desktop-macOS-arm64.dmg`
- 校验文件：`SHA256SUMS-v0.9.1.txt`

---

# Live Interpreter v0.8.1 — macOS 正式版发布与多项 macOS 实机问题修复

本版为 **macOS 专项发布版**（仅包含 macOS Apple Silicon 安装包；Windows 用户请继续使用 `v0.8.0`），基于 macOS 真机直播实测修复了多处影响系统音频采集、后台进程回收、密钥状态识别、打包体积与构建链路的严重问题。

## 修复与改进

- **修复 macOS 默认系统音频采集静音（`macos/ProcessAudio.swift`）**：
  - `runTapCapture` 曾将 `tapDescription.isExclusive` 强制改写为 `false`，导致 `CATapDescription(stereoGlobalTapButExcludeProcesses:)` 全局系统音频采集模式（`默认电脑声音 (macOS 系统音频)`）始终输出静音；移除该覆盖后系统全局采集与单应用采集均恢复正常。
- **修复 macOS 停止同传后子进程残留（`session_supervisor.py`）**：
  - 修复 POSIX 环境下 `Session._reap_group()` 在根进程退出后调用 `os.getpgid(pid)` 触发 `ProcessLookupError` 的问题，改为在会话启动时记录进程组 ID 并安全回收整个进程组；补充 `SIGTERM` 清理钩子，确保停止同传或退出应用时 `ProcessAudio` / `SubtitleOverlay` 与后端进程树无残留。
- **修复旧版 `dev-file` 密钥状态误报与测试音量报错提示（`session_supervisor.py` / `live_interpreter.py`）**：
  - macOS 下不再将旧 SwiftUI 开发版遗留的 `dev-file` 或跨平台 `dpapi:` 标记误判为已配置 API Key，避免界面显示已配置但启动报错；`--test-audio` 超时或权限失败时直接输出可读中文提示，不再暴露原始 `fatal_error` JSON。
- **修复 macOS Tauri 打包与后端精简（`LiveInterpreterBackendMac.spec` / `pyinstaller_local_runtime.py` / `build_desktop_mac.sh`）**：
  - 补齐 `LiveInterpreterBackendMac.spec` 中 v0.8 新增模块并排除 `numpy`/`soundfile`/`sentencepiece`/`safetensors`，修复 `pyinstaller_local_runtime` 探针污染 `sys.path` 导致本地运行时包被误打进主包的问题，macOS 安装包体积压缩至约 14 MB。
  - 修复 `build_desktop_mac.sh` 可执行权限，导出 `SDKROOT` 避免新 Beta SDK 导致 Rust/Clang 链接失败，补充 `NSAppTransportSecurity`（`NSAllowsLocalNetworking`）与 `LIVE_INTERPRETER_RELEASE=1` 正式包签名路径。
- **修复「备用识别」下拉选择「无」回弹（`desktop/src/components/AudioEngineView.tsx`）**：
  - 下拉框选择「无」时直接关闭 `asr_backup`，不再自动弹回默认备用引擎。

## macOS 真机实测验证

已在 macOS (Apple Silicon) 配合 Chrome 梦限大直播实际音频完成端到端实测，确认以下组合及功能正常：
- `Qwen3.1` + `Paraformer` 热备 + `qwen3.8-max`（含内置专名词表、透明浮窗）
- `Qwen3.1` + `本地识别` 热备 + `qwen-mt-flash`
- `Qwen3.1` + 无热备 + `deepseek-v4.1-flash-1214`
- `本地识别（Haas-ja v1.5）` + `qwen3.8-flash` 与纯离线无翻译模式
- macOS 单应用音频采集（Google Chrome）与系统全局音频采集（`默认电脑声音 (macOS 系统音频)`）

## 交付文件

- macOS (Apple Silicon arm64)：`LiveInterpreter-v0.8.1-desktop-macOS-arm64.dmg`、`SHA256SUMS-v0.8.1.txt`

---

# Live Interpreter v0.8.0 — 跨端统一现代 UI（Tauri v2）与 +25% 宽屏字幕

本版落地 **Tauri v2 + `session_supervisor` Sidecar** 跨端统一桌面客户端（一次实现、Windows / macOS 同步共享），将 Windows 界面全面拉齐至 macOS 现代五页侧栏质感；同时响应用户反馈，将各端字幕显示区域默认宽度与单屏字数容量统一扩宽 **+25%**，显著减少长句换行。

## 核心新增与变更

- **双端统一现代桌面 UI（`desktop/`，Tauri v2 + React + Tailwind CSS）**：
  - 完整复刻并统一 5 页侧栏界面：**直播控制**、**音频与引擎**、**字幕外观**（带实时 Alpha 预览台与成员色卡）、**热词词库**（5 分区编辑器）、**运行日志**，以及单应用音频选择器、翻译收费对比表、本地引擎一键安装进度条与浅/深色自适应主题。
  - Windows 与 macOS 共用同一份前端与 Rust 原生壳代码；后端全部收口至 `LiveInterpreterBackend --supervisor` 本地 HTTP+Token 控制面，不再维护重复的表单/参数拼装逻辑。
- **Supervisor 控制面补齐（`session_supervisor.py`）**：
  - 新增写密不读密 `POST /api/api-key`（Windows DPAPI / macOS 钥匙串）、`GET/PUT /api/appearance`、`POST /api/appearance/reset`、`GET/POST /api/preview-overlay`、`POST /api/test-audio`、`GET/PUT /api/hotwords`、`GET /api/meta`、`POST /api/shutdown` 与严格本地来源 CORS，支持 `--port 0` 动态分配空闲端口。
- **版本升级回退默认 & 主识别引擎收敛（`SETTINGS_VERSION = 7`）**：
  - 引入版本化配置自动回退默认机制：程序升级而本地 `settings.json` 仍为旧版本时，已下线选项与旧版默认配置自动回退至当前默认（同时保留合法的个人设置）。
  - 主识别引擎下拉收敛为 **Qwen3.1** 与 **本地识别（离线）**，去掉 Paraformer / Gummy 主引擎选项（Paraformer 保留在备用引擎作为自动热备）；老用户主引擎为 Paraformer / Gummy 时升级后自动回退为 Qwen3.1 + Paraformer 热备。
  - 选择本地识别作为主引擎时弹窗提示精简为「延迟会高一些，热词识别效果会差一些」。
  - 收费对比表移除 Paraformer 列/行，统一展示 **Qwen3.1 ASR（流式）** 与本地识别费用及组合估算。
- **字幕显示区域加宽 & 字数容量 +25%**：
  - 默认透明浮窗宽度由 `1080px` 调整为 **`1350px`**（`1350x260+45+620`），已有用户保存的窗口位置首次启动时自动按中心等比拓宽 1.25×（按显示器宽度自动限幅，不越界）。
  - 浏览器扩展字幕条宽度由 `min(980px, 90vw)` 拓宽至 **`min(1225px, 94vw)`**；网页字幕最大宽度由 `1040px` 拓宽至 **`1300px`**。
  - 批处理/实时字幕字数上限同步提升 +25%（`--overlay-batch-min-chars 100`、`--overlay-batch-max-chars 215`、`--overlay-live-max-chars 1500`）。

## 交付文件

- Windows：`LiveInterpreter-v0.8.0-desktop-portable.zip`、`SHA256SUMS-v0.8.0.txt`（通过 `build_desktop_win.ps1` 构建）。
- macOS：`LiveInterpreter-v0.8.0-desktop-macOS-arm64.dmg`（通过 `build_desktop_mac.sh` 构建）。

---

# Live Interpreter v0.7.0 — 本地识别引擎（Haas-ja v1.5）、宽屏字幕与原生 macOS

本版引入可作主/备 ASR 的本地日语识别引擎 **Haas-ja v1.5**，重构统一会话契约与可组合管线，新增原生 macOS 前端，将 DeepSeek 翻译模型从 `deepseek-v4.1-flash-1017` 升级为 `deepseek-v4.1-flash-1214`，并将全端字幕显示宽度与字数容量拓宽 **+25%** 以减少长句换行。

## 核心新增与变更

- **本地识别引擎（Haas-ja v1.5）**：
  - 支持作为零成本主识别引擎或云端卡顿时的离线热备，与云端引擎共享同一套内置词表与翻译管线。
  - 运行时（PyTorch 等）与 176 MB 模型权重按需隔离安装至应用数据目录，支持 HTTP Range 断点续传、HF commit 锁定与 SHA-256 校验；Windows 实测（i5-9400F 纯 CPU）RTF ~0.145。
  - 自适应底噪 `EnergyVad` 适配低音量 Windows WASAPI 桌面音频；离线/无翻译模式字幕浮窗自动降级显示识别原文。
- **字幕显示区域加宽 & 字数容量 +25%**：
  - 透明浮窗默认宽度由 `1080px` 拓宽至 **`1350px`**（`1350x260+45+620`）；已有用户保存的窗口位置首次启动时自动按中心等比拓宽 `1.25×`（按显示器宽度自动限幅防越界）。
  - 浏览器扩展字幕条宽度由 `min(980px, 90vw)` 拓宽至 **`min(1225px, 94vw)`**，网页字幕最大宽度由 `1040px` 拓宽至 **`1300px`**。
  - 批处理与实时字幕字数预算同步提升 +25%（`--overlay-batch-min-chars 100`、`--overlay-batch-max-chars 215`、`--overlay-live-max-chars 1500`）。
- **统一契约与可组合管线**：
  - `session_config.py` / `engine_pairing.py` 统一两端默认值、主备互斥、参数拼装与能力矩阵；默认主引擎为 **Qwen3.1** + **Paraformer 热备** + **`qwen3.8-max`**。
  - `stages.py` / `pipeline.py` 解耦识别、词表与翻译模块；新增 `session_supervisor.py` 统一会话生命周期与进程树回收。
- **翻译模型更新**：
  - `deepseek-v4.1-flash-1017` 升级为 `deepseek-v4.1-flash-1214`（旧配置文件启动时自动平滑迁移，忙/闲时单价不变）。
- **原生 macOS 支持**：
  - 新增 SwiftUI 前端、CoreAudio 单应用采集（`ProcessAudio`）、原生透明浮窗（`SubtitleOverlay`）及稳定开发签名脚本（`build_mac.sh` / `macos/dev-signing.sh`）。

## 交付文件

- Windows：`LiveInterpreter-v0.7.0-portable.zip`、`SHA256SUMS-v0.7.0.txt`
- macOS：支持通过 `./build_mac.sh` 构建 `LiveInterpreter-v0.7.0-macOS-arm64.dmg`

---

# Live Interpreter v0.6.0 — Our Notes 关联词表与译名规范优化

本版扩充了 **Our Notes 五团 25 人**及关联专名译名覆盖，统一了日语敬辞与团体写法规范，并针对真实直播常见错译做了系统性修正。

## 主要变更

- **Our Notes 词表扩充**：新增 MyGO、Ave Mujica、梦限大MewType、millsage、一家Dumb Rock 等关联团体与成员常用译名，支持在界面中按分组勾选。
- **敬辞与译名规范**：统一人物敬称（`さん` →「桑」、`ちゃん` →「酱」），保留社区习惯称呼（如 `さきちゃん` →「小祥」、`ともりちゃん` →「灯酱」、`あのんちゃん` →「爱音酱」），减少「先生 / 小姐」等机翻腔。
- **团体名与符号清理**：统一官方/英文写法（`MyGO`、`Ave Mujica`、`millsage`、`一家Dumb Rock`、`梦限大MewType`），移除多余装饰符号，清理历史错写。
- **启动与兼容性**：完善启动参数透传与回归测试覆盖，保持与旧版引擎的向后兼容。

## 下载与安装

- Windows：`LiveInterpreter-Setup-v0.6.0.exe`（推荐）、`LiveInterpreter-v0.6.0-portable.zip`、`LiveInterpreter_Edge_Extension-v0.6.0.zip`、`SHA256SUMS-v0.6.0.txt`。
- 需要自己的阿里云百炼北京 API Key；Qwen 引擎还需要同地域 Workspace ID。
- 按应用采集需要 Windows build 20348 或更新版本。
