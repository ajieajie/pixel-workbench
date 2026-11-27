"""从 pixelmon 的 presets/*.json 提取可复用参数，生成工作台用的 presets.json。

pixelmon 预设里真正有价值的是「提示词 + 负向词 + 出图像素尺寸 + 调色板 + 透明 + 网格吸附」，
这些不依赖它自己的模型/节点，可以直接搬到本工作台。
"""
import json
import os
import re

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(HERE, "vendor", "pixelmon", "presets")
OUT = os.path.join(HERE, "presets.json")

# 只挑这些（其余留给用户自己看原始 JSON）
WANTED = {
    "UF-mon-slime": ("怪物", "史莱姆"),
    "UF-mon-goblin": ("怪物", "哥布林"),
    "UF-mon-red-dragon": ("怪物", "红龙"),
    "UF-mon-skeleton-warrior": ("怪物", "骷髅兵"),
    "UF-mon-ghost": ("怪物", "幽灵"),
    "UF-mon-vampire-bat": ("怪物", "吸血蝙蝠"),
    "UF-mon-mimic": ("怪物", "宝箱怪"),
    "UF-char-knight": ("角色", "骑士"),
    "UF-char-wizard": ("角色", "法师"),
    "UF-char-cleric": ("角色", "牧师"),
    "UF-char-rogue": ("角色", "盗贼"),
    "UF-char-villager": ("角色", "村民"),
    "UF-char-topdown-hero-32": ("角色", "俯视勇者"),
    "UF-item-health-potion": ("道具", "红药水"),
    "UF-item-iron-sword": ("道具", "铁剑"),
    "UF-item-gold-key": ("道具", "金钥匙"),
    "UF-item-heart": ("道具", "红心"),
    "UF-item-gem": ("道具", "宝石"),
    "UF-prop-treasure-chest": ("道具", "宝箱"),
    "UF-prop-barrel": ("道具", "木桶"),
    "UF-prop-wall-torch": ("道具", "壁挂火把"),
    "UF-prop-cauldron": ("道具", "大锅"),
    "UF-tex-grass-ground": ("地形", "草地"),
    "UF-tex-cobblestone-floor": ("地形", "鹅卵石"),
    "UF-tex-red-brick-wall": ("地形", "红砖墙"),
    "UF-tex-water": ("地形", "水面"),
    "UF-tex-lava": ("地形", "岩浆"),
    "UF-tex-dungeon-stone-wall": ("地形", "地牢石墙"),
    "UF-tex-wood-plank-floor": ("地形", "木地板"),
    "UF-evolve-starter": ("风格", "进化基底"),
}

# pixelmon 调色板名 -> 本工作台键
PAL_MAP = {
    "none": "endesga32", "pico8": "pico8", "pico-8": "pico8",
    "endesga32": "endesga32", "endesga-32": "endesga32_px",
    "endesga16": "endesga16", "endesga-16": "endesga16",
    "gameboy": "gameboy", "nes": "nes55", "ega": "ega" if False else "endesga32",
    "c64": "c64", "vga": "endesga32",
}


def find_preset(name):
    for root, _, files in os.walk(SRC):
        for f in files:
            if f == name + ".json":
                return os.path.join(root, f)
    return None


def main():
    items = []
    for pid, (cat, cn) in WANTED.items():
        path = find_preset(pid)
        if not path:
            print("缺预设:", pid)
            continue
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        form = (d.get("snapshot") or {}).get("form") or {}
        size = form.get("outW") or 64
        items.append({
            "id": pid,
            "name": cn,
            "category": cat,
            "prompt": form.get("subject", ""),
            "negative": form.get("negative", ""),
            "size": int(size),
            "palette": PAL_MAP.get((form.get("palette") or "none").lower(), "endesga32"),
            "transparent": bool(form.get("transparent", True)),
            "snap": bool(form.get("snap_pixels", True)),
            "despeckle": int(form.get("despeckle", 1) or 0),
            "styles": form.get("styles") or [],
        })

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"_note": "来自 grymmjack/pixelmon 的 presets，已映射到本工作台参数",
                   "items": items}, f, ensure_ascii=False, indent=2)
    print("presets=%d" % len(items))
    for it in items[:5]:
        print(" ", it["name"], it["size"], it["palette"], it["prompt"][:40])


if __name__ == "__main__":
    main()
