"""像素质量门：把像素画教材里的硬规则变成可判定的指标。

对应来源：
- Tofu《So you want to learn pixel art?》：最近邻放大、不许 mixel（非整数倍缩放）
- 《Pixel Logic》：pixel-perfect 线条、统一描边、剪影可读
- 通用检查：真实 alpha、封闭空洞（漏填）、按画布大小控色数

只依赖 Pillow + numpy，不引入新包。用法：

    import quality
    q = quality.check(im, palette_key="endesga32")
    print(q["warnings"])

`check()` 返回的字段可以直接塞进接口响应，也可以给工作台画“质量门”卡片。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

import pipeline

# 描边色不参与调色板校验：它常常是调色板之外的单色
OUTLINE_SLACK = 10.0


def palette_rgb(key=None):
    """按 palettes.json 的 key 取调色板；未知或空则返回 None。"""
    if not key:
        return None
    item = pipeline.load_palettes().get(key)
    if not item:
        return None
    vals = item["colors"]
    rgb = []
    for c in vals:
        if isinstance(c, str):
            h = c.lstrip("#")
            rgb.append([int(h[i:i + 2], 16) for i in (0, 2, 4)])
        else:
            rgb.append(list(c)[:3])
    return np.array(rgb, dtype=np.int32).reshape(-1, 3)


def _downscale_if_upscaled(a):
    """返回 (a1x, scale)。逐级试除，能整除且最近邻还原一致才算整数倍放大。"""
    h, w = a.shape[:2]
    for s in (16, 8, 6, 4, 3, 2):
        if h % s or w % s:
            continue
        small = a[::s, ::s]
        if np.array_equal(small.repeat(s, 0).repeat(s, 1), a):
            return small, s
    return a, 1


def _isolated_count(solid, rgb):
    """4 邻域内没有同色像素的不透明像素数量。"""
    same = np.zeros_like(solid)
    same[:-1, :] |= np.all(rgb[:-1, :] == rgb[1:, :], axis=2)
    same[1:, :] |= np.all(rgb[1:, :] == rgb[:-1, :], axis=2)
    same[:, :-1] |= np.all(rgb[:, :-1] == rgb[:, 1:], axis=2)
    same[:, 1:] |= np.all(rgb[:, 1:] == rgb[:, :-1], axis=2)
    return int((solid & ~same).sum())


def _outline_ratio(solid, rgb):
    """边界像素里比内侧更暗（亮度低 8 以上）的比例：描边覆盖度。"""
    h, w = solid.shape
    if not solid.any() or h < 3 or w < 3:
        return 0.0
    lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    inner = np.ones_like(solid)
    inner[1:, :] &= solid[:-1, :]
    inner[:-1, :] &= solid[1:, :]
    inner[:, 1:] &= solid[:, :-1]
    inner[:, :-1] &= solid[:, 1:]
    boundary = solid & ~inner
    ys, xs = np.nonzero(boundary)
    dark = total = 0
    for y, x in zip(ys, xs):
        best = None
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and solid[ny, nx]:
                best = lum[ny, nx] if best is None else max(best, lum[ny, nx])
        if best is None:
            continue
        total += 1
        if lum[y, x] <= best - 8:
            dark += 1
    return round(dark / max(1, total) * 100, 1)


def _holes(solid):
    """被不透明像素完全围住的透明区域（漏填）；从画布四边洪泛，填不到的就是洞。"""
    h, w = solid.shape
    if solid.all() or not solid.any():
        return 0
    seen = np.zeros_like(solid)
    stack = []
    for x in range(w):
        for y in (0, h - 1):
            if not solid[y, x] and not seen[y, x]:
                seen[y, x] = True
                stack.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not solid[y, x] and not seen[y, x]:
                seen[y, x] = True
                stack.append((y, x))
    while stack:
        y, x = stack.pop()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and not solid[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                stack.append((ny, nx))
    return int((~solid & ~seen).sum())


def _color_budget(long_side):
    if long_side <= 16:
        return 12
    if long_side <= 32:
        return 16
    if long_side <= 64:
        return 24
    return 32


def _max_run(flags):
    """一维布尔数组里最长连续 True 的长度。"""
    best = cur = 0
    for v in flags:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def _edge_touch(solid):
    """上/左/右有 ≥2px 连续不透明才算被裁切（单像素多半是杂点或发丝）。"""
    if not solid.any():
        return False
    for side in (solid[0, :], solid[:, 0], solid[:, -1]):
        if _max_run(side) >= 2:
            return True
    return False


def check(im, palette_key=None, palette=None):
    """跑一遍质量门。im: PIL.Image；palette_key: palettes.json 里的 key。

    返回 dict：尺寸 / 网格倍率 / 用色 / 越界 / 半透明 / 孤立像素 / 描边覆盖 /
    剪影空洞 / 边缘裁切 / 用色预算，外加中文 warnings。
    """
    a = np.array(im.convert("RGBA"))
    original_size = [im.width, im.height]
    a, scale = _downscale_if_upscaled(a)
    h, w = a.shape[:2]

    alpha = a[:, :, 3]
    solid = alpha > 0
    rgb = a[:, :, :3].astype(np.int32)
    colors = np.unique(rgb[solid].reshape(-1, 3), axis=0) if solid.any() else np.zeros((0, 3), int)

    pal = palette if palette is not None else palette_rgb(palette_key)
    off = 0
    if pal is not None and len(colors):
        d = np.sqrt(((colors[:, None, :] - pal[None, :, :]) ** 2).sum(2))
        off = int((d.min(1) > OUTLINE_SLACK).sum())

    semi = int(((alpha > 0) & (alpha < 255)).sum())
    iso = _isolated_count(solid, rgb) if solid.any() else 0
    iso_pct = round(iso / max(1, int(solid.sum())) * 100, 1)
    outline = _outline_ratio(solid, rgb) if solid.any() else 0.0
    holes = _holes(solid)
    holes_pct = round(holes / max(1, h * w) * 100, 1)
    edge = _edge_touch(solid)
    budget = _color_budget(max(h, w))

    warns = []
    if scale > 1:
        warns.append("存成了 %d× 放大图，入库要 1×" % scale)
    if semi:
        warns.append("有 %d 个半透明像素，真像素应为二值 alpha" % semi)
    if off:
        warns.append("有 %d 个颜色在所选调色板之外" % off)
    if not outline:
        pass
    elif outline < 40:
        warns.append("描边覆盖只有 %.0f%%，轮廓会糊" % outline)
    if holes_pct > 5:
        warns.append("剪影内有 %dpx 封闭空洞（占画布 %.1f%%）" % (holes, holes_pct))
    if edge:
        warns.append("主体贴上/左/右边缘，可能被裁切")
    if len(colors) > budget:
        warns.append("用色 %d 超出 %dpx 画布预算 %d" % (len(colors), max(h, w), budget))
    if iso_pct > 20:
        warns.append("孤立像素占 %.0f%%，噪点偏多" % iso_pct)

    return {
        "ok": not warns,
        "size": original_size,
        "grid": scale,
        "colors": int(len(colors)),
        "color_budget": budget,
        "off_palette": off,
        "semi_alpha": semi,
        "alpha_coverage": round(float(solid.mean()) * 100, 1) if solid.size else 0.0,
        "isolated_pct": iso_pct,
        "outline_ratio": outline,
        "holes_px": holes,
        "holes_pct": holes_pct,
        "edge_touch": edge,
        "palette": palette_key,
        "warnings": warns,
    }


def check_stack(folder, palette_key=None):
    """切片序列的质量门：和单图口径分开，别混用。

    单图那套「孤立像素 / 描边覆盖」在切片上会全场误报；
    这里只查层数、等尺寸、越界色、半透明、悬空、轴心漂移、边缘裁切。
    """
    import json
    import os

    from PIL import Image

    meta = {}
    try:
        with open(os.path.join(folder, "stack.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        pass

    files = meta.get("files") or []
    if not files:
        files = sorted(n for n in os.listdir(folder) if n.startswith("layer_") and n.endswith(".png"))

    layers = []
    for n in files:
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            layers.append(np.array(Image.open(p).convert("RGBA")))
    if not layers:
        return {"ok": False, "mode": "stack", "layers": 0,
                "warnings": ["没有可读的切片"]}

    sizes = {(a.shape[1], a.shape[0]) for a in layers}
    cell = layers[0].shape[1]

    areas, centers = [], []
    semi = 0
    edge = False
    colors = set()
    for a in layers:
        alpha = a[:, :, 3]
        solid = alpha > 0
        semi += int(((alpha > 0) & (alpha < 255)).sum())
        if solid.any():
            ys, xs = np.where(solid)
            areas.append(int(solid.sum()))
            centers.append((float(xs.min() + xs.max()) / 2.0, float(ys.min() + ys.max()) / 2.0))
            colors.update(map(tuple, np.unique(a[:, :, :3][solid], axis=0).tolist()))
        else:
            areas.append(0)
            centers.append((None, None))
        if _edge_touch(solid):
            edge = True

    # 悬空：上层明显比下层宽（顶部 1/4 算屋檐，不判）
    overhang = 0
    limit = max(1, int(len(areas) * 0.75))
    for i in range(1, limit):
        prev, cur = areas[i - 1], areas[i]
        if prev >= 8 and cur > prev * 1.5:
            overhang += 1

    xs = [c[0] for c in centers if c[0] is not None]
    drift = round(max(xs) - min(xs), 1) if xs else 0.0

    pal_key = palette_key or meta.get("palette")
    pal = palette_rgb(pal_key)
    off = 0
    if pal is not None and colors:
        arr = np.array(list(colors), dtype=np.int32)
        d = np.sqrt(((arr[:, None, :] - pal[None, :, :]) ** 2).sum(2))
        off = int((d.min(1) > OUTLINE_SLACK).sum())

    budget = 24 if cell <= 64 else 32
    warns = []
    if len(sizes) > 1:
        warns.append("切片尺寸不一致：%s" % sorted(sizes))
    if not 6 <= len(layers) <= 96:
        warns.append("层数 %d 不在 6–96 的合理区间" % len(layers))
    if len(layers) > 64:
        warns.append("层数 %d 超过 64，切片体积与烘焙时间都会明显变大" % len(layers))
    if semi:
        warns.append("有 %d 个半透明像素，切片必须二值 alpha" % semi)
    if off:
        warns.append("有 %d 个颜色不在调色板 %s 内" % (off, pal_key))
    if len(colors) > budget:
        warns.append("用色 %d 超出 %dpx 切片预算 %d" % (len(colors), cell, budget))
    if overhang:
        warns.append("有 %d 层明显悬空（上层比下层宽 50%% 以上）" % overhang)
    if drift > cell * 0.35:
        warns.append("轮廓重心横向偏移 %.1fpx（%dpx 画布的 %.0f%%），检查是否整体跑偏"
                     % (drift, cell, drift / max(1, cell) * 100))
    if edge:
        warns.append("主体贴上/左/右边缘，可能被裁切")

    return {
        "ok": not warns,
        "mode": "stack",
        "layers": len(layers),
        "cell": [cell, layers[0].shape[0]],
        "size_consistent": len(sizes) == 1,
        "colors": len(colors),
        "color_budget": budget,
        "off_palette": off,
        "semi_alpha": semi,
        "overhang": overhang,
        "pivot_drift": drift,
        "edge_touch": edge,
        "palette": pal_key,
        "warnings": warns,
    }


def despeckle(im, max_island=1):
    """去掉孤立杂点：复用 pipeline.clean_speckles（书中 no stray pixels 的直接实现）。"""
    return pipeline.clean_speckles(im.convert("RGBA"), int(max_island))
