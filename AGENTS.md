# Agent 协作与仓库规范

本仓库是 **梦限大 / BanG Dream! 直播同传项目**。

> 代码与测试是行为的最终来源；修改行为时同步补充或更新对应测试。

## 协作约束

- 需要了解具体实现时，直接阅读代码与测试，不要凭猜测修改行为。
- 涉及词表或专名变体改动时，仅添加有真实日志、回放或用户明确确认的条目，不凭空臆造。
- 涉及行为变更前先跑对应单元测试与回归校验；只改文档时检查链接与格式。
- 不要提交 API Key、Token、`.env`、音频文件（`.wav`/`.m4a`/`.pcm`）、回放 `events.jsonl` 或大体积评测产物。
- 合并与发布是独立动作：未经用户明确指令，不要创建 Git Tag 或 GitHub Release，也不要改写已发布的 Tag。

## 相关入口

- 使用与构建指南：[`docs/GUIDE.md`](docs/GUIDE.md)
- 稳定性与诊断：[`docs/STABILITY.md`](docs/STABILITY.md)
- Benchmark 评测入口：[`docs/BENCHMARK_V03.md`](docs/BENCHMARK_V03.md)、[`bench/README.md`](bench/README.md)
