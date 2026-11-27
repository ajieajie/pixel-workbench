"""把 pixelmon 自带的 GPL 调色板并入工作台 palettes.json。

用法：python tools/merge_palettes.py
规则：
  - 保留原有手写的 10 套（带中文标签），其余条目前每次重建
  - 键名取文件名去掉 (数量) 与扩展名（小写、只留字母数字）
  - 颜色集合与已有条目完全相同 -> 跳过
  - 颜色数 > 96 的（VGA/WEB-SAFE/QUAKE 等）不并，避免下拉框过长
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GPL_DIRS = [
    os.path.join(HERE, "vendor", "pixelmon", "custom_nodes", "pixelart_palette", "gpl"),
    os.path.join(HERE, "vendor", "pixelmon", "custom_nodes", "gpl"),
]
OUT = os.path.join(HERE, "palettes.json")
CURATED = ["pico8", "endesga32", "gameboy", "db16", "sweetie16", "nes",
           "mono", "grey4", "cyber", "autumn"]
MAX_COLORS = 96


def clean_name(base):
    base = re.sub(r"\.(gpl|pal)$", "", base, flags=re.I)
    base = re.sub(r"\(\s*\d+\s*\)", "", base).replace(".PAL", "").replace(".GPL", "")
    return base.strip(" -_")


def slug(name):
    s = clean_name(name).lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def parse_gpl(path):
    name, colors = None, []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("Name:"):
                name = line.split(":", 1)[1].strip()
                continue
            if not line or line.startswith("#") or line.startswith("GIMP") or line.startswith("Columns"):
                continue
            parts = line.split()
            if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
                r, g, b = (int(v) for v in parts[:3])
                colors.append("#%02X%02X%02X" % (r, g, b))
    return name, colors


def main():
    with open(OUT, "r", encoding="utf-8") as f:
        data = json.load(f)
    out = {k: data[k] for k in CURATED if k in data}

    seen = {k: frozenset(v.get("colors", [])) for k, v in out.items()}

    files = []
    for d in GPL_DIRS:
        if os.path.isdir(d):
            files += [os.path.join(d, n) for n in os.listdir(d) if n.lower().endswith((".gpl", ".pal"))]

    added = skipped = 0
    for path in sorted(files):
        base = os.path.splitext(os.path.basename(path))[0]
        label_name, colors = parse_gpl(path)
        if not colors or len(colors) > MAX_COLORS:
            skipped += 1
            continue
        name = clean_name(label_name or base) or clean_name(base)
        key = slug(name)
        if not key:
            continue
        cset = frozenset(colors)
        if cset in seen.values():
            skipped += 1
            continue
        if key in out:
            key += "2"
        out[key] = {"label": "%s (%d)" % (name, len(colors)), "colors": colors}
        seen[key] = cset
        added += 1

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("added=%d skipped=%d total=%d" % (added, skipped, len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
