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
- `Qwen3.1` + `Paraformer` 热备 + `qwen3.8-max`（含热词、专名判定、透明浮窗）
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
  - 支持作为零成本主识别引擎或云端卡顿时的离线热备，与云端 worker 共用同一套判定层、术语表与翻译管线。
  - 运行时（PyTorch 等）与 176 MB 模型权重按需隔离安装至应用数据目录，支持 HTTP Range 断点续传、HF commit 锁定与 SHA-256 校验；Windows 实测（i5-9400F 纯 CPU）RTF ~0.145。
  - 自适应底噪 `EnergyVad` 适配低音量 Windows WASAPI 桌面音频；离线/无翻译模式字幕浮窗自动降级显示识别原文。
- **字幕显示区域加宽 & 字数容量 +25%**：
  - 透明浮窗默认宽度由 `1080px` 拓宽至 **`1350px`**（`1350x260+45+620`）；已有用户保存的窗口位置首次启动时自动按中心等比拓宽 `1.25×`（按显示器宽度自动限幅防越界）。
  - 浏览器扩展字幕条宽度由 `min(980px, 90vw)` 拓宽至 **`min(1225px, 94vw)`**，网页字幕最大宽度由 `1040px` 拓宽至 **`1300px`**。
  - 批处理与实时字幕字数预算同步提升 +25%（`--overlay-batch-min-chars 100`、`--overlay-batch-max-chars 215`、`--overlay-live-max-chars 1500`）。
- **统一契约与可组合管线**：
  - `session_config.py` / `engine_pairing.py` 统一两端默认值、主备互斥、参数拼装与能力矩阵；默认主引擎为 **Qwen3.1** + **Paraformer 热备** + **`qwen3.8-max`**。
  - `stages.py` / `pipeline.py` / `decision_gate.py` 解耦识别、判定、术语表与翻译；新增 `session_supervisor.py` 统一会话生命周期与进程树回收。
- **翻译模型更新**：
  - `deepseek-v4.1-flash-1017` 升级为 `deepseek-v4.1-flash-1214`（旧配置文件启动时自动平滑迁移，忙/闲时单价不变）。
- **原生 macOS 支持**：
  - 新增 SwiftUI 前端、CoreAudio 单应用采集（`ProcessAudio`）、原生透明浮窗（`SubtitleOverlay`）及稳定开发签名脚本（`build_mac.sh` / `macos/dev-signing.sh`）。

## 交付文件

- Windows：`LiveInterpreter-v0.7.0-portable.zip`、`SHA256SUMS-v0.7.0.txt`
- macOS：支持通过 `./build_mac.sh` 构建 `LiveInterpreter-v0.7.0-macOS-arm64.dmg`

---

# Live Interpreter v0.6.0 — Our Notes 词表与梦限大硬规则

本版把专名处理从“单点词表补词”推进到 **Our Notes 五团 25 人结构化词表**，并补上长词低权重 ASR、梦限大硬读音规则和 Decision 词性判断。它也累积了真实直播音频反馈后对敬辞、错写、短词候选和 chunk 术语裁决的修复。

## Our Notes 词表

- 新增 Our Notes 五团 / 25 人：
  - MyGO!!!!!
  - Ave Mujica
  - 夢限大みゅーたいぷ
  - millsage
  - 一家Dumb Rock!
- 5 个团体名、25 个成员全名、日文读音和常用短昵称进入 tier 2 / bangdream 一度词表。
- 同一人物的多种写法归并到同一实体，召回、判定和计分口径一致。
- 新成员补齐人物/乐队分类，Decision 按人物、乐队、作品、游戏等词性提问。
- `みあちゃん`、`あののか`、`ガルパ`、`アワーノーツ` 等实际直播变体按确认程度进入普通词表或候选。

## 敬辞与中文写法

- 人物名 + `さん` → `桑`，避免 MT 自行推断为“先生/小姐/女士”。
- 人物名 + `ちゃん` → `酱`。
- 词表显式例外优先，例如 `さきちゃん` → `小祥`、`ともりちゃん` → `灯酱`、`あのんちゃん` → `爱音酱`。
- `千石さん` / `千石由乃さん` → `千石桑` / `千石由乃桑`。
- 输出层兜底纠正 `千石先生`、`阿农酱`、`小咲`、`Soyo` 等固定错写。

