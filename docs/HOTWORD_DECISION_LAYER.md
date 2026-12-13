# 热词层与 Decision 判定层重构

> 历史设计记录。当前维护规则、词表决策和例外以
> [`docs/HOTWORD_RULES.md`](HOTWORD_RULES.md) 为准；代码和测试是行为的最终来源。

## 这个 MR 解决什么

热词层（ASR 与翻译之间的专名表）原来是一张平铺的 `日文 => 中文` 表加几行手写特判，
判断逻辑只区分「是不是人名」。实际直播里出问题的地方有三类：

1. 口水词被当成名字：`あのん` 其实是 `あの` + `ん`，被译成「爱音」；
2. 同一实体多个写法各算各的：`由乃 / 由乃酱 / 由乃亲`、`Mujica / Ave Mujica`；
3. 「长得像名字但可能是普通词」的写法没有安放位置——硬加进表涨虚警，不加就漏检。

## 改了什么

### 1. 词表有了结构（`hotword_taxonomy.py`）

每个词条声明三件事：

| 字段 | 取值 | 用途 |
|---|---|---|
| `tier` | 1 本团 / 2 邦多利一度 / 3 更远 | 启动器分组从 tier 派生，判定层据此收紧或放宽 |
| `kind` | 人物 / 乐队 / 作品 / 游戏 / 歌曲 / 吉祥物 / 公司 / 梗 | Decision 按词性提问 |
| `entity` | 把同一实体的多种写法归并 | 召回、判定、计分三处口径统一 |

测试断言两份词表里**每个 target 都有分类**，新加词漏登记会直接失败。

### 2. 三档置信

| 档 | 行为 | 例子 |
|---|---|---|
| `[hotwords]` | 规则层直接注入（precision-first 守卫） | `アフターグロー`、`ガルパ` |
| `[candidates]` | **只召回、不注入**，由判定层决定 | `ハローワールド`、`みや子`、`ノンちゃん` |
| 不收录 | 明确拒绝，理由写进注释 | `メタモルフォーゼ`（「变身」的普通词） |

候选档需要「已被确立的实体」（本场此前确认过，或同句判定确认）才注入——
放开成「同句 keep 就发」时，test-base 上出现 9 次虚警。

### 3. Decision 判定层按词性提问

- 人名词问「是不是这五位成员之一」；游戏/乐队名改问「这句是在说这款游戏/这支乐队，
  还是普通词」；判定 state 里写明「（游戏；邦多利一度关系）」。
- 新增判别问题：口水词整句（`Q_discourse`）、念标题/公告（`Q_meta`）、
  `あの`+`ん` 连读（`Q_filler`）、按词性的实体类问题（`Q_kind`）。
- 把「是否**可能**只是普通词」改成陈述式——旧措辞在真名字上也能打到 0.7–0.84，
  等于把所有候选判成 ASR 错误；专名干脆不问这题。
- 判定的 drop 分三层否决：tier1 人名词维持原语义、口水词同音一律否决、
  专名只在 `kind_conf ≥ 0.75` 判成 ordinary 时才否决。

### 4. 两个成本杠杆

- **跨句实体记忆**（`--term-memory`，默认开）：本场确认过的实体直接放行，不再调用判定。
  实测质量不变，调用量降 24–60%。
- **翻译 prompt 瘦身**：原先自动加载的直播背景（1600 字符）被拼进每一次翻译请求，
  实测每请求多 645 token。现在它只喂判定层，翻译 prompt 回到 baseline 大小
  （387 token/请求）。

## 指标

同一批素材、同一模型（`qwen-audio-3.1-asr-flash-streaming` + `qwen3.8-max`）：

| 指标 | origin/main | 本 MR |
|---|---:|---:|
| test-base 召回（规则层） | 0.305 | **0.871** |
| test-base 召回（+判定层） | – | **0.924** |
| test-base 精度 | 1.000 | 1.000 |
| 人审 dense-20 召回 / 精度 | – | **0.965 / 1.000** |
| 流级（2073 句 / 1.53 h）：有注入的句子 | 4.39% | 5.16% |
| 流级：金标支持率 | 90.7% | **91.2%** |
| 端到端名字召回（8 片段） | 0.417 | **0.583** |
| 端到端未支撑虚警 | 0 | 0 |

花费：全量 92 分钟音频跑一次 ASR ≈ ¥0.09，判定层一次全量 ≈ ¥0.03。

## 怎么复现

```bash
# 文本级：召回 / 逐词 / 虚警（不需要音频，判定层走百炼）
.venv/bin/python bench/analysis/text_name_accuracy.py --data test-base --mode decision --memory on

# 流级：分母是整条直播的每一句终句
.venv/bin/python bench/analysis/stream_false_alarm.py --runs <replay 输出目录>

# 端到端对照（需要音频 + ASR/MT 凭证）
.venv/bin/python tools/replay_stream.py --wav <clip>.wav --out <dir> -- \
  --model qwen-audio-3.1-asr-flash-streaming --mt-model qwen3.8-max --mt-mode reference \
  --hotwords hotwords/yumemita_bangdream_strict.txt
.venv/bin/python bench/analysis/compare_runs.py --baseline <dirA> --final <dirB>
```

凭证从 `--api-key` / `DASHSCOPE_API_KEY` / `~/.bailian/config.json` 依次解析，不落库。

## 已知限制

- `レイズ` 在游戏联动直播里可能指角色「露易丝」，已降为候选档：宁可漏召回，
  也不在真实流里制造虚警（实测 92 分钟里 3 次）。
- v0.3 金标只有中文，判定层的权威验收需要对音频重跑 ASR（本文指标已按此跑过）。
- 人工标注里有 27% 的 mention 日文只是代词/语义指代（中文金标补了主语），
  这部分按口径不计入召回。
