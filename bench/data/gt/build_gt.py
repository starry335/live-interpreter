# -*- coding: utf-8 -*-
"""Build the dense-20 GT draft: per-unit ja/zh reference + name labels."""
import json
from pathlib import Path

ROOT = Path(r"D:\livetran\bench")
BENCH = json.loads((ROOT / "hotwords_ref" / "ymmt_hotwords_v0.1.json").read_text(encoding="utf-8"))
GROUPS = {g["id"]: g for g in BENCH["groups"]}
UNITS = json.loads((ROOT / "gt" / "draft_raw.json").read_text(encoding="utf-8"))

# --- ja corrections (ASR errors that matter for the reference transcript) ---
JA_FIX = {
    26: "ダブルレア、ダブルレア。",
    27: "ダブルレア。",
    28: "トリプルレアか。",
    29: "ダブルレア、トリプルレア。あ、投げてしまった、申し訳ない。はい、こんな感じで、えっと、17ボックス目。",
    34: "果たして残り3ボックスでマイゴ、ハローハッピーワールド、そして。",
    41: "戦国ユノさん二人だとちょっとバンドできないというか、だったら四枚出てほしいというか。",
    64: "アニバーサリー無限大ミュータイプ、峰月律。",
    72: ("ここでね、無限大ミュータイプメンバー、峰月律の信用を勝ち取ることに成功した戦国ユノさん。"
         "果たして無限大ミュータイプのメンバーは揃ってくれるのでしょうか？揃いはしないんですけど、"
         "あと二人しか、どう頑張っても、あと二枚しか出ないだろうから。"),
    104: "トリガーテンスアニバーサリー、ロゼリア、宇田川あこでした。宇田川あこ。",
    107: "アベムジカが揃うので、でただマイゴ、ハロハピ、アフターグロウもまだ一枚も来てないので、それのどれかでも嬉しいかも。",
    160: ("アベムジカ、オブリビオニスのクリティカルトリガーのサインも引くことができました。で、サインはね、"
          "もう一枚、あのロゼリアのりさのサインも引けました。はい、もうとんでもない引きですよ。"
          "こんなことがあっていいのか。もう比率としてはだいぶ偏ってはいて、ちょっと無限大ミュータイプも、"
          "あの、これからは峰月律さんと戦国ユノさん二人でやらせていただくことになるんですけど。"),
    161: "なんだよ、2人って。どういうこと？なんかかぶった？キャラも結構いて、リミリンが2枚とか、たいちゃんも2枚いるんですよ。でもそれ以外はかぶってはなくて、そのね、あのかぶったメンバーの中になんと戦国ユノさんもいるという。",
    180: ("えっと、アモーリスもお迎えに行きたいし、ちょっと他の夢限大メンバーも今のところ、"
          "あの戦国ユノさんと峰月律さんの二人でね、あのバンド編。"),
}

# --- zh corrections (name renderings / obvious mistranslations) ---
ZH_FIX = {
    1: "是啊，Ave Mujica那边人最齐呢。确实。",
    2: "不过感觉治疗触发器那边，也是Ave Mujica的人最齐呢。",
    10: "阿拉蕾也好厉害啊，那个喵姆亲，喵姆亲一张都没来呢。",
    33: "只差一张Ave Mujica了。",
    34: "究竟在剩下的3个箱子里，MyGO!!!!!、Hello, Happy World!，还有。",
    64: "是周年纪念的梦限大MewType，峰月律。",
    107: "Ave Mujica就能集齐了，而且MyGO!!!!!、Hello, Happy World!、Afterglow也一张都还没抽到，所以要是能出其中任何一个我可能都会开心。",
    153: "全都是Poppin'Party的各位呢。呃，这里是RAISE A SUILEN的两位和Timo先生。呃，是Pastel*Palettes、Roselia的各位吧。",
    159: "好的，就是这样，大概，那个，Hello, Happy World!啊、MyGO!!!!!啊、Afterglow的成员们，那个，结果都没有出现，诶，战国由乃出了两张。然后。",
    160: "Ave Mujica的Oblivionis的暴击触发签名卡也抽到了。然后签名卡呢，还有一张，那个Roselia的莉莎的签名也抽到了。是的，这抽卡运气真是不得了。这种事真的可以发生吗。比例上来说已经相当偏了，而且梦限大MewType今后也要由峰月律和战国由诺两个人来撑了。",
}

