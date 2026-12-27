---
name: hotword-onboarding
description: >-
  Standard workflow for researching, classifying, routing, and registering new hotwords
  into Live Interpreter's glossary and Decision layer (hotword_taxonomy, core_name_decision,
  and glossary files). Use whenever adding new streamer names, nicknames, bands, games,
  songs, works, mascots, companies, or gags so the Decision layer asks accurate kind-specific
  questions and avoids ASR false alarms.
---

# Standard Hotword Onboarding (`hotword-onboarding`)

Live Interpreter does **not** treat hotwords as a blind string-replacement list. Every hotword passes through a **Decision layer** (`core_name_decision.py` / `decision_gate.py`) that asks typed questions tailored to the term's **entity kind** (`kind`), **relationship tier** (`tier`), and **homophone / filler risk**.

Whenever you add one or more hotwords to this repository (or a user's custom glossary), follow all 5 steps below instead of appending raw `source => target` lines.

---

## Step 1 — Web Research & Disambiguation (Mandatory)

For every requested term, search the web (official profiles, wiki, fandom pages, YouTube/Bilibili context) to verify:

1. **Identity & Background**: What exactly does the term refer to? (person/character/VTuber, nickname vs full name, band/group, anime/franchise work, video game, song title, mascot/pet, company/brand, or running gag/meme).
2. **Official Spellings & Readings**:
   - Canonical Chinese target (`target`), e.g. `阿拉蕾`, `少女乐团派对`, `Our Notes`, `艾尔登法环`.
   - Authentic Japanese/English/kana spoken surfaces (`source`), including katakana/hiragana/ASCII variants likely emitted by Japanese ASR.
3. **Homophone & Filler Collision Check**:
   - Could the spoken reading collide with an ordinary Japanese word, verb stem, or filler? (e.g. `夢見た` = "dreamed", `湯の` = "hot water", `あのん` = filler `あの` + `ん`, bare 2-mora hiragana like `ゆの` / `りつ` / `そよ`).
   - Record this risk explicitly so Step 3 routes the surface safely.

---

## Step 2 — Classify Taxonomy (`kind`, `tier`, `group`, `entity`, `note`)

Every target **must** be classified using the exact taxonomy in `hotword_taxonomy.py`:

### Allowed `kind` Values (drives Decision questions)

| `kind` | Chinese Label | How the Decision Layer Questions It |
| :--- | :--- | :--- |
| `person` | 人物（成员/角色/人名昵称） | Core 5 members: `Q_identity` (which member / other / ordinary) + `Q_error` + `Q_role` + `Q_context` + `Q_reading`. Other people: `Q_identity` ("is this person「X」, ordinary word, or someone else?") + `Q_error`. |
| `band` | 乐队/组合 | `Q_kind` ("is this the band「X」, an ordinary word, or another band?") + `Q_role` + `Q_context`. |
| `work` | 作品/企划 | `Q_kind` ("is this the work「X」, an ordinary word, or another work?"). |
| `game` | 游戏 | `Q_kind` ("is this the game「X」, an ordinary word, or another game?"). |
| `song` | 歌曲 | `Q_kind` ("is this the song「X」, an ordinary word, or another song?"). |
| `mascot` | 吉祥物/玩偶/宠物 | `Q_kind` ("is this the mascot/pet「X」, an ordinary word, or another character?"). |
| `company` | 公司/企业 | `Q_kind` ("is this the company「X」, an ordinary noun, or another company?"). |
| `gag` | 梗/固定玩笑称呼 | `Q_kind` ("is this the gag/nickname「X」, or an ordinary word?"). |

### Allowed `tier` & `group` Values

| `tier` | `group` | Meaning |
| :--- | :--- | :--- |
| `1` | `mewtype` | Core stream owner /本团 (the 5 Yumemita members + MewType). |
| `2` | `bangdream` | First-degree relations (same franchise bands/cast/games/company). |
| `3` | `family` | Distant / collab / third-party games, songs, external VTubers, family, gags. |

Also assign:
- `entity`: stable lowercase slug uniting all spellings/nicknames of the same entity (e.g. `arare` for `阿拉蕾` / `仲町阿拉蕾` / `あめち`; `elden_ring` for `艾尔登法环`).
- `note`: concise 1-line Chinese explanation injected into Decision's state context (e.g. `"仲町あられ的爱称，源自「感謝感激あめあられ！」"`).

---

## Step 3 — Route Each Surface to the Right Section (Preventing ASR Bias)

Place each surface into the proper glossary section based on length, script, and collision risk:

1. **`[hotwords]` (`source => target`) — ASR biasing + MT + Decision**:
   - Safe for kanji, ASCII/English, mixed script, katakana/hiragana ≥ 3 mora that are distinctive proper nouns or confirmed nicknames (e.g. `あめち => 阿拉蕾`, `アメチ => 阿拉蕾`, `アワーノーツ => Our Notes`, `エルデンリング => 艾尔登法环`).
   - **Never** put bare ≤ 2-mora pure kana or filler homophones directly into `[hotwords]` unless explicitly justified; short kana severely pollutes ASR biasing.
2. **`[candidates]` (`source => target`) — Recall-only + Decision `Q_ordinary` (NO ASR biasing)**:
   - Mandatory for surfaces that collide with ordinary words, short ≤ 2-mora kana nicknames, or filler look-alikes (`あのん`, `夢見た`, `湯の`, `一家団欒`).
3. **`[aliases]` (`source => target`) — Translation-only (NO ASR biasing)**:
   - Known ASR mishearings / phonetic typos that should never be encouraged in ASR output (e.g. `戦国ユノ => 千石由乃`).
4. **`[asr]` / `[asr-warm]` (`source`)**:
   - ASR-only biasing hints (always classify in `SOURCE_OVERRIDES` or custom `sources`).
5. **`[forbidden]` (`wrong_cn => right_cn`)**:
   - Post-MT output guard for persistent mistranslations.
6. **Honorific Rule**:
   - Do **not** enumerate every `さん` / `ちゃん` combination by hand. `hotwords.py` automatically expands `person` targets with `さん → 桑` and `ちゃん → 酱`. Only add explicit lines for irregular exceptions (e.g. `さきちゃん => 小祥`).

---

## Step 4 — Update Code / Data Files Atomically

### For Built-In Repository Hotwords
1. Add the routed entries to `hotwords/yumemita_bangdream_strict.txt` (and `hotwords/yumemita_bangdream.txt` if appropriate).
2. Register every new `target` in `hotword_taxonomy.py` (`TARGETS`, `ENTITY_TARGETS`, and `SOURCE_OVERRIDES` for any `[asr]`/`[asr-warm]` source).
3. **If the term is a nickname or reading of one of the 5 core members or MewType**:
   - Add its surfaces to `CORE_ENTITIES[<canonical>]["surfaces"]` (and update `"label"` if helpful) in `core_name_decision.py` so `pronunciation_evidence.build_reading_table()` indexes it at edit distance 0.
   - Mention the nickname in `hotwords/yumemita_background.md` so Decision's session background recognizes it.

### For User Custom Hotwords (Local Runtime)
1. Write entries to `<app_data_dir>/hotwords_custom.txt`.
2. Write taxonomy metadata (`tier`, `kind`, `group`, `entity`, `note`) to `<app_data_dir>/hotword_taxonomy_custom.json` (`schema: "hotword-taxonomy/v1"`).
3. `decision_gate.select_candidates()` automatically admits custom taxonomy targets regardless of `tier`, and `CoreNameDecider` uses their `kind` and `note` to construct the exact Decision questions.

---

## Step 5 — Verify Decision Coverage & Tests

Run the regression suite to verify 100% taxonomy coverage and Decision question routing:

```bash
python -m unittest test_hotword_taxonomy.py test_core_name_decision.py test_decision_gate.py test_p0_pipeline_regressions.py
```

Confirm:
- Zero unclassified targets in `test_hotword_taxonomy.py`.
- For every added surface, `hotword_candidates.build_index(config).find(sample_sentence)` recalls the span and `CoreNameDecider.build_questions([span])` emits the expected `Q_identity` / `Q_kind` / `Q_ordinary` question.

---

## Shared Structured Schema (Used by In-App `hotword_tagger.py`)

When outputting structured onboarding proposals programmatically (e.g., via `qwen3.8-max` + web search):

```json
{
  "items": [
    {
      "input": "あめち",
      "source": "あめち",
      "target": "阿拉蕾",
      "extra_surfaces": ["アメチ"],
      "kind": "person",
      "tier": 1,
      "group": "mewtype",
      "entity": "arare",
      "section": "hotwords",
      "is_nickname": true,
      "homophone_risk": "low",
      "note": "仲町あられ的爱称，源自口头禅「感謝感激あめあられ！」"
    }
  ]
}
```
