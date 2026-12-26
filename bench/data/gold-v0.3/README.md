# 梦限大高光 · 黄金测试音频集

- 生成时间：2026-11-21T14:11:15+08:00
- 条目：32 条高光（均已发布导出，且都做过人工说话人/译文修正）
- 音频总时长：92.4 分钟

## 收录规则

1. 该高光在 `outputs/simple_vtuber/<video_id>/active_release.json` 的已发布 release 里有成品 clip；
2. `data/simple/tasks/<video_id>/manual_annotation/<hl>/speaker_annotations.json` 里至少有一条 cue
   被人工改过（说话人翻转 / 细分成段 / 译文修正）。

只收录标准 `hl01`–`hl10` 高光；`#全片`、特别篇（`special_*`）、歌会切片（`song_*`）属于其它成品组，未收录。

## 目录结构

```
README.md          本说明
manifest.json      机器可读清单（元数据 + sha256 + 修正统计）
checksums.sha256   sha256sum -c 可直接校验
audio/             <video_id>_<hlXX>_<标题>.wav   16 kHz 单声道 PCM
srt/               <video_id>_<hlXX>_<标题>.srt   人工修正后的最终字幕（带说话人标签）
```

## 音频

- 格式：WAV / PCM 16-bit / 16 kHz / 单声道（与本项目 ASR2、MOSS、声纹链路一致）。
- 来源：各高光已发布的成品 clip 的音轨（不重新剪切，天然与 SRT 时间轴对齐）。
- 每条 SRT 的 cue 时间都是相对该条音频 0 秒开始。

## 字幕 / 说话人标签

- 编码 UTF-8，SRT；每条 cue 正文第一行形如 `[speaker=arl]……`。
- 文本 = 人工修正后的最终译文；说话人 = 人工修正后的最终归属。
- 同一条 cue 里两人交替说话时已按人工细分成多条 cue。

### 角色码

| 角色码 | 成员 |
|---|---|
| `arl` | 仲町あられ |
| `myk` | 藤都子 |
| `nnk` | 宮永ののか |
| `ritsu` | 峰月律 |
| `yuno` | 千石由乃 |

## 校验

```bash
sha256sum -c checksums.sha256        # Linux
shasum -a 256 -c checksums.sha256   # macOS
```

`manifest.json` 里每条还记录了修正 cue 数（`manual_corrected_cues`）、
细分 cue 数（`fine_split_cues`）、译文修改 cue 数（`text_edited_cues`），
以及成品 clip 的 `clip_media_start/end`，便于回溯原片位置。

## 明细

