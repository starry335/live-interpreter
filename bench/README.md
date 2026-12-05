# Benchmark / 评测复现

这个目录把 **bangdream-hotword-bench** 的评测代码、热词/词表、评测口径和 live-interpreter 的流式回放 harness 放在一起，方便后续直接复现、对比和继续开发。

> 数据本身仍然在 Hugging Face：`zhongyihuang/bangdream-hotword-bench`。  
> 音频、32 条完整高光、v0.4 完整视频等大文件不放进 git；用本目录的下载脚本获取。

## 目录

```text
bench/
├── README.md                 # 本文件
├── requirements.txt
├── download_data.py          # 下载 Hugging Face 数据集
├── dataset/                  # bangdream-hotword-bench 的代码/文档/热词/结果
│   └── skill/                # 评测 skill：eval.py / eval_stream.py / 文档
├── data/                     # 小型 manifest 与下载目标（音频不提交）
├── eval/
│   ├── run_profile.py        # 跑完整 gold-v0.3 profile 并聚合
│   ├── llm_judge.py          # 盲测 judge
│   └── compare_profiles.py   # 多 profile 对比
├── live/
│   ├── run_headless.py       # 无头 Paraformer + MT / Qwen worker 驱动
│   ├── run_clips.py          # 句级切片并发评测
│   └── replay_mt.py          # 固定 ASR，只重放 MT
├── profiles/                 # profile_full*.json，直接可跑
├── analysis/                 # 分析/消融脚本（历史实验）
└── reports/                  # 结果报告与 ablation 摘要
```

## 1. 安装

```powershell
python -m pip install -r requirements.txt
# 运行 live worker 还需要 live-interpreter 的运行依赖
python -m pip install -r requirements-cloud.txt
```

实时评测需要从本机启动器设置里读取 `DASHSCOPE_API_KEY`（DPAPI 加密）或直接设置环境变量：

```powershell
$env:DASHSCOPE_API_KEY = "sk-..."
$env:DASHSCOPE_WORKSPACE_ID = "ws-..."   # Qwen3.1 使用业务空间域名时
```

## 2. 下载数据

只下载 manifest/SRT/热词（小，推荐先做）：

```powershell
python bench/download_data.py
```

下载 v0.1 / gold-v0.3 音频（几百 MB，按需）：

```powershell
python bench/download_data.py --with-audio
```

下载目标默认是 `bench/data/`：

```text
bench/data/
├── data/test_base.jsonl, test_base_60.jsonl, gold_v03.jsonl
├── gold-v0.3/audio/  gold-v0.3/srt/  gold-v0.3/manifest.json
├── audio/ audio_1h/
└── v0.4-full/
```

大文件已被 `.gitignore` 忽略。

## 3. 快速冒烟：单个黄金片段

```powershell
python tools/replay_stream.py `
  --wav "bench/data/gold-v0.3/audio/9u5-VQG61So_hl04_11天热量结算：1律≈4由乃.wav" `
  --start 120 --seconds 180 `
  --worker qwen_asr_stream_worker.py `
  --out bench/runs/smoke_31 `
  -- --model qwen-audio-3.1-asr-flash-streaming --max-end-silence 500 `
     --vad-model near_meeting_16k --mt-model qwen3.8-max --mt-mode reference `
     --hotwords hotwords/yumemita_bangdream_strict.txt
```

然后打分：

```powershell
python bench/dataset/skill/scripts/eval_stream.py `
  --run bench/runs/smoke_31/events.jsonl `
  --srt "bench/data/gold-v0.3/srt/9u5-VQG61So_hl04_11天热量结算：1律≈4由乃.srt" `
  --offset 120 --start 120 --end 300 `
  --label "3.1 reference" --out bench/runs/smoke_31/report
```

> 完整片段用 `--offset 0`，不要带 `--start/--end`。

## 4. 完整 32 条 gold-v0.3

profile 里默认使用 `ws-REPLACE_ME`；用 `--workspace-id` 覆盖，或者先改 profile：

```powershell
python bench/eval/run_profile.py `
  --profile bench/profiles/profile_fullB6.json `
  --out bench/runs/gold03_fullB6 `
  --workers 4 `
  --workspace-id "ws-..."
