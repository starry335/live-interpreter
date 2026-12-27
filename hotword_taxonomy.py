"""Structural taxonomy for hotwords: relationship tier + entity kind.

The glossary used to be a flat ``source => target`` list plus three ad-hoc
checkbox groups.  That is not enough to *judge* a hit: the same surface can be
a person's nickname, a band, a work, a game, a song or a running gag, and the
Decision judge has to ask a different question for each.  It also matters how
*distant* a term is from the stream owner:

``tier 1``
    The five Yumemita members, MewType itself, and the always-on umbrella
    (``BanG Dream``).  These are "the person is talking about themselves".
``tier 2``
    First-degree relations: the franchise they belong to, its other bands and
    cast, the mobile games, the parent company.  "邦多利其他" in the launcher.
``tier 3``
    Everything further away: family gags, food/meme nicknames, collab titles.

``kind`` is the part-of-speech-like entity class (人/乐队/作品/游戏/歌曲/
吉祥物/公司/梗).  The Decision layer turns it into a targeted question, e.g.
for ``game`` it asks "这句是在说这款游戏，还是普通词？" instead of the
person-oriented "是不是这位成员？".

This module is deliberately data-only: no imports from ``hotwords`` or
``hotword_groups`` so both can depend on it without a cycle.  ``hotword_groups``
and ``hotwords`` read the ``group`` field from here, so the launcher checkbox a
term belongs to is defined exactly once.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import threading
import time
from typing import Dict, Iterable, List, Optional, Tuple

ENV_PATH = "LIVEINTERPRETER_HOTWORD_TAXONOMY"
CUSTOM_FILENAME = "hotword_taxonomy_custom.json"
CUSTOM_SCHEMA = "hotword-taxonomy/v1"

# Relationship tiers.
TIER_CORE = 1
TIER_FIRST_DEGREE = 2
TIER_DISTANT = 3
TIERS = (TIER_CORE, TIER_FIRST_DEGREE, TIER_DISTANT)
TIER_LABELS = {
    TIER_CORE: "梦限大本团（零度关系）",
    TIER_FIRST_DEGREE: "邦多利一度关系",
    TIER_DISTANT: "更远关系（家人/梗/联动）",
}

# Entity kinds (the "词性" the Decision questions are specialised for).
KIND_PERSON = "person"
KIND_BAND = "band"
KIND_WORK = "work"
KIND_GAME = "game"
KIND_SONG = "song"
KIND_MASCOT = "mascot"
KIND_COMPANY = "company"
KIND_GAG = "gag"
KIND_UNKNOWN = "unknown"
KINDS = (KIND_PERSON, KIND_BAND, KIND_WORK, KIND_GAME, KIND_SONG,
         KIND_MASCOT, KIND_COMPANY, KIND_GAG)
# Kinds that are multi-mora proper nouns: a kana surface of 3+ mora is
# distinctive enough to be injected without the person-name honourific gate
# (ガルパ, アワーノーツ).  Person names stay gated because they collide with
# ordinary words (ゆの/ののか/あられ).
PROPER_KINDS = (KIND_BAND, KIND_WORK, KIND_GAME, KIND_SONG, KIND_COMPANY)
KIND_LABELS = {
    KIND_PERSON: "人物（成员/角色/人名昵称）",
    KIND_BAND: "乐队/组合",
    KIND_WORK: "作品/企划",
    KIND_GAME: "游戏",
    KIND_SONG: "歌曲",
    KIND_MASCOT: "吉祥物/玩偶/宠物",
    KIND_COMPANY: "公司/企业",
    KIND_GAG: "梗/固定玩笑称呼",
    KIND_UNKNOWN: "未知类别",
}
# What the candidate would be if it is *not* referring to the glossary entity.
KIND_NEGATIVES = {
    KIND_PERSON: "普通词、同音词、语气词，或别的作品角色（不是这个人）",
    KIND_BAND: "普通名词、动词活用，或别的组合（不是这支乐队）",
    KIND_WORK: "普通词，或别的作品（不是这部作品）",
    KIND_GAME: "普通词、动词/形容词活用，或别的游戏（不是这款游戏）",
    KIND_SONG: "普通词、歌词片段，或别的歌（不是这首歌）",
    KIND_MASCOT: "普通名词/拟声词，或别的角色（不是这个玩偶/宠物）",
    KIND_COMPANY: "普通名词，或别的公司（不是这家公司）",
    KIND_GAG: "普通词（不是这个梗/固定称呼）",
    KIND_UNKNOWN: "普通词、同音词或别的实体",
}
# Launcher checkbox group per relationship tier.
GROUP_BY_TIER = {
    TIER_CORE: "mewtype",
    TIER_FIRST_DEGREE: "bangdream",
    TIER_DISTANT: "family",
}
DEFAULT_GROUP = "mewtype"


@dataclass(frozen=True)
class TermProfile:
    tier: int = TIER_CORE
    kind: str = KIND_UNKNOWN
    group: str = DEFAULT_GROUP
    note: str = ""
    entity: str = ""
    custom: bool = False

    @property
    def tier_label(self) -> str:
        return TIER_LABELS.get(self.tier, str(self.tier))

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, KIND_LABELS[KIND_UNKNOWN])

    @property
    def entity_id(self) -> str:
        return self.entity or ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "tier": self.tier,
            "kind": self.kind,
            "group": self.group,
            "note": self.note,
            "entity": self.entity_id,
            "custom": self.custom,
        }


def _person(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_PERSON, group, note, entity)


def _band(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_BAND, group, note, entity)


def _work(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_WORK, group, note, entity)


def _game(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_GAME, group, note, entity)


def _song(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_SONG, group, note, entity)


def _mascot(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_MASCOT, group, note, entity)


def _company(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_COMPANY, group, note, entity)


def _gag(tier: int, group: str, note: str = "", entity: str = "") -> TermProfile:
    return TermProfile(tier, KIND_GAG, group, note, entity)


# -- the table ---------------------------------------------------------------
# Keyed by canonical target.  A target that appears in both the strict and the
# expanded list is listed once.  ``tests/test_hotword_taxonomy.py`` asserts that
# every target of the shipped lists is covered here.
TARGETS: Dict[str, TermProfile] = {
    # --- tier 1: the five members + MewType ------------------------------
    "阿拉蕾": _person(TIER_CORE, "mewtype", "仲町あられ"),
    "阿拉蕾酱": _person(TIER_CORE, "mewtype", "仲町あられ"),
    "阿拉蕾桑": _person(TIER_CORE, "mewtype", "仲町あられ + さん"),
    "仲町阿拉蕾": _person(TIER_CORE, "mewtype", "仲町あられ 全名"),
    "野乃花": _person(TIER_CORE, "mewtype", "宮永ののか"),
    "野乃酱": _person(TIER_CORE, "mewtype", "宮永ののか"),
    "野乃花桑": _person(TIER_CORE, "mewtype", "宮永ののか + さん"),
    "宫永野乃花": _person(TIER_CORE, "mewtype", "宮永ののか 全名"),
    "野乃花王国": _gag(TIER_DISTANT, "family", "のの王国 梗"),
    "律": _person(TIER_CORE, "mewtype", "峰月律"),
    "律酱": _person(TIER_CORE, "mewtype", "峰月律"),
    "律桑": _person(TIER_CORE, "mewtype", "峰月律 + さん"),
    "峰月律": _person(TIER_CORE, "mewtype", "峰月律 全名"),
    "废柴吃货太阳神律": _gag(TIER_DISTANT, "family", "律的自嘲梗"),
    "都子": _person(TIER_CORE, "mewtype", "藤都子"),
    "都子桑": _person(TIER_CORE, "mewtype", "藤都子 + さん"),
    "藤都子": _person(TIER_CORE, "mewtype", "藤都子 全名"),
    "由乃": _person(TIER_CORE, "mewtype", "千石ユノ"),
    "由乃酱": _person(TIER_CORE, "mewtype", "千石ユノ"),
    "由乃亲": _person(TIER_CORE, "mewtype", "千石ユノ（ゆのち）"),
    "由乃桑": _person(TIER_CORE, "mewtype", "千石ユノ + さん"),
    "千石由乃": _person(TIER_CORE, "mewtype", "千石ユノ 全名"),
    "千石由乃桑": _person(TIER_CORE, "mewtype", "千石ユノ 全名 + さん"),
    "千石桑": _person(TIER_CORE, "mewtype", "千石ユノ 姓氏 + さん"),
    "千石": _person(TIER_CORE, "mewtype", "千石ユノ 姓氏"),
    "梦限大": _band(TIER_CORE, "mewtype", "梦限大MewType 简称"),
    "梦限大MewType": _band(TIER_CORE, "mewtype", "本团"),
    "MewType": _band(TIER_CORE, "mewtype", "本团"),
    # -- tier 2 but always-on in the launcher (umbrella) -------------------
    "BanG Dream": _work(TIER_FIRST_DEGREE, "mewtype", "企划总名，常驻上下文"),
    "薇欧拉": _person(TIER_FIRST_DEGREE, "mewtype", "动画原创角色 ビオラ"),
    # --- tier 2: 邦多利其他 ----------------------------------------------
    "MyGO": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Mujica": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Ave Mujica": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Poppin Party": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Afterglow": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Pastel Palettes": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Roselia": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Hello Happy World": _band(TIER_FIRST_DEGREE, "bangdream"),
    "Morfonica": _band(TIER_FIRST_DEGREE, "bangdream"),
    "RAISE A SUILEN": _band(TIER_FIRST_DEGREE, "bangdream"),
    "一家Dumb Rock": _band(TIER_FIRST_DEGREE, "bangdream"),
    "一家Dumb Rock桑": _band(TIER_FIRST_DEGREE, "bangdream", "一家Dumb Rock + さん"),
    "millsage": _band(TIER_FIRST_DEGREE, "bangdream"),
    # Our Notes five bands: millsage / 一家Dumb Rock members.
    "汐见萤": _person(TIER_FIRST_DEGREE, "bangdream", "millsage Key.&Vo."),
    "萤": _person(TIER_FIRST_DEGREE, "bangdream", "汐見蛍 简称"),
    "萤酱": _person(TIER_FIRST_DEGREE, "bangdream", "汐見蛍 + ちゃん"),
    "伊泽枣": _person(TIER_FIRST_DEGREE, "bangdream", "millsage Gt."),
    "枣": _person(TIER_FIRST_DEGREE, "bangdream", "伊沢なつめ 简称"),
    "枣酱": _person(TIER_FIRST_DEGREE, "bangdream", "伊沢なつめ + ちゃん"),
    "琴平凪": _person(TIER_FIRST_DEGREE, "bangdream", "millsage Gt."),
    "凪": _person(TIER_FIRST_DEGREE, "bangdream", "琴平凪 简称"),
    "凪酱": _person(TIER_FIRST_DEGREE, "bangdream", "琴平凪 + ちゃん"),
    "滨崎茉幌": _person(TIER_FIRST_DEGREE, "bangdream", "millsage Ba."),
    "茉幌": _person(TIER_FIRST_DEGREE, "bangdream", "浜崎まほろ 简称"),
    "茉幌酱": _person(TIER_FIRST_DEGREE, "bangdream", "浜崎まほろ + ちゃん"),
    "和泉朋花": _person(TIER_FIRST_DEGREE, "bangdream", "millsage Dr."),
    "朋花": _person(TIER_FIRST_DEGREE, "bangdream", "和泉朋花 简称"),
    "朋花酱": _person(TIER_FIRST_DEGREE, "bangdream", "和泉朋花 + ちゃん"),
    "须贺蕾叶": _person(TIER_FIRST_DEGREE, "bangdream", "一家Dumb Rock Gt.&Vo."),
    "须贺": _person(TIER_FIRST_DEGREE, "bangdream", "須賀蕾叶 姓氏"),
    "须贺桑": _person(TIER_FIRST_DEGREE, "bangdream", "須賀さん / 菅さん 误听"),
    "蕾叶": _person(TIER_FIRST_DEGREE, "bangdream", "須賀蕾叶 简称"),
    "蕾叶酱": _person(TIER_FIRST_DEGREE, "bangdream", "須賀蕾叶 + ちゃん"),
    "马桥心玖": _person(TIER_FIRST_DEGREE, "bangdream", "一家Dumb Rock Gt.&Vo."),
    "马桥": _person(TIER_FIRST_DEGREE, "bangdream", "馬橋心玖 姓氏"),
    "心玖": _person(TIER_FIRST_DEGREE, "bangdream", "馬橋心玖 简称"),
    "心玖酱": _person(TIER_FIRST_DEGREE, "bangdream", "馬橋心玖 + ちゃん"),
    "矢仓蓬咲": _person(TIER_FIRST_DEGREE, "bangdream", "一家Dumb Rock Ba."),
    "矢仓": _person(TIER_FIRST_DEGREE, "bangdream", "矢倉蓬咲 姓氏"),
    "蓬咲": _person(TIER_FIRST_DEGREE, "bangdream", "矢倉蓬咲 简称"),
    "蓬咲酱": _person(TIER_FIRST_DEGREE, "bangdream", "矢倉蓬咲 + ちゃん"),
    "梅里千樱梨": _person(TIER_FIRST_DEGREE, "bangdream", "一家Dumb Rock Dr."),
    "梅里": _person(TIER_FIRST_DEGREE, "bangdream", "梅里ちえり 姓氏"),
    "千樱梨": _person(TIER_FIRST_DEGREE, "bangdream", "梅里ちえり 简称"),
    "千樱梨酱": _person(TIER_FIRST_DEGREE, "bangdream", "梅里ちえり + ちゃん"),
    "四宫宁月": _person(TIER_FIRST_DEGREE, "bangdream", "一家Dumb Rock Key."),
    "四宫": _person(TIER_FIRST_DEGREE, "bangdream", "四宮寧月 姓氏"),
    "宁月": _person(TIER_FIRST_DEGREE, "bangdream", "四宮寧月 简称"),
    "宁月酱": _person(TIER_FIRST_DEGREE, "bangdream", "四宮寧月 + ちゃん"),
    "祥子": _person(TIER_FIRST_DEGREE, "bangdream", "豊川祥子"),
    "祥子酱": _person(TIER_FIRST_DEGREE, "bangdream", "豊川祥子"),
    "小祥": _person(TIER_FIRST_DEGREE, "bangdream", "豊川祥子（さきちゃん）"),
    "睦子米": _person(TIER_FIRST_DEGREE, "bangdream", "若葉睦"),
    "睦子米酱": _person(TIER_FIRST_DEGREE, "bangdream", "若葉睦"),
    "初华": _person(TIER_FIRST_DEGREE, "bangdream", "三角初華"),
    "初华酱": _person(TIER_FIRST_DEGREE, "bangdream", "三角初華"),
    "海铃": _person(TIER_FIRST_DEGREE, "bangdream", "八幡海鈴"),
    "海铃酱": _person(TIER_FIRST_DEGREE, "bangdream", "八幡海鈴"),
    "喵梦": _person(TIER_FIRST_DEGREE, "bangdream", "祐天寺にゃむ"),
    "喵梦酱": _person(TIER_FIRST_DEGREE, "bangdream", "祐天寺にゃむ"),
    "灯": _person(TIER_FIRST_DEGREE, "bangdream", "高松燈"),
    "灯酱": _person(TIER_FIRST_DEGREE, "bangdream", "高松燈"),
    "爱音": _person(TIER_FIRST_DEGREE, "bangdream", "千早愛音"),
    "爱音酱": _person(TIER_FIRST_DEGREE, "bangdream", "千早愛音"),
    "乐奈": _person(TIER_FIRST_DEGREE, "bangdream", "要楽奈"),
    "乐奈酱": _person(TIER_FIRST_DEGREE, "bangdream", "要楽奈"),
    "素世": _person(TIER_FIRST_DEGREE, "bangdream", "長崎そよ"),
    "素世酱": _person(TIER_FIRST_DEGREE, "bangdream", "長崎そよ"),
    "素世桑": _person(TIER_FIRST_DEGREE, "bangdream", "長崎そよ + さん"),
    "立希": _person(TIER_FIRST_DEGREE, "bangdream", "椎名立希"),
    "立希酱": _person(TIER_FIRST_DEGREE, "bangdream", "椎名立希"),
    "木谷高明": _person(TIER_FIRST_DEGREE, "bangdream", "武士道社长"),
    "木谷社长": _person(TIER_FIRST_DEGREE, "bangdream", "武士道社长"),
    "丰川集团": _company(TIER_FIRST_DEGREE, "bangdream", "豊川グループ"),
    "武士道": _company(TIER_FIRST_DEGREE, "bangdream", "ブシロード"),
    "少女乐团派对": _game(TIER_FIRST_DEGREE, "bangdream", "ガルパ / ガールズバンドパーティ！"),
    "Our Notes": _game(TIER_FIRST_DEGREE, "bangdream", "アワーノーツ，2026-09 新音游"),
    "yunos": _gag(TIER_DISTANT, "family", "由乃的粉丝称呼（英文词，按原样译）"),
    # --- tier 3: family + gags + collab extras ----------------------------
    "妈妈永": _person(TIER_DISTANT, "family", "母亲（ママまち）"),
    "爸爸永": _person(TIER_DISTANT, "family", "父亲（パパまち）"),
    "Angel Beats": _work(TIER_DISTANT, "family", "联动作品"),
    "Girls Dead Monster": _band(TIER_DISTANT, "family", "联动乐队"),
    "Gradient": _song(TIER_DISTANT, "family", "曲名"),
    "Kohaku": _song(TIER_DISTANT, "family", "コハク，あられ作词"),
    "Tuning": _song(TIER_DISTANT, "family", "チューニング"),
    "Super Bunny Man": _game(TIER_DISTANT, "family", "联动游戏"),
    "VALORANT": _game(TIER_DISTANT, "family", "联动游戏"),
    "健身拳击": _game(TIER_DISTANT, "family", "联动游戏"),
}

# The five short display names.  A bare 2-3 kana ASR spelling of one of these
# may be treated as the person; every other target needs a strong surface.
BARE_CORE_TARGETS: Tuple[str, ...] = ("阿拉蕾", "野乃花", "律", "都子", "由乃")

# ASR-only / asr-warm sources have no ``source => target`` pair, so they are
# classified by source spelling.

# One entity, several canonical spellings (由乃/由乃酱/由乃亲).  Recall,
# judging and scoring must agree on the entity, otherwise a correct
# ゆのち hit looks like a miss for 由乃.
# Benchmark gold spellings are aliases of the same entity (小灯 / MyGO!!!!! /
# RAS …).  Without these, a correct 「ともりちゃん→灯酱」 hit looks like a miss
# for 「小灯」 and every score is under-reported.
ENTITY_TARGETS: Dict[str, Tuple[str, ...]] = {
    'arare': ('阿拉蕾', '阿拉蕾酱', '阿拉蕾桑', '仲町阿拉蕾'),
    'nonoka': ('野乃花', '野乃酱', '野乃花桑', '宫永野乃花'),
    'ritsu': ('律', '律酱', '律桑', '峰月律'),
    'miyako': ('都子', '都子桑', '藤都子'),
    'yuno': ('由乃', '由乃酱', '由乃亲', '由乃桑', '千石由乃', '千石由乃桑', '千石桑', '千石'),
    'mewtype': ('梦限大', '梦限大MewType', 'MewType'),
    'mygo': ('MyGO',),
    'avemujica': ('Mujica', 'Ave Mujica'),
    'anon': ('爱音', '爱音酱'),
    'tomori': ('灯', '灯酱'),
    'soyo': ('素世', '素世酱', '素世桑'),
    'taki': ('立希', '立希酱'),
    'rana': ('乐奈', '乐奈酱'),
    'sakiko': ('祥子', '祥子酱', '小祥'),
    'mutsumi': ('睦子米', '睦子米酱'),
    'uika': ('初华', '初华酱'),
    'umiri': ('海铃', '海铃酱'),
    'nyamu': ('喵梦', '喵梦酱'),
    'garupa': ('少女乐团派对',),
    'ournotes': ('Our Notes',),
    'toyokawa': ('丰川集团',),
    'shiomi': ('汐见萤', '萤'),
    'natsume': ('伊泽枣', '枣'),
    'nagi': ('琴平凪', '凪'),
    'mahoro': ('滨崎茉幌', '茉幌'),
    'houka': ('和泉朋花', '朋花'),
    'suga': ('须贺蕾叶', '须贺', '须贺桑', '蕾叶'),
    'mahashi': ('马桥心玖', '马桥', '心玖'),
    'yomogi': ('矢仓蓬咲', '矢仓', '蓬咲'),
    'chieri': ('梅里千樱梨', '梅里', '千樱梨'),
    'shizuku': ('四宫宁月', '四宫', '宁月'),
    'ikka': ('一家Dumb Rock',),
}
TARGET_ENTITY: Dict[str, str] = {target: entity for entity, targets in ENTITY_TARGETS.items() for target in targets}

SOURCE_OVERRIDES: Dict[str, TermProfile] = {
    "無限大": _band(TIER_CORE, "mewtype"),
    "なかまちあられ": _person(TIER_CORE, "mewtype"),
    "みやながののか": _person(TIER_CORE, "mewtype"),
    "みねつきりつ": _person(TIER_CORE, "mewtype"),
    "ふじみやこ": _person(TIER_CORE, "mewtype"),
    "せんごくゆの": _person(TIER_CORE, "mewtype"),
    "きたにこうめい": _person(TIER_FIRST_DEGREE, "bangdream"),
    "ママまち": _person(TIER_DISTANT, "family"),
    "パパまち": _person(TIER_DISTANT, "family"),
    "弟まち": _person(TIER_DISTANT, "family"),
    "パパの": _person(TIER_DISTANT, "family"),
    "ママの": _person(TIER_DISTANT, "family"),
    "パパノ": _person(TIER_DISTANT, "family"),
    "ママノ": _person(TIER_DISTANT, "family"),
}


# Benchmark / fan spellings that denote the same entity but are not glossary
# targets (小灯 for 灯酱, MyGO!!!!! for MyGO, RAS for RAISE A SUILEN).  Scoring
# and judging compare entities, so these must map to the entity id.
ENTITY_ALIASES: Dict[str, str] = {
    "国王": "nonoka", "ノンちゃん": "nonoka",
    # 用户裁定：のの酱/野乃酱/野乃花 都是正确译名，按同一实体计分。
    "のの酱": "nonoka", "野乃酱": "nonoka", "野乃花酱": "nonoka",
    "阿拉蕾酱": "arare", "由乃酱": "yuno", "由乃亲": "yuno",
    "师傅": "ritsu", "りつ": "ritsu", "リツ": "ritsu",
    "あられん": "arare",
    "みや子": "miyako", "みやコン": "miyako", "ミやこ": "miyako",
    "ユノ": "yuno", "夢限大Mewtype": "mewtype", "Mewtype": "mewtype",
    "MyGO!!!!!": "mygo", "AveMujica": "avemujica",
    "小灯": "tomori", "ともりちゃん": "tomori",
    "そよ": "soyo", "たき": "taki", "らな": "rana", "ラーナ": "rana",
    "さきこ": "sakiko", "睦": "mutsumi", "ういか": "uika", "うみり": "umiri",
    "にゃむ": "nyamu",
    "Haro Hapi": "harohapi", "HaroHapi": "harohapi",
    "Hello Happy World": "harohapi", "Hello,Happy World!": "harohapi",
    "Hello, Happy World!": "harohapi",
    "Popipa": "popipa", "Poppin Party": "popipa", "PoppinParty": "popipa",
    "Poppin'Party": "popipa",
    "PasuPare": "pastel", "Pasupare": "pastel",
    "Pastel Palettes": "pastel", "PastelPalettes": "pastel",
    "Pastel*Palettes": "pastel",
    "RAS": "ras", "Raise A Suilen": "ras", "RAISE A SUILEN": "ras",
    "BanG Dream!": "BanG Dream", "一家Dumb Rock!": "ikka",
}


def _strip_decorative_punct(text: str) -> str:
    """Normalize decorative punctuation (!, ！, *, ', ∞, ,) to match stripped targets."""
    cleaned = text
    for ch in ("!", "！", "*", "'", "’", "∞", ","):
        cleaned = cleaned.replace(ch, " ")
    return " ".join(cleaned.split())


# -- custom runtime taxonomy (user-added hotwords) ---------------------------
_CUSTOM_LOCK = threading.RLock()
_CUSTOM_CACHE_PATH: Optional[str] = None
_CUSTOM_CACHE_KEY: Tuple[object, ...] = ()
_CUSTOM_TARGETS: Dict[str, TermProfile] = {}
_CUSTOM_SOURCES: Dict[str, TermProfile] = {}
_CUSTOM_ENTITIES: Dict[str, str] = {}
_CUSTOM_PATH_OVERRIDE: Optional[Path] = None


def custom_path_from_env() -> Optional[Path]:
    if _CUSTOM_PATH_OVERRIDE is not None:
        return _CUSTOM_PATH_OVERRIDE
    raw = os.environ.get(ENV_PATH, "").strip()
    return Path(raw).expanduser() if raw else None


def set_custom_path(path: Optional[Path]) -> None:
    """Override custom taxonomy path (primarily for tests & supervisor)."""
    global _CUSTOM_PATH_OVERRIDE, _CUSTOM_CACHE_KEY
    with _CUSTOM_LOCK:
        _CUSTOM_PATH_OVERRIDE = Path(path) if path is not None else None
        _CUSTOM_CACHE_KEY = ()
        _refresh_custom_locked(force=True)


def _normalize_profile_entry(raw: object, default_entity: str = "") -> Optional[TermProfile]:
    if not isinstance(raw, dict):
        return None
    try:
        tier = int(raw.get("tier", TIER_DISTANT))
    except (TypeError, ValueError):
        tier = TIER_DISTANT
    if tier not in TIERS:
        tier = TIER_DISTANT
    kind = str(raw.get("kind") or KIND_UNKNOWN).strip().lower()
    if kind not in KINDS:
        kind = KIND_UNKNOWN
    group = str(raw.get("group") or GROUP_BY_TIER.get(tier, DEFAULT_GROUP)).strip()
    if group not in {"mewtype", "bangdream", "family"}:
        group = GROUP_BY_TIER.get(tier, DEFAULT_GROUP)
    note = str(raw.get("note") or "").strip()[:160]
    entity = str(raw.get("entity") or default_entity or "").strip()[:64]
    return TermProfile(tier=tier, kind=kind, group=group, note=note, entity=entity, custom=True)


def load_custom(path: Optional[Path]) -> Dict[str, Dict[str, TermProfile]]:
    """Read custom taxonomy JSON without raising on missing/corrupt files."""
    targets: Dict[str, TermProfile] = {}
    sources: Dict[str, TermProfile] = {}
    if path is None:
        return {"targets": targets, "sources": sources}
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"targets": targets, "sources": sources}
    if not isinstance(raw, dict):
        return {"targets": targets, "sources": sources}
    for name, entry in (raw.get("targets") or {}).items():
        clean = str(name or "").strip()
        if not clean:
            continue
        prof = _normalize_profile_entry(entry, default_entity=clean)
        if prof is not None:
            targets[clean] = prof
    for name, entry in (raw.get("sources") or {}).items():
        clean = str(name or "").strip()
        if not clean:
            continue
        prof = _normalize_profile_entry(entry, default_entity=clean)
        if prof is not None:
            sources[clean] = prof
    return {"targets": targets, "sources": sources}


