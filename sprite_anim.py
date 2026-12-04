"""四向 + 动作帧装配：把 pixelmon 的 turnaround / 每方向动作条拼成引擎可直接用的图集。

pixelmon 的输出约定（--directions 4）：
  NAME_turnaround.png        4 帧：s / e / n / w（正 / 右 / 背 / 左）
  NAME_<move>_s.png          每个方向一条动作帧，s/e/n/w
本模块把 s/e/n 保留、w 换成 e 的镜像（pixelmon 的 w 经常仍朝右），
再按 down / left / up / right 的行序拼成 4 行动作表。
"""
import json
import os
import zipfile
from PIL import Image, ImageDraw, ImageFont

DIRS = ["s", "e", "n", "w"]
ROWS = ["down", "left", "up", "right"]
FPS = {"walk": 8, "run": 10, "idle": 6, "attack": 10, "hurt": 8, "death": 8, "jump": 10}


def _strip(path, size):
    im = Image.open(path).convert("RGBA")
    n = max(1, im.width // size)
    return [im.crop((i * size, 0, (i + 1) * size, size)) for i in range(n)]


def _row(frames):
    w = Image.new("RGBA", (len(frames) * frames[0].width, frames[0].height), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        w.paste(f, (i * f.width, 0), f)
    return w


def _rows(rows):
    w = max(r.width for r in rows)
    h = sum(r.height for r in rows)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    y = 0
    for r in rows:
        out.paste(r, (0, y), r)
        y += r.height
    return out


def assemble(workdir, size, moves, name="sprite_anim"):
    """workdir: pixelmon --output-to 目录；返回图集文件字典。"""
    size = int(size)
    files = {}
    for fn in os.listdir(workdir):
        if fn.lower().endswith(".png"):
            files[fn] = os.path.join(workdir, fn)

    turn_file = next((p for fn, p in files.items() if fn.endswith("_turnaround.png")), None)
    if not turn_file:
        raise RuntimeError("pixelmon 没有产出 turnaround（四向）图")
    turn = _strip(turn_file, size)
    if len(turn) < 4:
        raise RuntimeError("turnaround 少于 4 帧，无法拼四向")
    front, right, back = turn[0], turn[1], turn[2]
    left = right.transpose(Image.FLIP_LEFT_RIGHT)
    ordered = [front, left, back, right]

    turn4 = _row(ordered)
    turn4.save(os.path.join(workdir, "turnaround_4x1.png"))
    turn22 = Image.new("RGBA", (2 * size, 2 * size), (0, 0, 0, 0))
    for i, f in enumerate(ordered):
        turn22.paste(f, ((i % 2) * size, (i // 2) * size), f)
    turn22.save(os.path.join(workdir, "turnaround_2x2.png"))

    made = {"turnaround_4x1": "turnaround_4x1.png", "turnaround_2x2": "turnaround_2x2.png"}
    sheets = {}
    for mv in moves:
        dir_frames = {}
        for d in DIRS:
            p = next((v for fn, v in files.items() if fn.endswith(f"_{mv}_{d}.png")), None)
            if p:
                dir_frames[d] = _strip(p, size)
        if not dir_frames:
            continue
        n = max(len(v) for v in dir_frames.values())
        # 左向：优先用 e 的镜像，保证两侧甲片/武器一致
        if "e" in dir_frames:
            dir_frames["w"] = [f.transpose(Image.FLIP_LEFT_RIGHT) for f in dir_frames["e"]]
        rows = []
        for d in DIRS:
            fr = dir_frames.get(d) or dir_frames.get("e") or dir_frames.get("s")
            if len(fr) < n:
                fr = fr + [fr[-1]] * (n - len(fr))
            rows.append(_row(fr[:n]))
        sheet = _rows(rows)
        fn = f"{mv}_{n}x4.png"
        sheet.save(os.path.join(workdir, fn))
        made[mv] = fn
        sheets[mv] = {"file": fn, "cols": n, "rows": 4, "frames": n,
                      "fps": FPS.get(mv, 8), "loop": mv not in ("attack", "hurt", "death")}

    # 一张总览板：四向 + 每个动作第一行的前 6 帧
    board_w = max(800, 80 + max(4, max([s["cols"] for s in sheets.values()] or [4])) * size)
    board_h = 30 + size + 24 + (len(sheets) * (size + 46)) + 16
    board = Image.new("RGBA", (board_w, board_h), (24, 24, 28, 255))
    draw = ImageDraw.Draw(board)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 15)
    except Exception:
        font = ImageFont.load_default()
    draw.text((14, 8), "四向：下 / 左 / 上 / 右", font=font, fill=(235, 220, 190, 255))
    for i, f in enumerate(ordered):
        x = 80 + i * size
        board.paste(f, (x, 28), f)
        draw.text((x + size // 2 - 8, 28 + size + 2), ["下", "左", "上", "右"][i], font=font, fill=(235, 220, 190, 255))
    y = 28 + size + 30
    for mv, meta in sheets.items():
        draw.text((14, y), f"{mv} · {meta['frames']} 帧 × 4 向", font=font, fill=(235, 220, 190, 255))
        row = Image.open(os.path.join(workdir, meta["file"])).convert("RGBA").crop((0, 0, meta["cols"] * size, size))
        board.paste(row, (80, y + 20), row)
        y += size + 46
    board.save(os.path.join(workdir, "sheet_board.png"))

    atlas = {
        "name": name,
        "cell": [size, size],
        "directions": {"down": 0, "left": 1, "up": 2, "right": 3},
        "sheets": {"turnaround_4x1": {"file": "turnaround_4x1.png", "cols": 4, "rows": 1},
                   "turnaround_2x2": {"file": "turnaround_2x2.png", "cols": 2, "rows": 2}},
        "animations": {},
        "notes": "left 行由 e 行镜像；四向由 pixelmon 分别重绘，属于同一设计家族而非逐像素一致。",
    }
    for mv, meta in sheets.items():
        atlas["sheets"][mv] = {"file": meta["file"], "cols": meta["cols"], "rows": meta["rows"]}
        atlas["animations"][mv] = {"sheet": mv, "frames": meta["frames"], "fps": meta["fps"],
                                   "loop": meta["loop"], "row_directions": ROWS}
    atlas_path = os.path.join(workdir, "atlas.json")
    with open(atlas_path, "w", encoding="utf-8") as fh:
        json.dump(atlas, fh, ensure_ascii=False, indent=2)

    pack = os.path.join(workdir, f"{name}_sheets.zip")
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(workdir)):
            if fn.lower().endswith((".png", ".json")) and not fn.startswith("_"):
                z.write(os.path.join(workdir, fn), fn)

    return {"dir": workdir, "turnaround": os.path.join(workdir, "turnaround_4x1.png"),
            "board": os.path.join(workdir, "sheet_board.png"),
            "sheets": {k: os.path.join(workdir, v["file"]) for k, v in sheets.items()},
            "atlas": atlas_path, "pack": pack, "meta": sheets}


def assemble_side(workdir, size, moves, name="sprite_anim"):
    """侧视单方向图集：每个动作 1 行，atlas 只有 right。左向由游戏水平翻转。"""
    size = int(size)
    files = {}
    for fn in os.listdir(workdir):
        if fn.lower().endswith(".png"):
            files[fn] = os.path.join(workdir, fn)

    sheets = {}
    for mv in moves:
        p = next((v for fn, v in files.items()
                  if fn.endswith(f"_{mv}.png") and not fn.endswith("_ref.png")), None)
        if not p:
            p = next((v for fn, v in files.items()
                      if fn.endswith(f"_{mv}_e.png") and not fn.endswith("_ref.png")), None)
        if not p:
            raise RuntimeError("缺少 %s 的动作条：%s" % (mv, workdir))
        fr = _strip(p, size)
        if not fr:
            raise RuntimeError("%s 动作条为空" % mv)
        row = _row(fr)
        fn = f"{mv}_{len(fr)}x1.png"
        row.save(os.path.join(workdir, fn))
        sheets[mv] = {"file": fn, "cols": len(fr), "rows": 1, "frames": len(fr),
                      "fps": FPS.get(mv, 10), "loop": mv not in ("attack", "hurt", "death", "revive")}

    board_w = max(900, 120 + max([v["cols"] for v in sheets.values()] or [4]) * size)
    board_h = 54 + len(sheets) * (size + 42)
    board = Image.new("RGBA", (board_w, board_h), (24, 24, 28, 255))
    draw = ImageDraw.Draw(board)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 15)
    except Exception:
        font = ImageFont.load_default()
    draw.text((16, 12), "小卡 v4 · 侧视单方向（朝右）", font=font, fill=(235, 220, 190, 255))
    y = 46
    for mv, meta in sheets.items():
        draw.text((16, y), f"{mv} · {meta['frames']} 帧 · 右向", font=font, fill=(235, 220, 190, 255))
        row = Image.open(os.path.join(workdir, meta["file"])).convert("RGBA")
        board.paste(row, (120, y + 20), row)
        y += size + 42
    board.save(os.path.join(workdir, "sheet_board.png"))

    atlas = {
        "name": name,
        "cell": [size, size],
        "directions": {"right": 0},
        "sheets": {},
        "animations": {},
        "notes": "side view, one direction (right). left run is mirrored at runtime; no turnaround sheet.",
    }
    for mv, meta in sheets.items():
        atlas["sheets"][mv] = {"file": meta["file"], "cols": meta["cols"], "rows": 1}
        atlas["animations"][mv] = {"sheet": mv, "frames": meta["frames"], "fps": meta["fps"],
                                   "loop": meta["loop"], "row_directions": ["right"]}
    atlas_path = os.path.join(workdir, "atlas.json")
    with open(atlas_path, "w", encoding="utf-8") as fh:
        json.dump(atlas, fh, ensure_ascii=False, indent=2)

    pack = os.path.join(workdir, f"{name}_sheets.zip")
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(workdir)):
            if fn.lower().endswith((".png", ".json")) and not fn.startswith("_"):
                z.write(os.path.join(workdir, fn), fn)

    return {"dir": workdir, "board": os.path.join(workdir, "sheet_board.png"),
            "sheets": {k: os.path.join(workdir, v["file"]) for k, v in sheets.items()},
            "atlas": atlas_path, "pack": pack, "meta": sheets}