## 团体名与符号清理

- `MyGO!!!!!`、`Ave Mujica`、`millsage` 保持英文名。
- `一家Dumb Rock!` / `一家愚石` → `一家Dumb Rock`。
- 去除不发音符号：`MyGO!!!!!`、`ゆめ∞みた`、`Pastel*Palettes`、`BanG Dream!` 等统一为无符号写法。
- 删除历史明显错写：`無限大名タイプ`、`無限大宮タイプ`、`中町あろる`、`ラカマチオルレ`、`宮永アノノカ`、`戦国ユーノ` 等。

## 梦限大硬读音规则

这是用户授权的项目语境例外：

```text
無限大                    → 夢限大
無限大 + タイプ类后缀     → 夢限大MewType
裸 無限                   → 保持 無限
```

- `無限大` 进入 ASR，weight 1。
- 新增实际 ASR 变体：`無限大ミュウタイプ`、`無限大闇タイプ`、`無限大みゅうたいぷ`。
- 只修改 MT 输入，不修改字幕 source。
- 输出兜底：`无限大暗类型` → `梦限大MewType`，`无限大` → `梦限大`。

## 长词 ASR

- 当前前端已勾选词表组中，源词长度 ≥5 的条目进入低权重 ASR，weight 1。
- 只从已勾选组取词：
  - 只勾梦限大 → 只加载梦限大组的长词；
  - 只勾邦多利其他 → 只加载邦多利组的长词；
  - family 同理。
- 短词仍走 MT / Decision，不因长词规则被抬进 ASR。
- `group` 导出会保留 `[candidates]`，不会丢失候选词。

## Decision 与短词

- `--term-decision-tier 2` 默认开启，覆盖邦多利一度成员/乐队。
- 跨句实体记忆默认开启；确认过的实体减少重复 Decision 调用。
- 新增短词候选词性判断：`湯の`、`夢見た`、`一家団欒`、`無限大` 等先召回，再问是否为普通名词/语法成分。
- Decision 同句 keep 后候选立即进入 `term_confirmed`，不需要等下一句。
- chunk 模式整句 term 裁决按 `sentence_id` 缓存，不再被第一个 chunk 消耗；final 后清理并带 TTL/上限兜底。

## 启动与兼容

- backend 接受并转发 `--term-decision-tier`。
- Qwen3.1 默认命令自动带最新 Decision/分块/精确热词参数。
- Paraformer 保持 legacy 整句链路，不接收 Qwen 专属参数。
- 新增启动参数回归测试，避免再次出现 unrecognized arguments。

## 验证

- 完整测试：**427 tests OK**。
- PR #7 CI：通过。
- gold-v0.3 文本层探针（现有 full run 的 ASR source，非完整音频重跑）：
  - 加权名字覆盖 **122 / 131 ≈ 0.931**
  - 23 个有 gold name mentions 的 clip 中 21 个至少命中一个名字
- 0.1 旧测试集仅作误召参考：Decision precision 约 **0.968**，少量虚警来自 `湯の` / `ゆの` 等短词；该数据集故意包含大量 hard negatives，不作为硬门槛。
- 未对 32 条 gold-v0.3 音频做完整端到端重跑。

## 下载与安装

- Windows：`LiveInterpreter-Setup-v0.6.0.exe`（推荐）、`LiveInterpreter-v0.6.0-portable.zip`、`LiveInterpreter_Edge_Extension-v0.6.0.zip`、`SHA256SUMS-v0.6.0.txt`。
- 需要自己的阿里云百炼北京 API Key；Qwen 引擎还需要同地域 Workspace ID。
- 按应用采集需要 Windows build 20348 或更新版本。

## 已知限制

- 仅提供 Windows 安装包。
- 硬规则 `無限大 → 夢限大` 可能误伤普通数学/日常语境，这是用户明确接受的取舍。
- `RAISE A SUILEN` 在游戏联动语境里可能指角色“露易丝”，保留候选/召回取舍。
- gold-v0.3 中 ASR source 完全没出现的名字，词表层无法恢复，只能重跑 ASR。
- `みあちゃん` / `あののか` 是低频特殊昵称，保留候选，不保证所有上下文都命中。
- 完整端到端音频评测和真实安装包 smoke test 仍需在发布前复测。
