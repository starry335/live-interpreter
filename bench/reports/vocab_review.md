# 默认词表 review（precision-first）

- 默认文件：`D:\livetran\live-interpreter\hotwords\yumemita_bangdream_strict.txt`
- 条目：309（hotwords 102 / aliases 58 / forbidden 36）
- gold 证据：v0.3 全量 32 条人工 SRT 中规范名出现次数（只作参考，不是删除规则）

## 需要重点看的项

| tier | source | target | gold 提及 | 决定 | 理由 |
|---|---|---|---:|---|---|
| conditional | ビオラ | 薇欧拉 | 0 | keep with honorific gate | short non-core name; only injected with an honorific |
| core-conditional | ゆの | 由乃 | 52 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | ゆのち | 由乃亲 | 52 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | ユノ | 由乃 | 52 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | ユノち | 由乃亲 | 52 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | りつ | 律 | 27 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | みやこ | 都子 | 19 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | あられ | 阿拉蕾 | 16 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | アラレ | 阿拉蕾 | 16 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| core-conditional | ののか | 野乃花 | 10 | keep with evidence gate | core cast bare name; eligible, but skipped inside protected compounds |
| optional | みゃこ | 都子 | 19 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | みゃー | 都子 | 19 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ミャコ | 都子 | 19 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ミヤコ | 都子 | 19 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ノノカ | 野乃花 | 10 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | さきこ | 祥子 | 7 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | サキコ | 祥子 | 7 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | うみり | 海铃 | 4 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ウミリ | 海铃 | 4 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ういか | 初华 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | そよ | 素世 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | たき | 立希 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ともり | 灯 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | にゃむ | 喵梦 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | むつみ | 睦 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ウイカ | 初华 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ソヨ | 素世 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | タキ | 立希 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | トモリ | 灯 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ニャム | 喵梦 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ポピパ | Popipa | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | マイゴ | MyGO | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ムジカ | Mujica | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | ムツミ | 睦 | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| optional | レイズ | RAISE A SUILEN | 0 | opt-in only | short/ambiguous name from the expanded branch list |
| remove | ゆめみた | 梦限大 | 6 | remove from default | common ordinary word |
| remove | 国王 | 国王 | 0 | remove from default | common ordinary word |

## 说明

- `strong`：全名/汉字/长假名/乐队名，直接保留。
- `core-conditional`：核心 5 人裸名，只有后面跟助词或敬称才注入；逗号/句末不算。
- `conditional`：非核心短名/同音词，只有敬称或全名才注入。
- `optional`：裸 そよ/たき 等，只在扩展词包；默认表不加载。
- `remove`：ゆめみた/国王/ヴィオラ 等日常词，默认表移除。
- 完整表见 `vocab_review.csv`；默认表改动前会先给你看这份。
