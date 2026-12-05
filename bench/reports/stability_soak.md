# 稳定性验证（2026-11-24）

## Paraformer + qwen3.8-flash，40:56 连续音频

- 音频：`bench/v04_xXASBwSHwZE/audio16k.wav`（只做稳定性，不参与质量指标）
- 命令：strict 词表、`--mt-mode reference`、`--max-end-silence 500`、`--reconnect 3`
- 结果：`source_finals 659 / translation_finals 659 / missing 0 / fallback 18 /
  warnings 0 / errors 0 / worker returncode 0 / reconnects 0`
- 心跳 490 次（约每 5 秒）；没有出现 `4294967295`。

## 3.1 + qwen3.8-max，全量 32 条

- 400ms 档：`source_finals 1698 / translation_finals 1698 / missing 0 /
  fallback 3 / errors 0 / worker_bad_exits 0 / reconnects 0`
- 9u5 16.5 分钟 clip 完整跑完（`returncode 0`，0 drop）；300ms 档同一 clip 曾在
  955 秒掉线，回放 supervisor 现在会从当前采样点重启并继续。
- 最后三句漏翻的问题：worker close 时 MT 队列只等 3 秒，已改为 10 秒；单 clip
  复测 `missing 0`。

## 进程级

- 冻结 backend 10 秒真实音频 smoke：exit 0，89 ASR terms / 144 MT terms，
  `usage_summary` 正常。
- `--paraformer-mt-worker --help` / `--qwen-asr-worker --help` 均 exit 0；
  缺 API Key 时输出 `fatal_error` 并 exit 2（不是 -1）。
- `runtime/crash.log` 已接 `faulthandler` + 线程 excepthook；stdout 管道断开
  由 `SafeStream` 吞掉。
