import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image

import pipeline

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "assets", "out")
SHEET = os.path.join(BASE, "assets", "sheet")
REF = os.path.join(BASE, "assets", "refs", "fengshen")
PAL = pipeline.PALETTES["endesga32"]["colors"]


def to_sprite(im, target_h=112, max_w=116, canvas=128, bottom=120):
    im = im.convert("RGBA")
    a = im.getchannel("A")
    bbox = a.getbbox()
    if not bbox:
        raise ValueError("空帧")
    im = im.crop(bbox)
    w, h = im.size
    scale = target_h / float(h)
    if w * scale > max_w:
        scale = max_w / float(w)
    size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
    resample = Image.NEAREST if abs(scale - 1.0) < 0.06 else Image.LANCZOS
    im = im.resize(size, resample)
    rgb = pipeline._map_to_palette(im, PAL, 0.0).convert("RGBA")
    rgb.putalpha(im.getchannel("A"))
    sprite = pipeline.binarize_alpha(rgb, 128)
    canvas_im = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    x = (canvas - sprite.width) // 2
    y = bottom - sprite.height
    canvas_im.alpha_composite(sprite, (x, y))
    return canvas_im


def load_large(path):
    im = pipeline.open_image(path)
    im = pipeline.remove_white_bg(im, 242)
    return to_sprite(im)


stand_front = pipeline.open_image(os.path.join(OUT, "fengshen_infantry_128.png"))
stand_side = pipeline.open_image(os.path.join(OUT, "fengshen_inf_side_128.png"))
stand_back = pipeline.open_image(os.path.join(OUT, "fengshen_inf_back_128.png"))
stand_left = stand_side.transpose(Image.FLIP_LEFT_RIGHT)
stand = {"down": stand_front, "left": stand_left, "up": stand_back, "right": stand_side}

walk_front = load_large(os.path.join(REF, "inf_walk_front_1024.png"))
walk_side = load_large(os.path.join(REF, "inf_walk_side_1024.png"))
walk_back = load_large(os.path.join(REF, "inf_walk_back_1024.png"))
walk_left = walk_side.transpose(Image.FLIP_LEFT_RIGHT)
walk = {"down": walk_front, "left": walk_left, "up": walk_back, "right": walk_side}

FRAME_DIR = os.path.join(OUT, "fengshen_inf_frames")
os.makedirs(FRAME_DIR, exist_ok=True)
for d, im in stand.items():
    im.save(os.path.join(FRAME_DIR, "%s_stand.png" % d))
for d, im in walk.items():
    im.save(os.path.join(FRAME_DIR, "%s_walk.png" % d))

# 四向图：down / left / up / right
order = ["down", "left", "up", "right"]
dir_frames = [stand[d] for d in order]
dir_sheet, dir_atlas = pipeline.make_sheet(dir_frames, cols=4, cell=(128, 128))
dir_atlas["directions"] = {d: i for i, d in enumerate(order)}
dir_atlas["subject"] = "fengshen shang infantry"
dir_atlas["palette"] = "endesga32"
dir_png = os.path.join(SHEET, "sheet_fengshen_inf_dirs.png")
dir_json = os.path.join(SHEET, "sheet_fengshen_inf_dirs.json")
dir_sheet.save(dir_png)
with open(dir_json, "w", encoding="utf-8") as f:
    json.dump(dir_atlas, f, ensure_ascii=False, indent=2)

# 行走表：行 = 方向，列 = 站立 / 迈步
walk_frames = []
for d in order:
    walk_frames += [stand[d], walk[d]]
walk_sheet, walk_atlas = pipeline.make_sheet(walk_frames, cols=2, cell=(128, 128))
walk_atlas["directions"] = {d: i for i, d in enumerate(order)}
walk_atlas["animations"] = [
    {"name": "%s_walk" % d, "fps": 4.0, "loop": True, "frames": [i * 2, i * 2 + 1]}
    for i, d in enumerate(order)
]
walk_atlas["subject"] = "fengshen shang infantry"
walk_atlas["palette"] = "endesga32"
walk_png = os.path.join(SHEET, "sheet_fengshen_inf_walk.png")
walk_json = os.path.join(SHEET, "sheet_fengshen_inf_walk.json")
walk_sheet.save(walk_png)
with open(walk_json, "w", encoding="utf-8") as f:
    json.dump(walk_atlas, f, ensure_ascii=False, indent=2)

print("dirs", dir_sheet.size, "walk", walk_sheet.size)
