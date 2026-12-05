# 统一口径（关闭上下文）下的三方案指标

- 日期：2026-11-21
- 模型：qwen3.8-max（翻译）；qwen-audio-3.1-asr-flash-streaming / Paraformer-Realtime-V2（识别）
- 口径：`--context-turns 0`（不发送 `previous_subtitles`）
- 数据：v0.1 切片 283 条（141 pos / 142 neg）+ v0.2 dense-20（20 分钟连续流，181 句，85 处专名提及）
- 合并方式：
  - v0.1 贡献 TP/FP/FN/TN（每条一个判定）；
  - dense-20 贡献 TP/FN（每处提及一个判定）+ FP/TN（每个无专名句一个判定，出现任何组名算一次虚警）；
  - 两部分计数直接相加后统一算 R/P/FAR/F1。

## 同传（音频 → 中文）

| 方案 | v0.1 TP/FP/FN | dense-20 TP/FP/FN | 合并召回 | 合并精确率 | 合并虚警 | 合并 F1 |
|---|---|---|---|---|---|---|
| 基线 live 默认词表 + force | 67 / 12 / 74 | 33 / 0 / 52 | 44.2% | 89.3% | 4.5% | 59.2% |
| 新 Paraformer + v0.1 + ICL + 纠正 | 106 / 11 / 35 | 58 / 0 / 27 | 72.6% | 93.7% | 4.1% | 81.8% |
| qwen-audio 3.1 + 热词 + ICL | 114 / 16 / 27 | 79 / 0 / 6 | **85.4%** | 92.3% | 6.0% | **88.7%** |

## ASR（音频 → 日文转写）

| 方案 | v0.1 TP/FP/FN | dense-20 TP/FP/FN | 合并召回 | 合并精确率 | 合并虚警 | 合并 F1 |
|---|---|---|---|---|---|---|
| 基线 live 默认词表 | 83 / 1 / 58 | 29 / 0 / 56 | 49.6% | 99.1% | 0.4% | 66.1% |
| 新 Paraformer + v0.1 词表 | 109 / 0 / 32 | 49 / 0 / 36 | 69.9% | 100.0% | 0.0% | 82.3% |
| qwen-audio 3.1 + 词表 | 108 / 3 / 33 | 58 / 0 / 27 | **73.5%** | 98.2% | 1.1% | **84.1%** |

## 上下文开关的影响（v0.1 同传）

| 方案 | 上下文 2 句 | 上下文 0 句 |
|---|---|---|
| 基线 | 48.2 / 85.0 / 8.5 | 47.5 / 84.8 / 8.5 |
| 新 Para + ICL | 75.2 / 91.4 / 7.0 | 75.2 / 90.6 / 7.7 |
| 3.1 + ICL | 81.6 / 87.8 / 11.3 | 80.9 / 87.7 / 11.3 |

（格式：召回 / 精确率 / 虚警）

## 复现

```bash
# v0.1（ctx 关）
python tools/replay_mt.py --model qwen3.8-max --mode icl --context 0 \
  --hotwords hotwords_lists/ymmt_v01_noalias.txt \
  --logs runs/clips_fix/para_fix/logs --out runs/replay/ctx0_para_icl

python ../../bangdream-hotword-bench/skill/scripts/eval.py --task zh \
  --submission runs/replay/ctx0_para_icl/submission_zh.jsonl \
  --samples data/test_base.jsonl \
  --hotwords hotwords_ref/ymmt_hotwords_v0.1.json \
  --out runs/replay/ctx0_para_icl/rep

# dense-20（ctx 关）
python tools/replay_stream.py --source runs/dense20/para_icl_fix/merged.jsonl \
  --out runs/dense20/ctx0_para --mode icl --correct-names \
  --hotwords hotwords_lists/ymmt_v01_noalias.txt
python tools/score_mentions.py --merged runs/dense20/ctx0_para/merged.jsonl \
  --task zh --neg-mode unit --out runs/dense20/ctx0_para/score_unit_zh.json
```
