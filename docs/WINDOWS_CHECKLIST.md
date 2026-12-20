# Windows 侧验证清单（无法在 macOS 实测的部分）

本仓库只在 macOS 上开发。macOS 路径由真机验证覆盖；Windows 路径靠三件事保证：

1. **共享契约**：`session_config` 是唯一真源（默认值、校验、argv、能力矩阵），两端调用同一份代码；
2. **Windows 契约测试**：`test_windows_contract.py` 在 macOS 上模拟 `win32` / `os.name == "nt"`，钉住平台分支；
3. **本清单**：需要一台真实 Windows 机器手工确认的项。

改动涉及以下文件时，请同步更新本清单与 `test_windows_contract.py`。

## 1. 启动与配置

- [ ] `python live_interpreter_launcher.py` 能打开窗口，无异常堆栈（注意 `%TEMP%` 或控制台里的 traceback）。
- [ ] 界面默认值：识别引擎 = **Qwen3.1**，备用识别 = **Paraformer**，「ASR 自动热备」**已勾选**，翻译模型 = `qwen3.8-max`。
- [ ] 全新环境（删掉 `%LOCALAPPDATA%\LiveInterpreter\settings.json`）启动同样得到上述默认值——这是回归过一次的 bug，旧版本迁移逻辑会把全新安装误判为老用户。
- [ ] 语言、地域、断句、浮窗位置/字号与 macOS 一致（`test_session_config.FrontendDefaultParityTests` 已覆盖，但界面渲染仍需肉眼确认）。

## 2. API Key 与凭证

- [ ] 填入 Key 后重启，Key 仍在（Windows 走 DPAPI，密文以 `dpapi:` 开头写入 `settings.json`）。
- [ ] `settings.json` 中**不应**出现明文 `sk-`。
- [ ] 换一台 Windows 账户或复制 `settings.json` 到别的机器，Key 解不开时应给出可读错误，而不是静默清空。

## 3. 本地引擎与本地模型初始化（重点）

链路：界面「安装本地识别引擎」→ `LiveInterpreterBackend --prepare-local-engine` → `local_runtime` 解包 wheel + `local_asr_download` 拉权重 → `--verify-local-runtime`。

- [ ] 点击安装后**出现进度窗口**，进度条与百分比文本会更新（此前该方法缺失，点击必崩）。
- [ ] 安装目录存在：`%LOCALAPPDATA%\LiveInterpreter\local-runtime\win32-<arch>-py<XY>\`，内含 `torch\`、`numpy\`、`haas.py` 等。
- [ ] 模型存在：`%LOCALAPPDATA%\LiveInterpreter\models\haas-ja-ternary.safetensors`（约 176 MB）。
- [ ] 安装中断后重新点击，能断点续传而不是从头开始。
- [ ] 安装完成后重启程序，界面不再提示需要安装。
- [ ] `LiveInterpreterBackend --verify-local-runtime` 输出 `{"installed": true, "errors": {}}`。
- [ ] 选择本地引擎启动同传，日志出现 `realtime translation connected`，随后有中文译文（本地识别 + 云端翻译，需要 Key）。
- [ ] 断开网络启动本地引擎：识别仍工作，翻译失败时字幕降级为原文而**不崩溃**。

## 4. 音频采集

- [ ] 「默认电脑声音 (WASAPI Loopback)」能采到系统播放声音（`测试音量` 返回 `Audio input looks active.`）。
- [ ] 「Edge 当前标签页 (浏览器扩展)」配合扩展可用。
- [ ] 没有声音时提示文案指向 VoiceMeeter（Windows 版本），不出现 macOS 的权限建议。

## 5. 会话生命周期

- [ ] 启动同传后关闭主窗口，后台进程随之退出（任务管理器里不应残留 `LiveInterpreterBackend` / `ffmpeg`）。
- [ ] 直接杀掉主窗口进程（任务管理器结束任务），后台进程应在 ~2 秒内自行退出。
  - 说明：Windows 不会 reparent 子进程，`runtime_safety.parent_identity()` 用进程句柄存活检查实现，见 `test_windows_contract.ProcessLifecycleTests`。
- [ ] 端口被旧进程占用时（如上一次崩溃残留），启动会提示而不是静默失败。

## 6. 字幕浮窗

- [ ] 「桌面字幕」开启后浮窗置顶、可拖动、无黑底。
- [ ] `复制透明源地址` 得到的 `http://127.0.0.1:<port>/overlay` 能加入 OBS 作为浏览器源。
- [ ] 字号/颜色/位置改动立即生效。

## 7. 引擎矩阵

| 主引擎 | 期望 |
| --- | --- |
| Qwen3.1 | 需要 API Key + 建议填 Workspace ID；判定层/分块/精确热词可用 |
| Paraformer | 需要 API Key（北京地域）；判定层可用，分块/精确热词不可用（界面应置灰或不生效并提示） |
| 本地识别 | 不需要 Key 即可识别；翻译仍需要 Key；判定层可用 |

- [ ] 每个引擎启动后，「运行日志」里的 `hotwords:` / `session:` 行与所选引擎一致。
- [ ] 勾选当前引擎不支持的项时，日志出现 `[warn] 已勾选「…」，但当前引擎 … 不支持`。

## 记录方式

验证完成后，把有问题的项与截图/日志片段追加到本文件末尾的「验证记录」，不要直接删除本清单。