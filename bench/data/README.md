# bench/data

本目录只提交小体积 manifest 和 schema；音频不提交。

```text
data/
├── test_base.jsonl          # v0.1 283 条句级样本（audio 字段相对数据集根）
├── test_base_60.jsonl       # v0.1 60 条代表性子集（30 pos / 30 neg）
├── sources_videos.jsonl     # 源视频信息
├── stream_timeline.json     # 37.3 分钟拼接流时间轴
├── gold_v03.jsonl           # 32 条 gold-v0.3 manifest（skill/data 内也有）
├── hotwords_lists/          # 历史热词实验导出
├── hotwords_ref/            # 历史 ICL/cards/vocabulary 导出
├── gt/                      # 小型 ground-truth 文件
├── gold-v0.3/               # 下载后出现：audio / srt / manifest
├── audio/                   # 下载后出现：v0.1 句级音频
└── audio_1h/                # 下载后出现：拼接流音频
```

下载：

```powershell
python bench/download_data.py            # manifest / SRT / 热词
python bench/download_data.py --with-audio
```

字段和评测口径见 `bench/dataset/skill/docs/GOLD03.md` 与 Hugging Face 数据集卡。
