# 本地修正（相对上游 bangdream-hotword-bench）

本目录数据来自 `HudsonHuang/bangdream-hotword-bench`（见 `UPSTREAM.md`）。
下面这些修正**只在本仓库生效**，是为了让「指标测的是真问题」而不是测上游的标注噪声。
每条都附了理由，评测报告（`bench/reports/text_accuracy_*.json`）也按修正后的标注计算。

## 1. `data/name_lexicon.json` · 爱音 的日文写法

```diff
- "ja": ["爱音", "あのん", "アノン"]
+ "ja": ["爱音", "爱音酱", "千早愛音", "あのんちゃん", "アノンちゃん", "あのんさん", "アノンさん"]
```

理由：`あのん` 在日语口语里首先是「あの」+「ん」的连读（`あの、んですか`／`あの、ちゃんと`），
是最高频的口水词之一。把它当成千早愛音的裸写法，会让自动标注把大量口水词标成 anon，
再把「误译成爱音」算成正确的召回。规范写法保留 `あのんちゃん`／`あのんさん`（带敬称）
和汉字全名 `千早愛音`；裸 `あのん` 不再作为别名，也不再参与 `find_mentions`。

## 2. `data/v04/units.jsonl` · unit 377 的 mention

```diff
- "mentions": [{"group": "anon", "source": "あのん", "target": "爱音"}]
+ "mentions": []
+ "note": "local correction: あのん here is the filler 「あの、んですか」, not 千早愛音"
```

原文：`…獲得すればしっかりね、あのんですか、スコアも伸びる感じになってるので…`
这句话在聊抽卡/分数，`あのん` 是 `あの` + `んですか` 的口语连读，不是在叫 MyGO 的爱音。
v0.4 的 mention 是自动标注（README 已注明「不是人工金标」），这条属于标注噪声。

---

这些修正不改变上游数据格式，`eval_v04.py` / `name_score.py` 照常工作；
`test_hotword_bench_labels.py` 会断言上述两条修正不会被回退。