| # | video_id | hl | 标题 | 时长(s) | cue | 修正 cue | 细分 | 译文改 | 说话人 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `2VKq21Xg-28` | hl03 | 失眠后哭着吃意面 | 113.2 | 32 | 13 | 3 | 0 | arl/yuno |
| 2 | `2VKq21Xg-28` | hl05 | 被断头蜻蜓击沉的由乃 | 200.2 | 58 | 26 | 1 | 0 | arl/yuno |
| 3 | `7hDnyRaVfSU` | hl05 | 双马尾定义危机 | 132.1 | 22 | 2 | 0 | 0 | arl |
| 4 | `9u5-VQG61So` | hl04 | 11天热量结算：1律≈4由乃 | 991.2 | 249 | 66 | 31 | 27 | ritsu/yuno |
| 5 | `9u5-VQG61So` | hl08 | 贵族与全身紧身衣 | 259.8 | 69 | 8 | 2 | 1 | ritsu/yuno |
| 6 | `A6Agw2mcEpA` | hl07 | 一千千卡蛋包饭计划 | 133.5 | 23 | 2 | 0 | 0 | arl |
| 7 | `A6Agw2mcEpA` | hl10 | 别看别人 | 81.2 | 11 | 1 | 0 | 0 | arl |
| 8 | `C5C_RwOhfC8` | hl01 | 都子绘画课开局 | 125.8 | 36 | 10 | 0 | 0 | myk/yuno |
| 9 | `C5C_RwOhfC8` | hl02 | 可怜咲子误会 | 112.1 | 27 | 2 | 0 | 0 | myk/yuno |
| 10 | `C5C_RwOhfC8` | hl03 | 躲避球贵族由乃 | 211.8 | 64 | 13 | 1 | 0 | myk/yuno |
| 11 | `C5C_RwOhfC8` | hl04 | 颜色感知不说谎 | 158.9 | 42 | 14 | 0 | 0 | myk/yuno |
| 12 | `C5C_RwOhfC8` | hl05 | 画里最重要的是爱 | 211.7 | 56 | 21 | 7 | 0 | myk/yuno |
| 13 | `Fd47-ZE1GVs` | hl05 | 圣诞就在雏见泽过 | 293.6 | 108 | 43 | 5 | 0 | ritsu/yuno |
| 14 | `Fd47-ZE1GVs` | hl06 | 由乃记得的守护承诺 | 299.5 | 80 | 44 | 6 | 0 | ritsu/yuno |
| 15 | `Fd47-ZE1GVs` | hl09 | 不喜欢就不会碰你 | 144.8 | 53 | 27 | 3 | 0 | ritsu/yuno |
| 16 | `HSf4Sg78yMM` | hl01 | 莽劲通关法 | 48.4 | 16 | 1 | 1 | 0 | ritsu/yuno |
| 17 | `HSf4Sg78yMM` | hl02 | 独轮车失控现场 | 83.2 | 32 | 11 | 8 | 0 | ritsu/yuno |
| 18 | `NRywom_W8sE` | hl01 | 互换身份互相拆台 | 50.9 | 17 | 6 | 1 | 0 | myk/nnk |
| 19 | `NRywom_W8sE` | hl03 | Milmil睡衣派对与捕食现场 | 92.2 | 30 | 3 | 1 | 0 | myk/nnk |
| 20 | `NRywom_W8sE` | hl05 | 橡果吉祥物与商标回避 | 197.8 | 66 | 9 | 0 | 0 | myk/nnk |
| 21 | `T21-iC2OUlg` | hl01 | BPM195先吓坏教练 | 149.2 | 45 | 11 | 2 | 0 | arl/myk |
| 22 | `T21-iC2OUlg` | hl03 | 都教练的迪士尼特训 | 211.6 | 74 | 25 | 4 | 0 | arl/myk |
| 23 | `ebBet1ULGoc` | hl01 | 一小时睡眠照样开播 | 86.0 | 20 | 1 | 0 | 0 | arl |
| 24 | `ebBet1ULGoc` | hl06 | 大嗓门原来是生存技能 | 267.4 | 38 | 7 | 0 | 0 | arl |
| 25 | `ebBet1ULGoc` | hl10 | 萝莉声线越练越失控 | 134.9 | 18 | 9 | 0 | 0 | arl |
| 26 | `hSsz_-vJ7zs` | hl01 | 卡机换站立立牌 | 82.4 | 16 | 1 | 1 | 0 | nnk/ritsu |
| 27 | `hSsz_-vJ7zs` | hl02 | 等级一百四十五 | 94.2 | 38 | 20 | 7 | 0 | nnk/ritsu |
| 28 | `hSsz_-vJ7zs` | hl04 | 生肉也敢吃 | 59.6 | 16 | 1 | 0 | 0 | nnk/ritsu |
| 29 | `hSsz_-vJ7zs` | hl05 | 鲨鱼礼物翻车 | 46.1 | 11 | 1 | 0 | 0 | nnk/ritsu |
| 30 | `wpbPnxo4a2o` | hl03 | 吸血前摸鱼被前辈抓 | 133.9 | 52 | 21 | 6 | 0 | myk/yuno |
| 31 | `wpbPnxo4a2o` | hl07 | 都子的危险血源排名 | 72.1 | 23 | 4 | 2 | 0 | myk/yuno |
| 32 | `wpbPnxo4a2o` | hl10 | 喝上头的前辈差点出事 | 265.3 | 83 | 39 | 12 | 0 | myk/yuno |
