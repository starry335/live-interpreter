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

## 验证记录

### 2026-12-26（Windows 11 AMD64 / i5-9400F / RTX 2060 / Python 3.13.3）

测试包：`LiveInterpreter-pr9-test-20261226.zip`（冻结版 `LiveInterpreter.exe` + `backend\LiveInterpreterBackend.exe`）

#### 已修复并实测通过的阻塞/严重问题
- **P0-1 本地运行时误下 32 位 wheel + `MANIFEST.json` 死锁**：`local_runtime.py` 改为按指针位宽精确筛选 `win_amd64` / `win32`，拒绝自由线程 `cp313t`，直接下载到 `.wheels` 缓存（消除双份缓存，磁盘占用 **979.4 MB → 758.4 MB**），先验证导入再写 `MANIFEST.json`。
- **P0-2 Tk 安装进度窗死锁 / 源码入口错 / 跨版本检测**：`live_interpreter_launcher.py` 改用 `wait_variable` 保持进度窗刷新、新增 `backend_dispatcher_prefix()`、冻结版/跨 Python 版本改走 `--session-api schema` 子进程检测、移除硬编码 `E:\ANACONDA` 强制依赖。
- **P0-3 供应链安全**：`local_runtime.py` 锁定 HF commit `fcf26b08e09086a101995644c6d29cfc28cf9563` 并对全部 4 个推理脚本校验 SHA-256。
- **P0-4 冻结包缺少 `sysconfig` + `setup()` 回调签名错误**：`pyinstaller_local_runtime.FALLBACK` 补齐 `sysconfig` 及 Python 3.13 stdlib 闭包；修复 `local_runtime.setup()` 中 `relay(part, _total)` 少参导致的 `TypeError`。
- **P1 缺陷修复**：
  - `session_supervisor.py`：Windows 绑定 Win32 Job Object 并在父进程退出前执行 `taskkill /T /F` 防泄漏；禁用 Windows `SO_REUSEADDR` 修复端口占用不报错；限制 `do_PUT` 仅接受 `/api/settings`；启用 Windows `audio_sources`（实测枚举 10 个进程）。
  - `live_interpreter_launcher.py`：分离 `asr_backup_label` 与规范引擎 ID `asr_backup_engine`，修复 `local-asr` 备用重置和自动热备强行重勾；为 `local-asr` 保留 `mt_combo` 与内置热词分组。
  - `session_config.py` / `live_interpreter.py` / `pipeline.py` / `stages.py` / `paraformer_mt_worker.py` / `asr_fallback.py` / `haas_local_worker.py`：修复 `--no-core-name-decision`、非 Qwen 引擎误告警、`local-asr` 默认 `%LOCALAPPDATA%` 模型路径、退出排空与尾句冲刷、断网/无翻译 `source_fallback` 浮窗显示、`compose_live_units` 传 `current_time`、`certifi` SSL 上下文、去掉 `decision_gate.remember` 重复记录、本地备用透传 `workspace_id`/`region`/`core_name_decision`。
  - `haas_local_worker.py`：`EnergyVad` 默认阈值调整为 `0.0015` 并加入自适应底噪跟踪，解决低音量 Windows WASAPI 桌面音频（实测 30ms hop RMS `0.0025–0.0075`）不出字问题。
  - `build_mac.sh` / `BackendController.swift`：保留既有钥匙串搜索列表、确认弹窗默认取消、流式半行缓冲、校验 `terminationStatus == 0`。

#### 实测结果
- **冻结版一键安装 & 校验**（`LiveInterpreterBackend.exe --prepare-local-engine` / `--verify-local-runtime`）：`rc=0`，`{"installed": true, "errors": {}}`，`--session-api schema` 返回 `local_engine: true`；`local-runtime` 占用 **758.4 MB**（无重复 `.wheels`），模型 `176.2 MB`。
- **冻结版 Haas-ja v1.5 离线推理（无 `--model`、无尾静音）**：`rc=0`，18.96s 日语音频冷启动 7.73s、解码总计 2.75s（**RTF 0.145**），峰值 WorkingSet **2853.2 MB**，尾句冲刷成功产出 4 句。
- **Supervisor API & 端口冲突**：`/api/health` 200、`/api/schema` 200（`local_engine: true`）、`/api/audio-sources` 200（10 apps）、占用端口返回 `rc=1` 与 JSON `port_in_use`。
- **真实 Edge YouTube 仲町あられ 杂谈视频（`V8gdJQFyjMs`）WASAPI Loopback 实测**：
  - `qwen3.1-audio + qwen3.8-max + Paraformer 热备`：0 告警 0 错误，67 ASR 词 / 87 MT 词，实时输出准确中文字幕（如「唱歌直播用的前置放大器和麦克风正在使用。」）。
  - `paraformer-mt + qwen3.8-max`：0 告警 0 错误，67 ASR 词 / 87 MT 词，实时输出准确中文字幕（如「那边不用，只用前置放大器和麦克风。」）。
  - `local-asr (Haas-ja v1.5) + qwen3.8-max`：0 告警 0 错误，0 ASR 词 / 87 MT 词，实时输出中文译文（如「怎么样？啊，弄好了，弄好了。」、「好像有个黑乎乎的东西，那是什么？」）。
  - `local-asr` 无翻译离线模式：0 告警 0 错误，产出 `final=True, source_fallback=True`，`compose_live_units(allow_source=False)` 正常显示原文不空屏。
- **未覆盖 / 后续关注**：
  - 实时桌面截图时透明浮窗位于其他窗口下方未能做像素级肉眼核对（已通过 Win32 单测及 `/events` + 真实译文核验）；建议人工启动测试包在 OBS 中确认透明源抓取。
  - 冻结版强杀父进程测试中观察到后台守护线程退出时偶发 stdout `BufferedWriter` 锁提示，后续可优化 `runtime_safety.py` 的退出冲洗顺序。
  - macOS Swift 改动的真机编译与 Edge 扩展端到端联调未在 Windows 执行。
