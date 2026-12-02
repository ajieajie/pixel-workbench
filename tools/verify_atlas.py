"""校验精灵表与导出 JSON 是否自洽。

用法：
    python tools/verify_atlas.py assets/sheet/hero.png
    python tools/verify_atlas.py assets/sheet/hero.png --aseprite assets/sheet/hero.aseprite.json

检查项：
- atlas meta.size 与 PNG 实际尺寸一致
- 每个 frame 矩形不越界；帧数 = meta.count
- Aseprite JSON：帧数与 atlas 一致、矩形不越界、sourceSize 与 frame 宽高一致、
  meta.size 与 PNG 一致、duration >= 10、frameTags 区间合法
退出码：0 全部通过；1 有问题。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from PIL import Image


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def check_atlas(img_w, img_h, atlas):
    errors, notes = [], []
    meta = atlas.get("meta") or {}
    size = meta.get("size") or {}
    if (size.get("w"), size.get("h")) != (img_w, img_h):
        errors.append("atlas meta.size=%sx%s，PNG 实际 %sx%s" % (size.get("w"), size.get("h"), img_w, img_h))
    frames = atlas.get("frames") or []
    if meta.get("count") not in (None, len(frames)):
        errors.append("meta.count=%s 与 frames 数量 %d 不一致" % (meta.get("count"), len(frames)))
    for fr in frames:
        x, y, w, h = fr.get("x", 0), fr.get("y", 0), fr.get("w", 0), fr.get("h", 0)
        if w <= 0 or h <= 0:
            errors.append("帧 %s 宽高非法 %sx%s" % (fr.get("index"), w, h))
        elif x < 0 or y < 0 or x + w > img_w or y + h > img_h:
            errors.append("帧 %s 越界 (%s,%s,%s,%s)" % (fr.get("index"), x, y, w, h))
    notes.append("atlas: %d 帧, cell %sx%s" % (len(frames), meta.get("cell", {}).get("w"), meta.get("cell", {}).get("h")))
    return errors, notes


def check_aseprite(img_w, img_h, data, atlas_frames):
    errors, notes = [], []
    frames = data.get("frames") or {}
    meta = data.get("meta") or {}
    size = meta.get("size") or {}
    if (size.get("w"), size.get("h")) != (img_w, img_h):
        errors.append("aseprite meta.size=%sx%s，PNG 实际 %sx%s" % (size.get("w"), size.get("h"), img_w, img_h))
    if len(frames) != len(atlas_frames):
        errors.append("aseprite 帧数 %d 与 atlas %d 不一致" % (len(frames), len(atlas_frames)))
    for name, fr in frames.items():
        r = fr.get("frame") or {}
        x, y, w, h = r.get("x", 0), r.get("y", 0), r.get("w", 0), r.get("h", 0)
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > img_w or y + h > img_h:
            errors.append("%s 矩形越界或非法 (%s,%s,%s,%s)" % (name, x, y, w, h))
        ss = fr.get("sourceSize") or {}
        if (ss.get("w"), ss.get("h")) != (w, h):
            errors.append("%s sourceSize 与 frame 宽高不一致" % name)
        if int(fr.get("duration", 0)) < 10:
            errors.append("%s duration < 10ms" % name)
    for tag in meta.get("frameTags") or []:
        if tag.get("from", 0) < 0 or tag.get("to", 0) >= len(frames) or tag.get("from", 0) > tag.get("to", 0):
            errors.append("frameTags %s 区间非法" % tag.get("name"))
    notes.append("aseprite: %d 帧, %d 个标签" % (len(frames), len(meta.get("frameTags") or [])))
    return errors, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", help="精灵表 PNG 路径")
    ap.add_argument("--atlas", help="atlas JSON 路径（默认同名 .json）")
    ap.add_argument("--aseprite", help="Aseprite JSON 路径（默认同名 .aseprite.json，存在才校验）")
    args = ap.parse_args()

    if not os.path.isfile(args.image):
        print("FAIL 找不到图片:", args.image)
        return 1
    stem = os.path.splitext(args.image)[0]
    atlas_path = args.atlas or (stem + ".json")
    ase_path = args.aseprite if args.aseprite is not None else (stem + ".aseprite.json")
    if not os.path.isfile(atlas_path):
        print("FAIL 找不到 atlas:", atlas_path)
        return 1

    with Image.open(args.image) as im:
        img_w, img_h = im.size
    atlas = load_json(atlas_path)
    errors, notes = check_atlas(img_w, img_h, atlas)
    if os.path.isfile(ase_path):
        data = load_json(ase_path)
        errs, more = check_aseprite(img_w, img_h, data, atlas.get("frames") or [])
        errors += errs
        notes += more
    else:
        notes.append("aseprite: 未找到 %s（跳过）" % os.path.basename(ase_path))

    for n in notes:
        print("  ·", n)
    if errors:
        for e in errors:
            print("FAIL", e)
        return 1
    print("PASS", os.path.basename(args.image), "atlas 与导出 JSON 自洽")
    return 0


if __name__ == "__main__":
    sys.exit(main())
