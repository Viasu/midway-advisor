"""Verified Simplified Chinese aliases and room mappings observed in Test picture screenshots.

Only entries directly visible in real Midway of Madness (迷乱奇境) captures are
recorded here. Unobserved items, heroes, and recipes are intentionally omitted.
"""
from __future__ import annotations

ITEM_ZH_TO_EN: dict[str, str] = {
    "黑皇杖": "Black King Bar",
    "猎鹰战刃": "Falcon Blade",
    "达贡之神力": "Dagon",
    "动力鞋": "Power Treads",
    "纷争面纱": "Veil of Discord",
    "散华": "Sange",
    "夜叉": "Yasha",
    "振魂石": "Soul Booster",
    "漩涡": "Maelstrom",
    "阿哈利姆神杖": "Aghanim's Scepter",
    "阿哈利姆魔晶": "Aghanim's Shard",
    "水晶剑": "Crystalys",
    "疯狂面具": "Mask of Madness",
    "魔鬼意志": "Devil's Will",
    "阿托斯之棍": "Rod of Atos",
    "撒旦之邪力": "Satanic",
    "吸血鬼獠牙": "Vampire Fangs",
    "骑士剑": "Paladin Sword",
    "蝴蝶": "Butterfly",
    "空明杖": "Oblivion Staff",
    "坚韧球": "Perseverance",
    "圣化护服": "Consecrated Wraps",
    "辉耀": "Radiance",
    "奥林匹斯护手": "Gauntlets of Strength",
    "鱼竿": "Fishing Rod",
    "EUL的神圣法杖": "Eul's Scepter of Divinity",
    "超维视界披风": "Glimmer Cape",
    "闪烁匕首": "Blink Dagger",
    "盛势闪光": "Overwhelming Blink",
    "代达罗斯之殇": "Daedalus",
    "怨灵系带": "Wraith Band",
}

HERO_ZH_TO_KEY: dict[str, str] = {
    "虚无之灵": "void_spirit",
    "过无之灵": "void_spirit",  # WinRT zh-Hans-CN glyph confusion on tiny HUD hero label
    "狙击手": "sniper",
    "天穹守望者": "arc_warden",
}

NPC_ZH_TO_ID: dict[str, str] = {
    "炸毛怪": "sparky",
    "老滑头": "slick",
}

# Verified stage labels observed in Screenshot 2026-12-22 053952..054518 & found_02.
ROOM_LABEL_TO_INDEX: dict[str, int] = {
    "关卡 1-1": 1,
    "关卡 1-3": 3,
    "第1关: 终章": 4,
    "杂耍表演 1": 5,
    "关卡 2-1": 6,
    "关卡 2-2": 7,
    "关卡 2-3": 8,
    "第2关: 终章": 9,
    "杂耍表演 2": 10,
    "关卡 3-1": 11,
}

LIFE_STATUS_ZH: dict[str, str] = {
    "生命数达到最大": "max_lives",
    "生达到最大": "max_lives",
}
