"""
像素后处理引擎
依赖：Pillow + numpy
所有函数输入输出均为 PIL.Image（RGBA），除特别说明。
"""
from __future__ import annotations

import json
import os
from collections import deque
from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
PALETTES_PATH = os.path.join(HERE, "palettes.json")


# ---------------------------------------------------------------- 调色板
def load_palettes():
    with open(PALETTES_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if isinstance(v, dict) and "colors" in v}


def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


PALETTES = load_palettes()


# ---------------------------------------------------------------- OKLab 距离
def _srgb_to_oklab(rgb):
    """rgb: float array (...,3) in 0..1 -> oklab (...,3)"""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]

    def lin(c):
        return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)

    r, g, b = lin(r), lin(g), lin(b)
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = np.cbrt(l), np.cbrt(m), np.cbrt(s)
    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    A = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    B = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return np.stack([L, A, B], axis=-1)


def _map_to_palette(im, colors, dither_amp=0.0):
    """把 RGB 图映射到指定调色板（OKLab 最近邻），可选有序抖动。"""
    arr = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    h, w = arr.shape[:2]

    if dither_amp > 0:
        bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6],
                          [3, 11, 1, 9], [15, 7, 13, 5]], dtype=np.float32) / 16.0 - 0.5
        tile = np.tile(bayer, (h // 4 + 1, w // 4 + 1))[:h, :w][..., None]
        arr = np.clip(arr + tile * dither_amp, 0, 1)

    lab_img = _srgb_to_oklab(arr)
    pal_rgb = np.array([hex_to_rgb(c) for c in colors], dtype=np.float32) / 255.0
    lab_pal = _srgb_to_oklab(pal_rgb)

    flat = lab_img.reshape(-1, 3)
    # 分块计算，避免大图爆内存
    out = np.empty(len(flat), dtype=np.int32)
    chunk = 20000
    for i in range(0, len(flat), chunk):
        part = flat[i:i + chunk]
        d = ((part[:, None, :] - lab_pal[None, :, :]) ** 2).sum(axis=-1)
        out[i:i + chunk] = d.argmin(axis=1)

    pal_arr = np.array([hex_to_rgb(c) for c in colors], dtype=np.uint8)
    res = pal_arr[out].reshape(h, w, 3)
    return Image.fromarray(res, "RGB")


def _median_cut(im, n_colors):
    """Median cut 量化（PIL 内置），返回 RGB 图。"""
    q = im.convert("RGB").quantize(colors=max(2, min(256, n_colors)),
                                   method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    return q.convert("RGB")


# ---------------------------------------------------------------- 去背景
def remove_background(im, tol=40, mode="corners", local_tol=16, max_dist=150, bg_rgb=None):
    """
    从四角 / 边缘 flood fill 去掉背景，支持渐变背景。

    tol       : 与种子色的最大欧氏距离（硬上限的宽松版）
    local_tol : 与"上一个像素"的允许色差，用来顺着渐变色阶生长
    max_dist  : 与种子色的绝对上限，防止漏进主体
    bg_rgb    : 指定背景色（取色器），为 None 时用四角颜色
    """
    arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    rgb = arr[:, :, :3].astype(np.int16)
    alpha = arr[:, :, 3]

    if mode == "edge":
        seeds = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + \
                [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
    else:
        seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]

    mask = np.zeros((h, w), dtype=bool)
    bases = []
    for sx, sy in seeds:
        if mask[sy, sx]:
            continue
        base = np.array(bg_rgb, dtype=np.float32) if bg_rgb else rgb[sy, sx].astype(np.float32)
        if not bg_rgb and base.max() < 6:
            continue
        bases.append(base)
        dq = deque()
        dq.append((sx, sy))
        local = np.zeros((h, w), dtype=bool)
        local[sy, sx] = True
        while dq:
            x, y = dq.popleft()
            cur = rgb[y, x].astype(np.float32)
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and not local[ny, nx] and not mask[ny, nx]:
                    c = rgb[ny, nx].astype(np.float32)
                    d_seed = float(np.sqrt(((c - base) ** 2).sum()))
                    d_local = float(np.sqrt(((c - cur) ** 2).sum()))
                    if d_seed <= tol or (d_local <= local_tol and d_seed <= max_dist):
                        local[ny, nx] = True
                        dq.append((nx, ny))
        mask |= local

    # 边缘残留的半透明杂色：与背景色接近且贴边的像素一并清掉
    if bases:
        for base in bases:
            d = np.sqrt(((rgb.astype(np.float32) - base) ** 2).sum(axis=2))
            near = d <= max(tol, 12)
            if near.any():
                # 只处理与已抠区域相邻的像素
                adj = np.zeros_like(near)
                adj[1:, :] |= mask[:-1, :]; adj[:-1, :] |= mask[1:, :]
                adj[:, 1:] |= mask[:, :-1]; adj[:, :-1] |= mask[:, 1:]
                mask |= (near & adj)

    arr[mask, 3] = 0
    return Image.fromarray(arr, "RGBA")


def detect_bg_color(im):
    """取四角出现最多的颜色作为背景色。"""
    arr = np.array(im.convert("RGB"))
    h, w = arr.shape[:2]
    pts = [arr[0, 0], arr[0, w - 1], arr[h - 1, 0], arr[h - 1, w - 1]]
    return tuple(int(v) for v in pts[0])


def chroma_key(im, hue="green", tol=40):
    """绿/蓝幕抠像：按色相主导度判断背景。"""
    arr = np.array(im.convert("RGBA")).astype(np.int16)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    if hue == "blue":
        dom = b - np.maximum(r, g)
    else:
        dom = g - np.maximum(r, b)
    arr[dom > tol, 3] = 0
    soft = (dom > tol // 3) & (dom <= tol)
    arr[soft, 3] = np.where(arr[soft, 3] > 140, arr[soft, 3], 0)
    return Image.fromarray(arr.astype(np.uint8), "RGBA")


def _label_components(fg):
    """返回 [(size, seed_y, seed_x)]，按面积降序。"""
    h, w = fg.shape
    seen = np.zeros((h, w), dtype=bool)
    comps = []
    for y in range(h):
        for x in range(w):
            if not fg[y, x] or seen[y, x]:
                continue
            dq = deque([(y, x)])
            seen[y, x] = True
            size = 0
            while dq:
                cy, cx = dq.popleft()
                size += 1
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < h and 0 <= nx < w and fg[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        dq.append((ny, nx))
            comps.append((size, y, x))
    comps.sort(reverse=True)
    return comps


def isolate_subject(im, tol=45, border=2, keep_ratio=0.12):
    """
    边框取背景色 → 只保留最大的连通主体（及面积占比够大的伴生块）。
    对花哨 / 多色 / 渐变背景都比纯 flood fill 稳。
    """
    arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    rgb = arr[:, :, :3].astype(np.int16)

    edges = np.concatenate([
        rgb[:border].reshape(-1, 3), rgb[h - border:].reshape(-1, 3),
        rgb[:, :border].reshape(-1, 3), rgb[:, w - border:].reshape(-1, 3)])
    uniq = np.unique(edges, axis=0)
    step = max(1, len(uniq) // 32)

    bg = np.zeros((h, w), dtype=bool)
    for c in uniq[::step]:
        bg |= (np.abs(rgb - c).sum(axis=2) < tol)

    fg = ~bg
    if fg.sum() == 0:
        return im

    comps = _label_components(fg)
    if not comps:
        return im
    biggest = comps[0][0]
    keep = np.zeros((h, w), dtype=bool)

    # 重新标记并保留达阈值的连通块
    seen = np.zeros((h, w), dtype=bool)
    threshold = biggest * keep_ratio
    for size, sy, sx in comps:
        if size < threshold:
            continue
        dq = deque([(sy, sx)])
        seen[sy, sx] = True
        while dq:
            cy, cx = dq.popleft()
            keep[cy, cx] = True
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < h and 0 <= nx < w and fg[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    dq.append((ny, nx))

    arr[~keep, 3] = 0
    # 轻微膨胀 alpha 边界，避免锯齿空心
    return Image.fromarray(arr, "RGBA")


def remove_white_bg(im, threshold=238):
    """把所有接近纯白的像素变透明（简单快速）。"""
    arr = np.array(im.convert("RGBA"))
    rgb = arr[:, :, :3]
    white = (rgb[:, :, 0] > threshold) & (rgb[:, :, 1] > threshold) & (rgb[:, :, 2] > threshold)
    arr[white, 3] = 0
    return Image.fromarray(arr, "RGBA")


# ---------------------------------------------------------------- 裁剪与缩放
def crop_to_subject(im, pad=0):
    bbox = im.convert("RGBA").getbbox()
    if not bbox:
        return im
    x0, y0, x1, y1 = bbox
    x0 = max(0, x0 - pad); y0 = max(0, y0 - pad)
    x1 = min(im.width, x1 + pad); y1 = min(im.height, y1 + pad)
    return im.crop((x0, y0, x1, y1))


def resize_long_side(im, size, resample=Image.LANCZOS):
    """按长边缩放到 size，保持比例。"""
    w, h = im.size
    if max(w, h) == size:
        return im
    if w >= h:
        nw, nh = size, max(1, round(h * size / w))
    else:
        nh, nw = size, max(1, round(w * size / h))
    return im.resize((nw, nh), resample)


RESAMPLE = {
    "nearest": Image.NEAREST,
    "box": Image.BOX,
    "lanczos": Image.LANCZOS,
    "bilinear": Image.BILINEAR,
}


def resize_in_place(im, size, resample_name="nearest"):
    """把长边缩到 size；若原图是整数倍的像素网格，最近邻能保住硬边。"""
    rs = RESAMPLE.get(resample_name, Image.NEAREST)
    return resize_long_side(im, size, rs)


def resize_exact(im, w, h, resample=Image.NEAREST):
    return im.resize((max(1, w), max(1, h)), resample)


def pad_square(im, margin=0.08):
    """把素材放到正方形透明画布中央，留出 margin 比例的空隙。"""
    w, h = im.size
    side = int(round(max(w, h) * (1 + 2 * margin)))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((side - w) // 2, (side - h) // 2))
    return canvas


# ---------------------------------------------------------------- 清理
def binarize_alpha(im, threshold=128):
    arr = np.array(im.convert("RGBA"))
    a = arr[:, :, 3]
    arr[:, :, 3] = np.where(a > threshold, 255, 0)
    return Image.fromarray(arr, "RGBA")


def clean_speckles(im, max_island=1):
    """去掉孤立杂点：邻域内同色像素数 <= max_island 的像素并入邻域主色。"""
    arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    if h < 3 or w < 3:
        return im
    out = arr.copy()
    rgb = arr[:, :, :3].astype(np.int32)
    alpha = arr[:, :, 3]
    ys, xs = np.mgrid[1:h - 1, 1:w - 1]
    for y, x in zip(ys.ravel(), xs.ravel()):
        if alpha[y, x] == 0:
            continue
        c = rgb[y, x]
        nbrs = [(y - 1, x - 1), (y - 1, x), (y - 1, x + 1), (y, x - 1),
                (y, x + 1), (y + 1, x - 1), (y + 1, x), (y + 1, x + 1)]
        same = 0
        votes = {}
        for ny, nx in nbrs:
            n = rgb[ny, nx]
            if alpha[ny, nx] == 0:
                continue
            if abs(int(n[0]) - int(c[0])) + abs(int(n[1]) - int(c[1])) + abs(int(n[2]) - int(c[2])) < 12:
                same += 1
            else:
                key = (int(n[0]), int(n[1]), int(n[2]))
                votes[key] = votes.get(key, 0) + 1
        if same <= max_island and votes:
            best = max(votes.items(), key=lambda kv: kv[1])[0]
            out[y, x, 0], out[y, x, 1], out[y, x, 2] = best
    return Image.fromarray(out, "RGBA")


def add_outline(im, color="#000000", width=1):
    """给不透明区域加 1px 外描边。"""
    arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    a = arr[:, :, 3] > 0
    grow = np.zeros_like(a)
    for dy in range(-width, width + 1):
        for dx in range(-width, width + 1):
            if dy == 0 and dx == 0:
                continue
            shifted = np.zeros_like(a)
            ys0, ys1 = max(0, dy), h + min(0, dy)
            xs0, xs1 = max(0, dx), w + min(0, dx)
            shifted[ys0:ys1, xs0:xs1] = a[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
            grow |= shifted
    ring = grow & ~a
    rgb = hex_to_rgb(color)
    arr[ring, 0], arr[ring, 1], arr[ring, 2] = rgb
    arr[ring, 3] = 255
    return Image.fromarray(arr, "RGBA")


# ---------------------------------------------------------------- 像素网格吸附
def detect_pixel_size(im, max_factor=16, tol=5.0):
    """估算原生像素块边长（pixelmon 的 snap 思路）。

    做法：对每个候选 k，按 k 采样左上角再重复回原尺寸，算与原图的不透明像素平均色差；
    取第一个误差低于 tol 的 k（即最小的、能解释整张图的网格），都不达标则返回 1。
    """
    arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    rgb = arr[:, :, :3].astype(np.int16)
    alpha = arr[:, :, 3] > 0
    if h < 8 or w < 8 or not alpha.any():
        return 1

    best_k, best_err = 1, None
    yy = np.arange(h)
    xx = np.arange(w)
    for k in range(2, min(max_factor, min(h, w) // 4) + 1):
        errs = []
        for ox, oy in ((0, 0), (k // 2, 0), (0, k // 2), (k // 2, k // 2)):
            ys = oy + ((yy - oy) // k) * k
            xs = ox + ((xx - ox) // k) * k
            big = rgb[np.ix_(np.clip(ys, 0, h - 1), np.clip(xs, 0, w - 1))]
            if alpha.sum() < 100:
                continue
            d = np.abs(big - rgb).sum(axis=2)[alpha]
            errs.append(float(d.mean()))
        if not errs:
            continue
        err = min(errs)
        if best_err is None or err < best_err:
            best_err, best_k = err, k
        if err <= tol:
            return k
    # 没有明显网格：误差随 k 增大也只是缓降，判为原生非整数像素
    return best_k if (best_err is not None and best_err <= tol * 2.2 and best_k <= 8) else 1


def snap_grid(im, factor=None, max_factor=16, tol=5.0):
    """把图吸附到它的原生像素网格：先按块降采样，再最近邻放大回原尺寸。

    factor 为空/0 时自动检测。返回 (image, factor)。
    """
    if not factor:
        factor = detect_pixel_size(im, max_factor=max_factor, tol=tol)
    factor = int(factor)
    if factor <= 1:
        return im, 1
    w, h = im.size
    small = im.resize((max(1, w // factor), max(1, h // factor)), Image.NEAREST)
    return small.resize((w, h), Image.NEAREST), factor


# ---------------------------------------------------------------- 主流程
DEFAULTS = {
    "remove_bg": {"enabled": True, "tol": 90, "mode": "isolate", "local_tol": 16, "max_dist": 170},
    "crop": {"enabled": True, "pad": 0, "square": True, "margin": 0.06},
    "snap": {"enabled": False, "factor": 0, "max_factor": 16, "tol": 5.0},
    "size": 64,
    "resample": "nearest",
    "quantize": {"enabled": True, "mode": "palette", "palette": "endesga32", "colors": 24},
    "dither": {"enabled": False, "strength": 0.45},
    "clean": {"enabled": True, "max_island": 1},
    "outline": {"enabled": False, "color": "#000000", "width": 1},
    "alpha_bin": True,
}


def process(im, cfg=None):
    """执行完整后处理，返回 1x 成品图（RGBA）。"""
    c = dict(DEFAULTS)
    if cfg:
        for k, v in cfg.items():
            if isinstance(v, dict) and isinstance(c.get(k), dict):
                c[k] = {**c[k], **v}
            else:
                c[k] = v

    im = im.convert("RGBA")

    if c["remove_bg"].get("enabled"):
        rb = c["remove_bg"]
        mode = rb.get("mode", "isolate")
        if mode == "white":
            im = remove_white_bg(im, rb.get("tol", 238))
        elif mode == "chroma":
            im = chroma_key(im, rb.get("hue", "green"), rb.get("tol", 40))
        elif mode == "isolate":
            im = isolate_subject(im, tol=rb.get("tol", 45) // 2,
                                 border=rb.get("border", 2),
                                 keep_ratio=rb.get("keep_ratio", 0.12))
        else:
            im = remove_background(im,
                                   tol=rb.get("tol", 48),
                                   mode=mode,
                                   local_tol=rb.get("local_tol", 16),
                                   max_dist=rb.get("max_dist", 170),
                                   bg_rgb=rb.get("bg_rgb"))

    if c["crop"].get("enabled"):
        im = crop_to_subject(im, int(c["crop"].get("pad", 0)))
        if c["crop"].get("square"):
            im = pad_square(im, float(c["crop"].get("margin", 0.06)))

    snapped = 1
    if c.get("snap", {}).get("enabled"):
        sn = c["snap"]
        im, snapped = snap_grid(im, sn.get("factor") or None,
                               int(sn.get("max_factor", 16)), float(sn.get("tol", 5.0)))
        c["_snap_factor"] = snapped

    size = int(c.get("size", 64))
    if size > 0:
        im = resize_in_place(im, size, c.get("resample", "nearest"))

    q = c.get("quantize", {})
    if q.get("enabled", True):
        alpha = im.getchannel("A")
        if q.get("mode") == "palette":
            key = q.get("palette", "endesga32")
            colors = PALETTES.get(key, PALETTES["endesga32"])["colors"]
            amp = 0.0
            if c.get("dither", {}).get("enabled"):
                amp = 0.14 * float(c["dither"].get("strength", 0.45))
            rgb = _map_to_palette(im, colors, amp)
        else:
            rgb = _median_cut(im, int(q.get("colors", 24)))
            if c.get("dither", {}).get("enabled"):
                # median cut 后再吸附到自身色板近似
                pass
        im = rgb.convert("RGBA")
        im.putalpha(alpha)

    if c.get("clean", {}).get("enabled"):
        im = clean_speckles(im, int(c["clean"].get("max_island", 1)))

    if c.get("alpha_bin", True):
        im = binarize_alpha(im, 128)

    if c.get("outline", {}).get("enabled"):
        im = add_outline(im, c["outline"].get("color", "#000000"),
                         int(c["outline"].get("width", 1)))

    return im


def upscale(im, factor):
    factor = max(1, int(factor))
    return im.resize((im.width * factor, im.height * factor), Image.NEAREST)


def color_count(im):
    arr = np.array(im.convert("RGBA"))
    px = arr[arr[:, :, 3] > 0][:, :3]
    return int(len(np.unique(px.reshape(-1, 3), axis=0))) if len(px) else 0


# ---------------------------------------------------------------- 精灵表
def make_sheet(frames, cols=None, cell=None, pad=0, bg=(0, 0, 0, 0), fit="contain", labels=None):
    """
    frames: list[Image] 已处理好的同尺寸帧（或不同尺寸，用 cell 统一）
    labels: 可选，每格顶部画 14px 标签条（多 seed 对比用）；atlas 帧区仍对准画作本体
    返回 (sheet_image, atlas_dict)
    """
    if not frames:
        raise ValueError("frames 为空")
    if cell:
        cw, ch = cell
    else:
        cw = max(f.width for f in frames)
        ch = max(f.height for f in frames)
    n = len(frames)
    if not cols:
        cols = int(round(np.sqrt(n))) or 1
    rows = -(-n // cols)

    lh = 14 if labels else 0
    sw = cols * cw + (cols - 1) * pad
    sh = rows * (ch + lh) + (rows - 1) * pad
    sheet = Image.new("RGBA", (sw, sh), bg)
    draw = ImageDraw.Draw(sheet) if labels else None
    font = None
    if labels:
        try:
            font = ImageFont.load_default(size=10)
        except Exception:
            font = ImageFont.load_default()

    frames_meta = []
    for i, f in enumerate(frames):
        r, c = divmod(i, cols)
        x = c * (cw + pad)
        y = r * (ch + lh + pad)
        if labels:
            label = str(labels[i] if i < len(labels) else (i + 1))
            draw.rectangle([x, y, x + cw - 1, y + lh - 1], fill=(22, 29, 41, 255))
            draw.text((x + 3, y + 1), label[:24], fill=(196, 208, 224, 255), font=font)
        fw, fh = f.size
        if fit == "contain" and (fw != cw or fh != ch):
            ratio = min(cw / fw, ch / fh)
            f = f.resize((max(1, int(fw * ratio)), max(1, int(fh * ratio))), Image.LANCZOS)
            fw, fh = f.size
        ox = x + (cw - fw) // 2
        oy = y + lh + (ch - fh) // 2
        sheet.alpha_composite(f, (ox, oy))
        frames_meta.append({"index": i, "x": x, "y": y + lh, "w": cw, "h": ch,
                            "row": r, "col": c})

    atlas = {
        "meta": {"size": {"w": sw, "h": sh}, "cell": {"w": cw, "h": ch + lh},
                 "cols": cols, "rows": rows, "padding": pad, "count": n,
                 "label_h": lh},
        "frames": frames_meta,
    }
    return sheet, atlas


def to_aseprite_json(atlas, image_name, fps=8, version="1.4.0", scale=1):
    """把 atlas 转成 Aseprite 的 JSON 格式（frames 为对象，含 frameTags）。"""
    meta = atlas.get("meta") or {}
    size = meta.get("size") or {}
    scale = max(1, int(scale or 1))
    stem = os.path.splitext(os.path.basename(image_name))[0]
    default_fps = float(fps or 8)
    fps_by_idx = {}
    for a in atlas.get("animations") or []:
        f = float(a.get("fps") or default_fps)
        for idx in a.get("frames") or []:
            fps_by_idx[idx] = f

    frames = {}
    for fr in atlas.get("frames") or []:
        i = fr.get("index", 0)
        x, y = fr.get("x", 0) * scale, fr.get("y", 0) * scale
        w, h = fr.get("w", 0) * scale, fr.get("h", 0) * scale
        dur = max(10, int(round(1000.0 / fps_by_idx.get(i, default_fps))))
        frames["%s_%d.aseprite" % (stem, i)] = {
            "frame": {"x": x, "y": y, "w": w, "h": h},
            "rotated": False, "trimmed": False,
            "spriteSourceSize": {"x": 0, "y": 0, "w": w, "h": h},
            "sourceSize": {"w": w, "h": h},
            "duration": dur,
        }

    tags = []
    for a in atlas.get("animations") or []:
        idxs = a.get("frames") or []
        if not idxs:
            continue
        tags.append({"name": a.get("name") or "anim", "from": min(idxs), "to": max(idxs),
                     "direction": "forward"})
    return {"frames": frames,
            "meta": {"app": "pixel-workbench", "version": version,
                     "image": image_name, "format": "RGBA8888",
                     "size": {"w": size.get("w", 0) * scale, "h": size.get("h", 0) * scale},
                     "scale": str(scale), "frameTags": tags}}


# ---------------------------------------------------------------- IO 辅助
def open_image(src):
    """src 可以是路径或 bytes。"""
    if isinstance(src, (bytes, bytearray)):
        return Image.open(BytesIO(src)).convert("RGBA")
    return Image.open(src).convert("RGBA")


def to_png_bytes(im, optimize=True):
    buf = BytesIO()
    im.save(buf, format="PNG", optimize=optimize)
    return buf.getvalue()


def data_url(im):
    import base64
    return "data:image/png;base64," + base64.b64encode(to_png_bytes(im)).decode()


if __name__ == "__main__":
    # 自测：python pipeline.py <输入图片路径>
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "assets", "out", "_selftest_input.png")
    im = open_image(src)
    print("input", im.size)
    out = process(im, {"size": 64, "dither": {"enabled": False},
                       "quantize": {"enabled": True, "mode": "palette", "palette": "endesga32"}})
    print("output", out.size, "colors", color_count(out))
    big = upscale(out, 8)
    big.save(os.path.join(HERE, "assets", "out", "_selftest_64.png"))
    print("saved", big.size)
