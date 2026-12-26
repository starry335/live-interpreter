<div align="center">

<img src="desktop/src-tauri/icons/icon.png" width="96" height="96" alt="Live Interpreter" />

<h1>Live Interpreter</h1>

<p>
  <strong>为 夢限大みゅーたいぷ（梦限大）直播优化的实时日语同声传译字幕软件</strong>
</p>

<p>
  高准确度人名与专名识别 · 免虚拟声卡单应用采音 · 透明置顶浮窗与 OBS 免抠像源 · macOS &amp; Windows
</p>

<p>
  <a href="https://github.com/starry335/live-interpreter/releases/tag/v0.8.1"><img src="https://img.shields.io/badge/macOS-v0.8.1_(Apple_Silicon)-0AAAF0?style=flat-square&logo=apple&logoColor=white" alt="macOS v0.8.1" /></a>
  <a href="https://github.com/starry335/live-interpreter/releases/tag/v0.8.0"><img src="https://img.shields.io/badge/Windows-v0.8.0_(x64)-FF7788?style=flat-square" alt="Windows v0.8.0" /></a>
  <a href="https://github.com/starry335/live-interpreter/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/starry335/live-interpreter/tests.yml?branch=main&style=flat-square&label=CI" alt="CI" /></a>
</p>

<p>
  <a href="#下载与安装">下载安装</a> ·
  <a href="#三步上手">三步上手</a> ·
  <a href="#为什么人名识别更准">人名识别为什么准</a> ·
  <a href="#识别与翻译引擎">引擎与费用</a> ·
  <a href="#文档导航">进阶文档</a>
</p>

</div>

---

看日语直播时，通用实时翻译最容易翻车的地方就是人名和团名。听到「千石ユノ」翻成「战国由乃」，听到「ののちゃん」翻成「那个小姑娘」，听到「夢限大みゅーたいぷ」翻成「无限大类型」，看久了很难不出戏。

**Live Interpreter** 专门围绕梦限大（以及 BanG Dream! 关联企划）的直播语境设计，直接采集浏览器或系统声音，把低延迟中文实时字幕叠在画面上。

## 下载与安装

