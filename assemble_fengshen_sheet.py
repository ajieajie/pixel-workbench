from PIL import Image, ImageDraw, ImageFont
import json, os, shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC_TURN = os.path.join(ROOT, r"assets\gen\_fourdir\ancient_chinese_shang_dynasty_infantryma_turnaround.png")
SRC_WALK = os.path.join(ROOT, r"assets\gen\_actions\ancient_chinese_shang_dynasty_infantryma_walk.png")
SRC_ATTACK = os.path.join(ROOT, r"assets\gen\_actions\ancient_chinese_shang_dynasty_infantryma_attack.png")
OUT = os.path.join(ROOT, r"assets\sheet")
os.makedirs(OUT, exist_ok=True)

turn = Image.open(SRC_TURN).convert("RGBA")
walk = Image.open(SRC_WALK).convert("RGBA")
attack = Image.open(SRC_ATTACK).convert("RGBA")
CELL = 128

# pixelmon's turnaround order: front, right(e), back, left(w). The w render came out facing right too,
# so the left view is the right one mirrored (which also keeps the pair's armour identical).
front = turn.crop((0, 0, CELL, CELL))
right = turn.crop((CELL, 0, 2 * CELL, CELL))
back = turn.crop((2 * CELL, 0, 3 * CELL, CELL))
left = right.transpose(Image.FLIP_LEFT_RIGHT)
frames = [front, left, back, right]

turn4 = Image.new("RGBA", (4 * CELL, CELL), (0, 0, 0, 0))
for i, f in enumerate(frames):
    turn4.paste(f, (i * CELL, 0), f)
turn4.save(os.path.join(OUT, "fengshen_turnaround_4x1.png"))

turn22 = Image.new("RGBA", (2 * CELL, 2 * CELL), (0, 0, 0, 0))
for i, f in enumerate(frames):
    turn22.paste(f, ((i % 2) * CELL, (i // 2) * CELL), f)
turn22.save(os.path.join(OUT, "fengshen_turnaround_2x2.png"))

walk.save(os.path.join(OUT, "fengshen_walk_6x1.png"))
attack.save(os.path.join(OUT, "fengshen_attack_6x1.png"))

actions = Image.new("RGBA", (6 * CELL, 2 * CELL), (0, 0, 0, 0))
actions.paste(walk, (0, 0), walk)
actions.paste(attack, (0, CELL), attack)
actions.save(os.path.join(OUT, "fengshen_actions_6x2.png"))

# preview board: directions on top, walk and attack below, labels in Chinese
board = Image.new("RGBA", (800, 470), (24, 24, 28, 255))
draw = ImageDraw.Draw(board)
try:
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 16)
except Exception:
    font = ImageFont.load_default()

def label(x, y, text):
    draw.text((x, y), text, font=font, fill=(235, 220, 190, 255))

label(16, 8, "四向：下 / 左 / 上 / 右")
for i, f in enumerate(frames):
    x = 80 + i * CELL
    board.paste(f, (x, 30), f)
    label(x + 44, 160, ["下", "左", "上", "右"][i])
label(16, 188, "行走 6 帧")
for i in range(6):
    f = walk.crop((i * CELL, 0, (i + 1) * CELL, CELL))
    board.paste(f, (80 + i * CELL, 210), f)
label(16, 348, "攻击 6 帧")
for i in range(6):
    f = attack.crop((i * CELL, 0, (i + 1) * CELL, CELL))
    board.paste(f, (80 + i * CELL, 370), f)
board.save(os.path.join(OUT, "fengshen_sheet_board.png"))

# GIF previews, built from the assembled (re-ordered) frames so they match the PNG sheets
def save_gif(frames, path, duration, loop=0, scale=1):
    fr = frames
    if scale != 1:
        fr = [f.resize((f.width * scale, f.height * scale), Image.NEAREST) for f in frames]
    fr[0].save(path, save_all=True, append_images=fr[1:], duration=duration, loop=loop,
               disposal=2, transparency=0)

save_gif(frames, os.path.join(OUT, "fengshen_turnaround.gif"), 250)
save_gif(frames, os.path.join(OUT, "fengshen_turnaround_x4.gif"), 250, scale=4)
walk_frames = [walk.crop((i * CELL, 0, (i + 1) * CELL, CELL)) for i in range(6)]
attack_frames = [attack.crop((i * CELL, 0, (i + 1) * CELL, CELL)) for i in range(6)]
save_gif(walk_frames, os.path.join(OUT, "fengshen_walk.gif"), 120)
save_gif(attack_frames, os.path.join(OUT, "fengshen_attack.gif"), 100)

atlas = {
    "name": "fengshen_infantry_pixelmon",
    "cell": [CELL, CELL],
    "source": "pixelmon sprite animation (local ComfyUI + SSD-1B + pixel_art_xl + controlnet-openpose-sdxl)",
    "directions": {"down": 0, "left": 1, "up": 2, "right": 3},
    "sheets": {
        "turnaround_4x1": {"file": "fengshen_turnaround_4x1.png", "cols": 4, "rows": 1},
        "turnaround_2x2": {"file": "fengshen_turnaround_2x2.png", "cols": 2, "rows": 2},
        "walk": {"file": "fengshen_walk_6x1.png", "cols": 6, "rows": 1},
        "attack": {"file": "fengshen_attack_6x1.png", "cols": 6, "rows": 1},
        "actions": {"file": "fengshen_actions_6x2.png", "cols": 6, "rows": 2},
    },
    "animations": {
        "stand": {"sheet": "turnaround_4x1", "frames": 4, "fps": 4, "loop": True},
        "walk": {"sheet": "walk", "frames": 6, "fps": 8, "loop": True},
        "attack": {"sheet": "attack", "frames": 6, "fps": 10, "loop": False},
    },
    "facing": "top-down 3/4 view, character faces down/left/up/right",
    "notes": "pixelmon painted front and back separately; the right-side view is mirrored for the left so the pair shares one armour design. Front/side/back are the same design family, not pixel-identical.",
}
with open(os.path.join(OUT, "fengshen_pixelmon_atlas.json"), "w", encoding="utf-8") as fh:
    json.dump(atlas, fh, ensure_ascii=False, indent=2)

print("ok")
for n in sorted(os.listdir(OUT)):
    if n.startswith("fengshen"):
        print(n, os.path.getsize(os.path.join(OUT, n)))