# --- labels: unit index -> [(group_id, variant surface)] ---
LABELS = {
    1: [("b_avemujica", "アベムジカ")],
    2: [("b_avemujica", "アベムジカ")],
    4: [("p_yuno", "ゆの")],
    7: [("p_yuno", "ゆのち"), ("b_mewtype", "夢見た")],
    9: [("p_ritsu", "リツ")],
    10: [("p_arale", "あられ")],
    17: [("b_avemujica", "アベムジカ")],
    32: [("b_avemujica", "アベムジカ")],
    33: [("b_avemujica", "アベムジカ")],
    34: [("b_mygo", "マイゴ"), ("b_harohapi", "ハローハッピーワールド")],
    35: [("b_afterglow", "アフターグロー")],
    40: [("b_mewtype", "夢見た"), ("p_yuno", "ゆのちゃん")],
    41: [("p_yuno", "ユノさん")],
    47: [("p_ritsu", "リツ")],
    51: [("p_yuno", "ゆの")],
    57: [("b_mewtype", "無限大ミュータイプ")],
    58: [("p_ritsu", "りつ")],
    59: [("p_ritsu", "りつ")],
    60: [("p_ritsu", "リツさん"), ("p_yuno", "ユノさん")],
    61: [("p_yuno", "ゆのさん")],
    64: [("b_mewtype", "無限大ミュータイプ"), ("p_ritsu", "峰月律")],
    67: [("p_ritsu", "リツさん")],
    68: [("p_ritsu", "リツさん")],
    70: [("p_yuno", "ゆのさん")],
    72: [("b_mewtype", "無限大ミュータイプ"), ("p_ritsu", "りつ"), ("p_yuno", "ユノさん")],
    82: [("p_ritsu", "律さん")],
    89: [("b_roselia", "ロゼリア")],
    90: [("p_miyako", "みやこ"), ("p_ritsu", "りつ")],
    91: [("p_ritsu", "りつさん")],
    92: [("b_roselia", "ロゼリア")],
    93: [("b_roselia", "ロゼリア"), ("p_ritsu", "リツ")],
    95: [("p_miyako", "都子さん")],
    96: [("p_ritsu", "リツさん")],
    104: [("b_roselia", "ロゼリア")],
    105: [("b_roselia", "ロゼリア")],
    106: [("b_mewtype", "無限大ミュータイプ"), ("b_roselia", "ロゼリア")],
    107: [("b_avemujica", "アベムジカ"), ("b_mygo", "マイゴ"), ("b_harohapi", "ハローハピ"),
          ("b_afterglow", "アフターグロウ")],
    109: [("p_arale", "あられ"), ("p_ritsu", "りつ")],
    110: [("b_afterglow", "アフターグロー")],
    111: [("p_nonoka", "のんちゃん")],
    116: [("b_pastel", "パステルパレット")],
    117: [("p_arale", "あられ"), ("b_pastel", "パステルパレット")],
    132: [("p_yuno", "ゆの")],
    133: [("p_ritsu", "リツ")],
    152: [("b_popipa", "ポッピンパーティー")],
    153: [("b_popipa", "ポッピンパーティー"), ("b_pastel", "パスパレ"), ("b_roselia", "ロゼリア")],
    155: [("b_pastel", "パスパレ")],
    156: [("b_avemujica", "アベムジカ"), ("b_mewtype", "夢見た")],
    157: [("b_avemujica", "アベムジカ")],
    158: [("b_roselia", "ロゼリア"), ("b_pastel", "パスパレ")],
    159: [("b_harohapi", "ハローハピ"), ("b_mygo", "マイゴ"), ("b_afterglow", "アフターグロー"),
          ("p_yuno", "ユノさん")],
    160: [("b_avemujica", "アベムジカ"), ("p_ritsu", "峰月律"), ("p_yuno", "ユノさん"),
          ("b_roselia", "ロゼリア"), ("b_mewtype", "ミュータイプ")],
    161: [("p_yuno", "ゆのさん")],
    162: [("b_popipa", "ポッピンパーティー")],
    169: [("p_yuno", "ゆのさん")],
    179: [("p_yuno", "ゆのさん")],
    180: [("p_ritsu", "峰月律"), ("p_yuno", "ユノさん"), ("b_mewtype", "夢見た")],
}

CONFIDENCE = {1: "⚠️", 2: "⚠️", 4: "⚠️", 10: "⚠️", 32: "⚠️", 132: "⚠️", 149: "⚠️",
              156: "⚠️", 160: "⚠️", 64: "⚠️"}


def zh_forms(group_id):
    zh = GROUPS[group_id].get("zh") or {}
    forms = list(zh.get("canonical_zh") or []) + list(zh.get("aliases") or [])
    return list(dict.fromkeys(forms))


def main() -> int:
    rows = []
    for unit in UNITS:
        idx = unit["idx"]
        ja = JA_FIX.get(idx) or unit["ja"]
        zh = ZH_FIX.get(idx) or unit["zh"]
        for group_id, variant in LABELS.get(idx, []):
            group = GROUPS[group_id]
            rows.append({
                "sample_id": f"dense20_{idx:03d}_{group_id}",
                "split": "dense-20",
                "group": group_id,
                "label": "pos",
                "variant": variant,
                "ja_ref": ja,
                "zh_ref": zh,
                "chunk_start_s": round(unit["start"], 2),
                "chunk_end_s": round(unit["end"], 2),
                "duration_s": round(unit["end"] - unit["start"], 2),
                "allowed_zh": zh_forms(group_id),
                "name_forms_zh": list((group.get("zh") or {}).get("name_forms_zh") or []),
                "confidence": CONFIDENCE.get(idx, ""),
            })
    units_out = []
    for unit in UNITS:
        idx = unit["idx"]
        units_out.append({
            "idx": idx,
            "start": round(unit["start"], 2),
            "end": round(unit["end"], 2),
            "ja_ref": JA_FIX.get(idx) or unit["ja"],
            "zh_ref": ZH_FIX.get(idx) or unit["zh"],
            "groups": [group for group, _ in LABELS.get(idx, [])],
        })
    (ROOT / "gt" / "dense20_units.json").write_text(
        json.dumps(units_out, ensure_ascii=False, indent=1), encoding="utf-8")
    out = ROOT / "gt" / "dense20_rows.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("rows:", len(rows), "units with labels:", len(LABELS))
    per_group = {}
    for row in rows:
        per_group[row["group"]] = per_group.get(row["group"], 0) + 1
    print("per group:", dict(sorted(per_group.items(), key=lambda kv: -kv[1])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