| 平台 | 最新版本 | 直接下载 | 系统要求 |
|---|---|---|---|
| **macOS** | [v0.8.1](https://github.com/starry335/live-interpreter/releases/tag/v0.8.1) | [LiveInterpreter-v0.8.1-desktop-macOS-arm64.dmg](https://github.com/starry335/live-interpreter/releases/download/v0.8.1/LiveInterpreter-v0.8.1-desktop-macOS-arm64.dmg)（13.5 MB） | macOS 14.2+（Apple Silicon） |
| **Windows** | [v0.8.0](https://github.com/starry335/live-interpreter/releases/tag/v0.8.0) | [LiveInterpreter-v0.8.0-desktop-portable.zip](https://github.com/starry335/live-interpreter/releases/download/v0.8.0/LiveInterpreter-v0.8.0-desktop-portable.zip)（15.7 MB，解压即用） | Windows 10 / 11（64 位） |

> 个人配置、加密保存的 API Key 与已下载的本地模型存放在系统应用数据目录中，覆盖升级不会丢失。各版本变更见 [RELEASE_NOTES.md](RELEASE_NOTES.md)。

<details>
<summary>macOS 首次打开提示「无法验证开发者」或无声怎么办？</summary>

1. 社区开源包采用 ad-hoc 签名，未做苹果公证。将 `Live Interpreter.app` 拖入「应用程序」后，首次打开若被拦截，可在「系统设置 > 隐私与安全性」点「仍要打开」，或在终端运行：
   ```bash
   xattr -dr com.apple.quarantine "/Applications/Live Interpreter.app"
   ```
2. 首次采集系统或浏览器声音时，macOS 会弹出「仅系统音频录音」授权提示，点击「允许」即可（之后可在「系统设置 > 隐私与安全性 > 屏幕与系统录音」中管理）。

</details>

## 为什么人名识别更准

通用翻译工具通常把热词平铺塞进一段提示词。短名字（比如 `ゆの`、`りつ`）硬塞进去容易误伤普通日语词，而把语音误写直接注册进 ASR 又会反向带偏识别。

我们按真实直播音频把整条专名链路拆成了三层：

1. **关系分层词表**：覆盖梦限大本团五人（仲町阿拉蕾、宫永野乃花、峰月律、藤都子、千石由乃）与 BanG Dream! Our Notes 五团 25 人（MyGO!!!!!、Ave Mujica、millsage、一家Dumb Rock! 等），按关系远近分三档，在界面里可按需勾选。
2. **上下文判定与跨句记忆**：遇到容易和普通词撞车的短称呼时，专名判定层（Decision）结合上下文和词性先判断是不是在叫人，确认后本场直播自动记住；常见识别误写只留在译文纠偏层，不反向污染 ASR。
3. **敬辞与社区习惯译法**：统一处理敬辞（`さん` 译为「桑」，`ちゃん` 译为「酱」），同时保留社区习惯叫法，减少「先生 / 小姐」之类的机翻腔。

| 直播里常听到的词 | 常见机翻错写 | Live Interpreter 输出 |
|---|---|---|
| `夢限大みゅーたいぷ` / `無限大タイプ` | 无限大类型 / 无限大暗类型 | 梦限大MewType |
| `千石ユノ` / `千石さん` | 战国由乃 / 千石先生 | 千石由乃 / 千石桑 |
| `ののちゃん` / `あられちゃん` | 野野 / 冰雹酱 | 野乃酱 / 阿拉蕾酱 |
| `さきちゃん` / `ともりちゃん` | 小咲 / 灯子 | 小祥 / 灯酱 |

在公开的 92 分钟梦限大真实直播高光测试集 [gold-v0.3](docs/BENCHMARK_V03.md) 上，`Qwen3.1` 路线实测首次中文出字中位数 **1.34 秒**、端到端人名召回 **92.3%**；规则与判定层在文本专名基准上召回 **95.7%**、精度 **100%**。

## 主要功能

| 模块 | 说明 |
|---|---|
| 免虚拟声卡采音 | macOS 原生 CoreAudio Process Tap，Windows 原生 WASAPI 进程环回；点「选择应用」即可只采 Chrome / Edge / Safari，边看播边连麦或切歌互不串音。 |
| 透明字幕浮窗与推流 | 内置五位成员应援色与梦限大团色渐变、1350px 宽屏排版、逐像素 Alpha 透明置顶窗；推流或录屏时支持 OBS 窗口捕获及免抠像透明网页源（`http://127.0.0.1:8765/overlay`）。 |
| 云端高精度 + 离线零成本 | 默认阿里云百炼 `Qwen3.1` 流式识别配 `Paraformer` 断线热备；也可以切到本地离线日语引擎 `Haas-ja v1.5`（首次选用按需下载约 330 MB 运行时与权重）。 |
| 本机加密存密 | API Key 仅保存在 macOS 钥匙串或 Windows DPAPI 加密区，不写明文，也不进日志。 |

## 三步上手

1. 打开软件，在「音频与引擎」填入阿里云百炼（北京地域）API Key（工作空间级 Key 一并填写 Workspace ID）。如果只想零成本离线体验，把识别引擎切到「本地识别」，按提示一键安装运行时即可。
2. 点击「选择应用…」选中正在播直播的 Chrome / Safari / Edge（或直接选系统默认声音），点「测试音量」确认有声。
3. 点击右上角「启动同传」，透明字幕窗会自动浮在画面上方。想先调字号、颜色和位置，可以先点「预览字幕窗」（本地样例，不产生模型费用）。

## 识别与翻译引擎

软件内置了费用对比表，按阿里云百炼北京地域价格与 887 秒真实直播样本估算每小时成本（最终扣费以阿里云账单为准）：

| 引擎组合 | 适用场景 | 估算费用（每小时） |
|---|---|---|
| `Qwen3.1` + `qwen3.8-max`（默认） | 专名与口语理解最稳，支持分块即时上屏与 Paraformer 热备 | 约 ¥1.02 |
| `Qwen3.1` + `deepseek-v4.1-flash-1214` | 性价比高，北京时间闲时单价减半 | 约 ¥0.34（闲时）至 ¥0.41（忙时） |
| `Qwen3.1` + `qwen-mt-flash` / `qwen3.8-flash` | 延迟最低，日常看播流畅省钱 | 约 ¥0.32 至 ¥0.33 |
| `本地识别 (Haas-ja v1.5)` | 离线零识别费，可配云端翻译或纯日文字幕（延迟略高，热词弱于云端） | ¥0（纯离线）或仅计翻译费 |

界面内还提供 `qwen-mt-plus` 与 `qwen-mt-lite` 可随时切换。

## 文档导航

进阶配置、推流接入、源码编译与评测复现都放在 `docs/` 下：

| 文档 | 内容 |
|---|---|
| [docs/GUIDE.md](docs/GUIDE.md) | OBS / 直播姬透明源、Chrome/Edge 标签页扩展、自定义热词语法、CLI 参数、双端打包与 WhisperX 对齐 |
| [docs/HOTWORD_RULES.md](docs/HOTWORD_RULES.md) | 梦限大 / BanG Dream! 词表分层规则、敬辞约定与专名例外清单 |
| [docs/BENCHMARK_V03.md](docs/BENCHMARK_V03.md) | 92 分钟真实直播评测集 `gold-v0.3` 指标与复现命令（另见 [bench/README.md](bench/README.md)） |
| [docs/STABILITY.md](docs/STABILITY.md) | 断线自动重连、热备切换与长直播稳定性说明 |
| [RELEASE_NOTES.md](RELEASE_NOTES.md) | 完整版本更新日志 |
| [AGENTS.md](AGENTS.md) | 词表维护流程与协作规范 |