```

可选 profile：

| profile | 用途 |
|---|---|
| `profile_fullB6.json` | 当前主链路基线（无低虚警护栏） |
| `profile_full_core_decision_guard.json` | 核心名 Decision 低虚警 |
| `profile_full_short_kana.json` | 短假名 ASR 词全局删除 ablation |
| `profile_full_precision_zero.json` | 精确热词（短假名 + 去歧义别名 + 清理律） |
| `profile_full_precision50.json` | 更激进的精度/召回折中（历史实验） |

产物：

```text
bench/runs/gold03_fullB6/
├── <clip_id>/events.jsonl      # 原始流式事件（含 _recv_mono）
├── <clip_id>/report/metrics.json
├── report.md
└── summary.json                # 覆盖/charF1/首字延迟/热词 FA
```

## 5. 多 profile 对比 / judge

```powershell
python bench/eval/compare_profiles.py `
  --run baseline=bench/runs/gold03_fullB6 `
  --run precision=bench/runs/gold03_precision `
  --out bench/reports/compare.md

python bench/eval/llm_judge.py `
  --run baseline=bench/runs/gold03_fullB6 `
  --run precision=bench/runs/gold03_precision `
  --sample 80 --out bench/runs/judge/baseline_vs_precision
```

## 6. 直接跑句级 / 连续流（v0.1/v0.2）

先准备 PCM 或让 `run_clips.py` 用 ffmpeg 解码：

```powershell
$env:LIVE_INTERPRETER_BENCH_PCM = "bench/data/test-base_01_of_01.pcm"
python bench/live/run_headless.py --configs live_default --out bench/runs/headless_test_base

python bench/live/run_clips.py --configs qwen_mt_canon `
  --samples bench/data/test_base.jsonl `
  --audio bench/data/audio `
  --out bench/runs/clips_qwen --workers 6
```

`run_headless.py` 的配置路径集中在文件顶部；如果换机器，优先通过环境变量覆盖：

```text
LIVE_INTERPRETER_BACKEND    backend exe
LIVE_INTERPRETER_BENCH_PCM  long PCM
LIVE_INTERPRETER_BENCH_SAMPLES / AUDIO / LOGS / HOTWORDS / CARDS
LIVE_INTERPRETER_FFMPEG     ffmpeg
```

## 7. 数据/许可

- 数据：CC BY-NC 4.0，仅限非商业研究与评测；版权归原直播/视频权利人。
- 评测代码：MIT，见 `bench/LICENSE-CODE`。
- 数据集：https://huggingface.co/datasets/zhongyihuang/bangdream-hotword-bench
- 上游 benchmark 仓库：https://github.com/HudsonHuang/bangdream-hotword-bench
- 详细口径：`bench/dataset/skill/docs/`
- 历史报告：`bench/reports/`

## 8. 加新模型/新配置

1. 在 `bench/profiles/` 复制一个 profile，改 `name`、`worker` 和 `args`；
2. 新 worker 必须能从 stdin 读 16 kHz mono PCM，并在 stdout 输出 `{"event":"result",...}`；
3. `run_profile.py` 会自动调用 `tools/replay_stream.py` 和 `eval_stream.py`；
4. 新结论请同时记录：
   - coverage / charF1 / first_zh p50 / recall / precision / FA per hour；
   - 命令、profile、数据版本；
   - 失败样本与已知限制。

## 9. 已知限制

- 本目录只带小 manifest 和代码；音频必须从 HF 下载。
- profile 里的 workspace ID 是占位符，需要用 `--workspace-id` 或环境变量替换。
- `analysis/` 里的脚本来自历史实验，部分常量是当时的本机路径，复现前先看脚本顶部。
- `run_headless.py` 依赖本机安装的 `LiveInterpreterBackend.exe` 或 `dist/` 构建产物。
