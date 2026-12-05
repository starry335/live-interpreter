# 评测接口与复现

完整说明见 [`bench/README.md`](../../bench/README.md)。  
数据与热词来自 [`bangdream-hotword-bench`](https://github.com/HudsonHuang/bangdream-hotword-bench)，数据许可 CC BY-NC 4.0，仅限非商业研究与评测。

## 入口

| 入口 | 用途 |
|---|---|
| `bench/download_data.py` | 从 Hugging Face 下载 manifest / SRT / 音频 |
| `tools/replay_stream.py` | 把 16 kHz WAV 实时喂给 worker，产出带 `_recv_mono` 的 `events.jsonl` |
| `bench/eval/run_profile.py` | 跑完 32 条 gold-v0.3 并聚合 |
| `bench/dataset/skill/scripts/eval_stream.py` | 计算 coverage / charF1 / 首字延迟 / 热词 FA |
| `bench/live/run_headless.py` | 无头长音频流式驱动 |
| `bench/live/run_clips.py` | 句级切片并发评测 |
| `bench/eval/llm_judge.py` | 盲测 judge |

## 最小复现

```powershell
python -m pip install -r bench/requirements.txt -r requirements-cloud.txt
python bench/download_data.py --with-audio
$env:DASHSCOPE_API_KEY = "sk-..."
$env:DASHSCOPE_WORKSPACE_ID = "ws-..."
python bench/eval/run_profile.py --profile bench/profiles/profile_fullB6.json `
  --out bench/runs/gold03_fullB6 --workers 4 --workspace-id $env:DASHSCOPE_WORKSPACE_ID
```

## 评分口径

- `first_zh`：第一次出现中文的时间相对人工 cue 的结束时间；
- `final_zh`：最终译文时间相对 cue 的结束时间；
- `charF1`：最终中文与人工 SRT 的字符级 F1；
- `recall` / `precision` / `FA/h`：16 个规范名在译文中的命中、误报与每小时误报；
- `coverage`：被字幕覆盖的人工 cue 比例。

详细说明见：

- `bench/dataset/skill/docs/GOLD03.md`
- `bench/dataset/skill/docs/SCORING.md`
- `bench/dataset/skill/docs/LIVE_INTERP.md`