def save_custom(path: Path, data: Dict[str, object]) -> Dict[str, object]:
    """Atomically write custom taxonomy JSON (Windows sharing-violation safe)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean_targets: Dict[str, Dict[str, object]] = {}
    for name, entry in (data.get("targets") or {}).items() if isinstance(data.get("targets"), dict) else ():
        clean = str(name or "").strip()
        if not clean:
            continue
        prof = entry if isinstance(entry, TermProfile) else _normalize_profile_entry(entry, default_entity=clean)
        if prof is not None:
            clean_targets[clean] = {
                "tier": prof.tier,
                "kind": prof.kind,
                "group": prof.group,
                "note": prof.note,
                "entity": prof.entity_id or clean,
            }
    clean_sources: Dict[str, Dict[str, object]] = {}
    for name, entry in (data.get("sources") or {}).items() if isinstance(data.get("sources"), dict) else ():
        clean = str(name or "").strip()
        if not clean:
            continue
        prof = entry if isinstance(entry, TermProfile) else _normalize_profile_entry(entry, default_entity=clean)
        if prof is not None:
            clean_sources[clean] = {
                "tier": prof.tier,
                "kind": prof.kind,
                "group": prof.group,
                "note": prof.note,
                "entity": prof.entity_id or clean,
            }
    doc = {
        "schema": CUSTOM_SCHEMA,
        "targets": clean_targets,
        "sources": clean_sources,
    }
    payload = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        last_err: Optional[OSError] = None
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                last_err = None
                break
            except OSError as exc:
                last_err = exc
                time.sleep(0.015 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    # Refresh in-process cache immediately if this is the active file.
    with _CUSTOM_LOCK:
        active = custom_path_from_env()
        if active is not None:
            try:
                if active.resolve() == path.resolve():
                    _refresh_custom_locked(force=True)
            except OSError:
                _refresh_custom_locked(force=True)
    return doc


def merge_custom_entries(path: Path, entries: Iterable[Dict[str, object]]) -> Dict[str, object]:
    """Upsert custom target/source taxonomy records into ``path``."""
    existing = load_custom(path)
    targets: Dict[str, object] = {k: v for k, v in existing["targets"].items()}
    sources: Dict[str, object] = {k: v for k, v in existing["sources"].items()}
    for item in entries:
        if not isinstance(item, dict):
            continue
        target = str(item.get("target") or "").strip()
        source = str(item.get("source") or "").strip()
        prof = _normalize_profile_entry(item, default_entity=target or source)
        if prof is None:
            continue
        if target:
            targets[target] = prof
        if source and not target:
            sources[source] = prof
    return save_custom(path, {"targets": targets, "sources": sources})


def _refresh_custom_locked(force: bool = False) -> None:
    global _CUSTOM_CACHE_PATH, _CUSTOM_CACHE_KEY, _CUSTOM_TARGETS, _CUSTOM_SOURCES, _CUSTOM_ENTITIES
    path = custom_path_from_env()
    path_str = str(path) if path is not None else None
    if path is None:
        if _CUSTOM_TARGETS or _CUSTOM_SOURCES or _CUSTOM_CACHE_PATH is not None:
            _CUSTOM_CACHE_PATH = None
            _CUSTOM_CACHE_KEY = ()
            _CUSTOM_TARGETS = {}
            _CUSTOM_SOURCES = {}
            _CUSTOM_ENTITIES = {}
        return
    try:
        st = path.stat()
        key: Tuple[object, ...] = (path_str, st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        if _CUSTOM_TARGETS or _CUSTOM_SOURCES or _CUSTOM_CACHE_PATH != path_str:
            _CUSTOM_CACHE_PATH = path_str
            _CUSTOM_CACHE_KEY = ()
            _CUSTOM_TARGETS = {}
            _CUSTOM_SOURCES = {}
            _CUSTOM_ENTITIES = {}
        return
    except OSError:
        return
    if not force and key == _CUSTOM_CACHE_KEY:
        return
    loaded = load_custom(path)
    _CUSTOM_CACHE_PATH = path_str
    _CUSTOM_CACHE_KEY = key
    _CUSTOM_TARGETS = loaded["targets"]
    _CUSTOM_SOURCES = loaded["sources"]
    _CUSTOM_ENTITIES = {
        name: prof.entity_id
        for name, prof in _CUSTOM_TARGETS.items()
        if prof.entity_id
    }


def _get_custom() -> Tuple[Dict[str, TermProfile], Dict[str, TermProfile], Dict[str, str]]:
    with _CUSTOM_LOCK:
        _refresh_custom_locked()
        return _CUSTOM_TARGETS, _CUSTOM_SOURCES, _CUSTOM_ENTITIES


def is_custom_target(target: str) -> bool:
    text = str(target or "").strip()
    if not text:
        return False
    custom_targets, _, _ = _get_custom()
    if text in custom_targets:
        return True
    for suffix in ("桑", "酱"):
        if text.endswith(suffix) and text[:-len(suffix)] in custom_targets:
            return True
    return False


def custom_targets_snapshot() -> Dict[str, TermProfile]:
    custom_targets, _, _ = _get_custom()
    return dict(custom_targets)


def entity_of(target: str) -> str:
    """Entity id for a canonical target (由乃/由乃酱/由乃亲 -> yuno).

    Unknown targets are their own entity, so the helper is always safe.
    Dynamic honorific forms (都子酱/素世桑) resolve to their base target.
    """
    text = str(target or "").strip()
    _, _, custom_entities = _get_custom()
    if text in custom_entities:
        return custom_entities[text]
    if text in TARGET_ENTITY:
        return TARGET_ENTITY[text]
    if text in ENTITY_ALIASES:
        return ENTITY_ALIASES[text]
    normalized = _strip_decorative_punct(text)
    if normalized != text:
        if normalized in custom_entities:
            return custom_entities[normalized]
        if normalized in TARGET_ENTITY:
            return TARGET_ENTITY[normalized]
        if normalized in ENTITY_ALIASES:
            return ENTITY_ALIASES[normalized]
    for suffix in ("桑", "酱"):
        if text.endswith(suffix):
            base = text[:-len(suffix)]
            if base in custom_entities:
                return custom_entities[base]
            if base in TARGET_ENTITY:
                return TARGET_ENTITY[base]
            if base in ENTITY_ALIASES:
                return ENTITY_ALIASES[base]
    return text


def profile_for(target: str) -> TermProfile:
    """Profile of a canonical target; checks custom taxonomy first, then built-in."""
    text = str(target or "").strip()
    custom_targets, _, _ = _get_custom()
    profile = custom_targets.get(text) or TARGETS.get(text)
    if profile is None:
        normalized = _strip_decorative_punct(text)
        if normalized != text:
            profile = custom_targets.get(normalized) or TARGETS.get(normalized)
    if profile is None:
        for suffix in ("桑", "酱"):
            if text.endswith(suffix):
                base = custom_targets.get(text[:-len(suffix)]) or TARGETS.get(text[:-len(suffix)])
                if base is not None:
                    return TermProfile(base.tier, base.kind, base.group,
                                       base.note, entity_of(text), custom=base.custom)
        return TermProfile(TIER_CORE, KIND_UNKNOWN, DEFAULT_GROUP, "", entity_of(text), custom=False)
    if profile.entity:
        return profile
    return TermProfile(profile.tier, profile.kind, profile.group, profile.note,
                       entity_of(text), custom=profile.custom)


def profile_for_source(source: str) -> Optional[TermProfile]:
    text = str(source or "").strip()
    _, custom_sources, _ = _get_custom()
    return custom_sources.get(text) or SOURCE_OVERRIDES.get(text)


def tier_of(target: str) -> int:
    return profile_for(target).tier


def kind_of(target: str) -> str:
    return profile_for(target).kind


def group_for_target(target: str) -> str:
    return profile_for(target).group


def group_for_source(source: str) -> Optional[str]:
    profile = profile_for_source(source)
    return profile.group if profile else None


def unclassified(targets: Iterable[str]) -> List[str]:
    """Targets with no explicit entry (used by tests to stop drift)."""
    return [str(target) for target in targets
            if str(target or "").strip() not in TARGETS]


def within_tier(target: str, max_tier: int) -> bool:
    return profile_for(target).tier <= max(1, int(max_tier))


def describe(target: str) -> str:
    """One-line Chinese description for the Decision judge."""
    profile = profile_for(target)
    note = f"（{profile.note}）" if profile.note else ""
    return f"{target}：{profile.kind_label}，{profile.tier_label}{note}"


def covered_targets() -> Tuple[str, ...]:
    return tuple(sorted(TARGETS))


def core_person_targets() -> Tuple[str, ...]:
    """The five short member names a bare 2-3 kana ASR spelling may name.

    Only these get the "bare kana is allowed" evidence exception; full names,
    honorific forms and tier-2 people still need a strong surface.  Kept as an
    explicit list (not derived from tier 1) because the exception is about the
    short display name, not about every tier-1 spelling of the same person.
    """
    return BARE_CORE_TARGETS


def targets_in_tier(tier: int) -> Tuple[str, ...]:
    return tuple(sorted(target for target, profile in TARGETS.items()
                        if profile.tier == int(tier)))
