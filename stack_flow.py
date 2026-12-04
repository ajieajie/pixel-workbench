"""Stack Flow —— 体积直出：体素体积 → 水平切片 → 方向表。

和 RD Flow 64 并列的第 8 条通道，区别是这条路零模型、零显存：

    kind + seed → VoxVolume → 上色 → 沿 Z 切片 → layer_XX.png + stack.json
                                              → preview.png（4× 三视预览）
                                              → sheet.png（8/16/32 方向烘焙）

硬约束（和 RD Flow 一致，但更早一步）：
  * 1× 网格，不做任何放大/缩放
  * 二值 alpha，没有半透明
  * 颜色在**体素阶段**就从调色板取，切片后不再量化（避免逐层量化导致旋转闪烁）
  * pivot 固定脚底中心，引擎里换道具不跳位

用法：

    python stack_flow.py neon_tower --size 64 --seed 20261204
    python stack_flow.py --list
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time

import numpy as np
from PIL import Image

import pipeline

EMPTY = -1
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


# ---------------------------------------------------------------- 体积容器
class VoxVolume:
    """z=0 是地面，z 向上；x/y 是俯视平面。所有坐标是格坐标（0..cell-1）。"""

    def __init__(self, cell=64, height=16):
        self.cell = int(cell)
        self.height = int(height)
        self.v = np.full((self.height, self.cell, self.cell), EMPTY, dtype=np.int16)

    # -- 基础
    def set(self, x, y, z, ci):
        x, y, z = int(x), int(y), int(z)
        if 0 <= x < self.cell and 0 <= y < self.cell and 0 <= z < self.height:
            self.v[z, y, x] = ci

    def get(self, x, y, z):
        if 0 <= x < self.cell and 0 <= y < self.cell and 0 <= z < self.height:
            return int(self.v[z, y, x])
        return EMPTY

    # -- 图元
    def box(self, x0, x1, y0, y1, z0, z1, ci):
        x0, x1 = sorted((int(x0), int(x1)))
        y0, y1 = sorted((int(y0), int(y1)))
        z0, z1 = sorted((int(z0), int(z1)))
        x0, y0, z0 = max(0, x0), max(0, y0), max(0, z0)
        x1 = min(self.cell - 1, x1)
        y1 = min(self.cell - 1, y1)
        z1 = min(self.height - 1, z1)
        if x0 > x1 or y0 > y1 or z0 > z1:
            return
        self.v[z0:z1 + 1, y0:y1 + 1, x0:x1 + 1] = ci

    def cyl(self, cx, cy, r, z0, z1, ci):
        yy, xx = np.mgrid[0:self.cell, 0:self.cell]
        mask = (xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= max(0.35, r) ** 2
        for z in range(max(0, int(z0)), min(self.height - 1, int(z1)) + 1):
            self.v[z][mask] = ci

    def ring(self, cx, cy, r0, r1, z0, z1, ci):
        yy, xx = np.mgrid[0:self.cell, 0:self.cell]
        d2 = (xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2
        mask = (d2 <= max(r0, r1) ** 2) & (d2 >= min(r0, r1) ** 2)
        for z in range(max(0, int(z0)), min(self.height - 1, int(z1)) + 1):
            self.v[z][mask] = ci

    def sphere(self, cx, cy, cz, r, ci, squash=1.0):
        for z in range(self.height):
            dz = (z + 0.5 - cz) / max(1e-6, squash)
            if abs(dz) > r:
                continue
            rr = math.sqrt(max(0.0, r * r - dz * dz))
            if rr < 0.4:
                continue
            self.cyl(cx, cy, rr, z, z, ci)

    def ellipsoid(self, cx, cy, cz, rx, rz, ci):
        """x/y 半径与 z 半径分开：树冠、石堆这种横向远大于纵向的形体用它。"""
        rz = max(0.8, float(rz))
        for z in range(self.height):
            dz = (z + 0.5 - cz) / rz
            if abs(dz) >= 1.0:
                continue
            rr = float(rx) * math.sqrt(max(0.0, 1.0 - dz * dz))
            if rr < 0.4:
                continue
            self.cyl(cx, cy, rr, z, z, ci)

    def stair(self, x0, x1, y0, y1, z0, steps, dh, shrink, ci):
        """台阶：每上一级，四边各收 shrink 格。"""
        for s in range(int(steps)):
            k = s * shrink
            self.box(x0 + k, x1 - k, y0 + k, y1 - k, z0 + s * dh, z0 + s * dh + dh - 1, ci)

    def solid(self, z):
        return self.v[z] >= 0

    def resample_z(self, new_h):
        """按目标层数重采样 Z（最近邻）；放大时 1 层细节会变成 2–3 层，正好补厚度。"""
        new_h = max(1, int(new_h))
        if new_h == self.height:
            return
        idx = np.clip((np.arange(new_h) * self.height / float(new_h)).astype(np.int32),
                      0, self.height - 1)
        self.v = self.v[idx]
        self.height = new_h

    def any_solid(self):
        return bool((self.v >= 0).any())


# ---------------------------------------------------------------- 调色板 / 角色
def palette_rgb(key="fengshen"):
    key = key or "fengshen"
    pal = pipeline.PALETTES.get(key)
    if not pal:
        key = "endesga32" if "endesga32" in pipeline.PALETTES else sorted(pipeline.PALETTES)[0]
        pal = pipeline.PALETTES[key]
    colors = [c if str(c).startswith("#") else "#" + str(c) for c in pal["colors"]]
    rgb = np.array([pipeline.hex_to_rgb(c) for c in colors], dtype=np.float32) / 255.0
    return key, colors, rgb


def _hsv(rgb):
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    mx = rgb.max(axis=1)
    mn = rgb.min(axis=1)
    d = mx - mn
    h = np.zeros_like(mx)
    m = d > 1e-6
    i = (mx == r) & m
    h[i] = ((g - b)[i] / d[i]) % 6
    i = (mx == g) & m
    h[i] = ((b - r)[i] / d[i]) + 2
    i = (mx == b) & m
    h[i] = ((r - g)[i] / d[i]) + 4
    h = h * 60.0
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0.0)
    return h, s, mx


def role_map(rgb, seed=0):
    """把「角色」映射到调色板下标；同一调色板稳定，seed 只在候选里挑。"""
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    h, s, v = _hsv(rgb)
    lum = rgb @ LUMA
    n = len(rgb)
    allidx = np.arange(n)

    def pick(mask, score=None):
        cand = np.where(mask)[0]
        if len(cand) == 0:
            cand = allidx
        if score is None:
            return int(rng.choice(cand))
        sc = score[cand]
        best = cand[np.argsort(sc)[:max(1, min(3, len(cand)))]]
        return int(rng.choice(best))

    roles = {}
    roles["dark"] = int(np.argmin(lum))
    roles["light"] = int(np.argmax(lum))
    not_gold = ~((h >= 40) & (h <= 70)); roles["accent"] = pick(not_gold & (s > 0.38), -s)
    roles["glow"] = pick((s > 0.2) & (lum > 0.55), -(lum * 0.75 + s * 0.25))
    roles["metal"] = pick(allidx >= 0, np.abs(s - 0.18) + np.abs(lum - 0.45) * 0.8)
    roles["stone"] = pick(allidx >= 0, np.abs(s - 0.12) + np.abs(lum - 0.38) * 0.8)

    warm = (h >= 12) & (h <= 55) & (s > 0.22)
    roles["wood"] = pick(warm, np.abs(h - 32) + np.abs(lum - 0.4))
    green = (h >= 80) & (h <= 175) & (s > 0.18)
    roles["leaf"] = pick(green, np.abs(h - 120))

    cool = (h >= 175) & (h <= 245)
    roles["wall"] = pick(cool & (lum >= 0.14) & (lum <= 0.52), np.abs(lum - 0.32))
    wl = float(lum[roles["wall"]])
    wh = float(h[roles["wall"]])
    same = cool & (np.abs(((h - wh + 180.0) % 360.0) - 180.0) < 30.0) & (lum > wl + 0.02)
    roles["wall2"] = pick(same if same.any() else cool, np.abs(lum - min(0.9, wl + 0.18)))
    if roles["wall2"] == roles["wall"]:
        cand = [int(i) for i in np.where(cool)[0] if i != roles["wall"]]
        if cand:
            roles["wall2"] = int(rng.choice(cand))
    dark_cool = cool & (lum < max(0.03, wl * 0.9))
    roles["roof"] = pick(dark_cool if dark_cool.any() else allidx >= 0,
                         np.abs(lum - max(0.01, wl * 0.55)))
    return roles


def tone_tables(rgb):
    """每个调色板色 → 顶面/侧面/前缘/背面四个仍属于调色板的色。

    只在同色系里找暗档：否则深青会被最近邻拉到墨绿，整面墙变绿。
    """
    n = len(rgb)
    lum = rgb @ LUMA
    hh, _ss, _vv = _hsv(rgb)
    tables = {"top": rgb}
    for name, f in (("back", 1.08), ("side", 0.94), ("front", 0.74)):
        idx = np.zeros(n, dtype=np.int32)
        for i in range(n):
            dh = np.abs(((hh - hh[i] + 180.0) % 360.0) - 180.0)
            if f <= 1.0:
                cand = np.where((lum <= lum[i] + 0.02) & (dh < 30.0))[0]
                if len(cand) == 0:
                    cand = np.where(lum <= lum[i] + 0.02)[0]
            else:
                cand = np.where((lum >= lum[i] - 0.02) & (dh < 30.0))[0]
                if len(cand) == 0:
                    cand = np.arange(n)
            if len(cand) == 0:
                cand = np.array([i])
            target = np.clip(rgb[i] * f, 0.0, 1.0)
            d = ((rgb[cand] - target) ** 2).sum(axis=1)
            idx[i] = int(cand[int(np.argmin(d))])
        tables[name] = rgb[idx]
    return tables


# ---------------------------------------------------------------- 12 种配方
def _p(v):
    return int(round(v * 1.0))


def b_neon_tower(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    vol.box(P(.14), P(.86), P(.18), P(.82), 0, 8, R["wall"])
    vol.box(P(.14), P(.86), P(.18), P(.82), 3, 3, R["wall2"])
    vol.box(P(.14), P(.86), P(.18), P(.82), 6, 6, R["wall2"])
    vol.box(P(.22), P(.78), P(.26), P(.74), 9, 11, R["wall2"])
    vol.box(P(.22), P(.78), P(.26), P(.74), 12, 12, R["roof"])
    # 招牌：向前凸 2 格，旋转时才看得出是一块立牌
    vol.box(P(.15), P(.29), P(.84), P(.86), 3, 12, R["accent"])
    vol.box(P(.15), P(.29), P(.86), P(.86), 6, 6, R["glow"])
    vol.box(P(.15), P(.29), P(.86), P(.86), 10, 10, R["glow"])
    # 正面窗：凸出 1 格，只有亮色前缘能被看到
    for z0 in (4, 8):
        for x0 in (.34, .46, .58, .70):
            vol.box(P(x0), P(x0) + 2, P(.83), P(.84), z0, z0 + 1, R["glow"])
    # 侧窗 + 背窗：转方向表时四面都有细节，不然侧背是一张白墙
    for z0 in (4, 8):
        for y0 in (.30, .44, .58, .70):
            vol.box(P(.86), P(.87), P(y0), P(y0) + 2, z0, z0 + 1, R["glow"])
            vol.box(P(.13), P(.14), P(y0), P(y0) + 2, z0, z0 + 1, R["glow"])
        for x0 in (.34, .46, .58):
            vol.box(P(x0), P(x0) + 2, P(.17), P(.18), z0, z0 + 1, R["glow"])
    # 门
    vol.box(P(.50), P(.60), P(.83), P(.84), 0, 2, R["glow"])
    # 屋顶水箱 + 天线
    vol.box(P(.42), P(.54), P(.42), P(.54), 13, 14, R["wall2"])
    vol.box(P(.70), P(.72), P(.50), P(.52), 13, 15, R["metal"])
    vol.set(P(.70), P(.50), 15, R["accent"])


def b_shop_stall(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    vol.box(P(.12), P(.88), P(.30), P(.72), 0, 2, R["wood"])
    vol.box(P(.10), P(.90), P(.24), P(.78), 6, 6, R["accent"])
    for x in range(P(.10), P(.91), 4):
        vol.box(x, x + 2, P(.24), P(.28), 5, 5, R["light"])
    for fx in (.14, .84):
        for fy in (.30, .70):
            vol.box(P(fx), P(fx), P(fy), P(fy), 0, 6, R["metal"])
    for i in range(3):
        x = P(.16 + i * .22)
        vol.box(x, x + P(.12), P(.38), P(.64), 3, 3 + int(rng.integers(0, 2)), R["glow"])


def b_arcade(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    vol.box(P(.10), P(.90), P(.24), P(.76), 0, 9, R["wall"])
    vol.box(P(.10), P(.90), P(.24), P(.76), 7, 9, R["accent"])
    vol.box(P(.12), P(.88), P(.76), P(.78), 7, 9, R["glow"])
    vol.box(P(.40), P(.60), P(.76), P(.77), 0, 4, R["glow"])
    vol.box(P(.08), P(.92), P(.22), P(.78), 10, 10, R["roof"])
    for x0 in (.20, .44, .68):
        vol.box(P(x0), P(x0) + 3, P(.76), P(.77), 3, 5, R["glow"])


def b_temple_gate(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    for x0, x1 in ((.12, .24), (.76, .88)):
        vol.box(P(x0), P(x1), P(.34), P(.66), 0, 9, R["accent"])
        vol.box(P(x0) - 1, P(x1) + 1, P(.30), P(.70), 0, 1, R["stone"])
    vol.box(P(.06), P(.94), P(.28), P(.72), 10, 11, R["wall2"])
    # 三级檐：比一块平板更像牌楼
    vol.box(P(.02), P(.98), P(.22), P(.78), 12, 12, R["wall"])
    vol.box(P(.08), P(.92), P(.26), P(.74), 13, 13, R["wall"])
    vol.box(P(.16), P(.84), P(.32), P(.68), 14, 14, R["wall"])
    vol.box(P(.30), P(.70), P(.40), P(.60), 15, 16, R["roof"])
    vol.box(P(.28), P(.72), P(.42), P(.58), 17, 17, R["accent"])
    vol.box(P(.04), P(.96), P(.22), P(.23), 12, 12, R["glow"])


def b_street_lamp(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    vol.box(P(.42), P(.58), P(.42), P(.58), 0, 1, R["dark"])
    vol.box(P(.48), P(.52), P(.48), P(.52), 0, 11, R["metal"])
    vol.box(P(.52), P(.70), P(.48), P(.52), 11, 11, R["metal"])
    vol.box(P(.64), P(.76), P(.44), P(.56), 12, 13, R["glow"])
    vol.box(P(.66), P(.74), P(.46), P(.54), 14, 14, R["accent"])


def b_signboard(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    for fx in (.24, .72):
        vol.box(P(fx), P(fx) + 1, P(.46), P(.54), 0, 4, R["metal"])
    vol.box(P(.10), P(.90), P(.42), P(.58), 4, 7, R["accent"])
    vol.box(P(.14), P(.86), P(.44), P(.56), 5, 6, R["glow"])
    vol.box(P(.10), P(.90), P(.42), P(.58), 8, 8, R["roof"])


def b_ac_unit(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    vol.box(P(.18), P(.82), P(.22), P(.78), 0, 4, R["metal"])
    vol.box(P(.18), P(.82), P(.22), P(.78), 5, 5, R["wall2"])
    vol.sphere(P(.50), P(.50), 5.4, P(.22), R["dark"], squash=1.6)
    vol.ring(P(.50), P(.50), P(.16), P(.22), 5, 5, R["accent"])
    for i in range(3):
        y = P(.30 + i * .16)
        vol.box(P(.22), P(.78), y, y, 5, 5, R["light"])


def b_vending(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    # 机身：红壳 + 深色底座
    vol.box(P(.30), P(.70), P(.32), P(.68), 0, 6, R["accent"])
    vol.box(P(.28), P(.72), P(.30), P(.70), 0, 0, R["dark"])
    # 正面玻璃：外凸 1 格，切片里才有独立暗面
    vol.box(P(.34), P(.66), P(.68), P(.69), 1, 4, R["dark"])
    # 三道货架 × 三列饮料，亮点点在玻璃最外侧
    for i in range(3):
        for j in range(3):
            x = P(.37 + j * .09)
            vol.box(x, x + 1, P(.69), P(.69), 2 + i, 2 + i, R["light"])
    vol.box(P(.36), P(.64), P(.68), P(.69), 1, 1, R["metal"])
    vol.box(P(.62), P(.67), P(.69), P(.69), 3, 4, R["metal"])
    # 顶灯箱 + 压顶
    vol.box(P(.29), P(.71), P(.31), P(.69), 7, 8, R["glow"])
    vol.box(P(.28), P(.72), P(.30), P(.70), 9, 9, R["roof"])


def b_hover_car(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    # 车身沿 y 轴放长（45° 视角里才像车头朝远处），横向收窄
    vol.box(P(.30), P(.70), P(.10), P(.90), 0, 1, R["accent"])
    vol.box(P(.32), P(.68), P(.12), P(.88), 2, 3, R["light"])
    # 车头收尖 + 尾翼
    vol.box(P(.36), P(.64), P(.06), P(.14), 1, 2, R["accent"])
    vol.box(P(.34), P(.66), P(.86), P(.94), 4, 5, R["accent"])
    vol.box(P(.38), P(.62), P(.90), P(.96), 5, 5, R["roof"])
    # 侧裙灯带
    vol.box(P(.69), P(.70), P(.16), P(.84), 1, 1, R["glow"])
    # 座舱靠后，车顶收窄
    vol.box(P(.34), P(.66), P(.44), P(.76), 4, 6, R["wall"])
    vol.box(P(.36), P(.64), P(.46), P(.74), 7, 8, R["roof"])
    # 前风挡：贴在座舱朝车头那一侧
    vol.box(P(.38), P(.62), P(.42), P(.45), 5, 7, R["glow"])
    # 尾部双推进器
    for fx in (.38, .62):
        vol.cyl(P(fx), P(.86), P(.05), 0, 1, R["metal"])
        vol.cyl(P(fx), P(.86), P(.03), 0, 0, R["glow"])


def b_cargo_crate(vol, rng, R):
    c = vol.cell
    P = lambda f: int(round(f * c))
    specs = [(.08, .44, .10, .46, 0, 5), (.50, .92, .08, .50, 0, 7), (.28, .66, .56, .92, 0, 3)]
    for x0, x1, y0, y1, z0, z1 in specs:
        vol.box(P(x0), P(x1), P(y0), P(y1), z0, z1, R["wood"])
        vol.box(P(x0), P(x1), P(y0), P(y1), z1, z1, R["accent"])
        vol.box(P(x0), P(x1), P(y0), P(y0) + 1, z0, z1, R["metal"])
    vol.box(P(.50), P(.62), P(.20), P(.21), 7, 7, R["glow"])
    vol.box(P(.10), P(.12), P(.10), P(.46), 5, 5, R["wall2"])


def b_pixel_tree(vol, rng, R):
    c, h = vol.cell, vol.height
    P = lambda f: int(round(f * c))
    Z = lambda f: int(round(f * h))
    vol.box(P(.45), P(.55), P(.45), P(.55), 0, Z(.42), R["wood"])
    vol.box(P(.38), P(.62), P(.46), P(.54), Z(.40), Z(.44), R["wood"])
    vol.ellipsoid(P(.50), P(.50), Z(.70), P(.31), h * .24, R["leaf"])
    vol.ellipsoid(P(.38), P(.42), Z(.78), P(.15), h * .12, R["dark"])
    vol.ellipsoid(P(.64), P(.58), Z(.74), P(.13), h * .10, R["dark"])
    for _ in range(3):
        x = P(.30 + rng.random() * .40)
        y = P(.30 + rng.random() * .40)
        vol.set(x, y, Z(.60 + rng.random() * .22), R["glow"])


def b_rock_pile(vol, rng, R):
    c, h = vol.cell, vol.height
    P = lambda f: int(round(f * c))
    Z = lambda f: int(round(f * h))
    vol.ellipsoid(P(.34), P(.40), Z(.32), P(.21), h * .30, R["metal"])
    vol.ellipsoid(P(.64), P(.46), Z(.40), P(.25), h * .38, R["metal"])
    vol.ellipsoid(P(.46), P(.70), Z(.24), P(.18), h * .22, R["stone"])
    vol.ellipsoid(P(.64), P(.46), Z(.68), P(.10), h * .10, R["leaf"])


KINDS = {
    "neon_tower":  {"cat": "建筑", "name": "霓虹小楼", "height": 16, "builder": b_neon_tower},
    "shop_stall":  {"cat": "建筑", "name": "街边摊", "height": 9, "builder": b_shop_stall},
    "arcade":      {"cat": "建筑", "name": "电玩城", "height": 12, "builder": b_arcade},
    "temple_gate": {"cat": "建筑", "name": "牌楼", "height": 18, "builder": b_temple_gate},
    "street_lamp": {"cat": "街具", "name": "路灯", "height": 15, "builder": b_street_lamp},
    "signboard":   {"cat": "街具", "name": "灯箱", "height": 9, "builder": b_signboard},
    "ac_unit":     {"cat": "街具", "name": "空调外机", "height": 6, "builder": b_ac_unit},
    "vending":     {"cat": "街具", "name": "自动售货机", "height": 10, "builder": b_vending},
    "hover_car":   {"cat": "载具", "name": "悬浮车", "height": 9, "builder": b_hover_car},
    "cargo_crate": {"cat": "载具", "name": "货箱堆", "height": 10, "builder": b_cargo_crate},
    "pixel_tree":  {"cat": "自然", "name": "树", "height": 14, "builder": b_pixel_tree},
    "rock_pile":   {"cat": "自然", "name": "石堆", "height": 7, "builder": b_rock_pile},
}


def list_kinds():
    out = []
    for k, v in KINDS.items():
        out.append({"id": k, "cat": v["cat"], "name": v["name"],
                    "layers": v["height"],
                    "budget": 24 if v["height"] > 8 else 18})
    return out


# ---------------------------------------------------------------- 构建 / 切片
def build(kind="neon_tower", cell=64, palette="fengshen", seed=0):
    """返回 (volume, ctx)。ctx 里有调色板、角色、实际 kind。"""
    cell = max(16, min(128, int(cell)))
    if kind not in KINDS:
        kind = "neon_tower"
    spec = KINDS[kind]
    key, colors, rgb = palette_rgb(palette)
    roles = role_map(rgb, seed)
    tones = tone_tables(rgb)
    base_h = int(spec["height"])
    # 层数按画布缩放：24 格是配方基准，64 格时要 43 层才撑得起 43px 宽的体量
    target_h = max(base_h, int(round(base_h * cell / 24.0)))
    target_h = min(96, target_h)
    vol = VoxVolume(cell, base_h)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    spec["builder"](vol, rng, roles)
    vol.resample_z(target_h)
    return vol, {"kind": kind, "cat": spec["cat"], "name": spec["name"],
                 "palette": key, "colors": colors, "rgb": rgb,
                 "roles": roles, "tones": tones, "seed": int(seed), "cell": cell}


def slice_layers(vol, ctx):
    """沿 Z 切片；外圈 1px 按朝向分配暗部，形成可读的侧壁。"""
    rgb = ctx["tones"]
    top, side, front, back = rgb["top"], rgb["side"], rgb["front"], rgb["back"]
    n = len(top)
    out = []
    for z in range(vol.height):
        layer = vol.v[z]
        solid = layer >= 0
        rgba = np.zeros((vol.cell, vol.cell, 4), dtype=np.uint8)
        if solid.any():
            up = np.zeros_like(solid)
            up[1:, :] = solid[:-1, :]
            dn = np.zeros_like(solid)
            dn[:-1, :] = solid[1:, :]
            lf = np.zeros_like(solid)
            lf[:, 1:] = solid[:, :-1]
            rt = np.zeros_like(solid)
            rt[:, :-1] = solid[:, 1:]
            fr = solid & ~dn
            bk = solid & ~up
            sd = solid & ~fr & ~bk & (~lf | ~rt)
            idx = np.clip(layer, 0, n - 1)
            col = top[idx]
            col = np.where(sd[..., None], side[idx], col)
            col = np.where(bk[..., None], back[idx], col)
            col = np.where(fr[..., None], front[idx], col)
            rgba[..., :3] = np.round(col * 255).astype(np.uint8)
            rgba[..., 3] = np.where(solid, 255, 0).astype(np.uint8)
        out.append(Image.fromarray(rgba, "RGBA"))
    return out


def render_stack(layers, squash=0.75, lift=1.0, angle=-30.0, pad=2):
    """把切片叠成一张伪 3D 图；同尺寸输出，供 make_sheet 直接拼。"""
    cell = layers[0].width
    n = len(layers)
    h_sq = max(1, int(round(cell * squash)))
    w = int(round(cell * 1.48)) + pad * 2
    h = int(round(h_sq + (n - 1) * lift)) + pad * 2
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for z, im in enumerate(layers):
        rot = im.rotate(angle, resample=Image.NEAREST, expand=True, fillcolor=(0, 0, 0, 0))
        if rot.height != h_sq:
            rot = rot.resize((rot.width, h_sq), Image.NEAREST)
        x = (w - rot.width) // 2
        y = h - pad - h_sq - int(round(z * lift))
        if y < 0:
            y = 0
        canvas.alpha_composite(rot, (x, y))
    return canvas


def _color_count(layers):
    seen = set()
    for im in layers:
        a = np.asarray(im)
        m = a[..., 3] > 0
        if not m.any():
            continue
        px = a[..., :3][m]
        seen.update(map(tuple, np.unique(px, axis=0).tolist()))
    return len(seen)


def export(vol, ctx, outdir, scale=4, angles=0):
    """落盘：layer_XX.png + stack.json + preview.png（+ sheet）。"""
    os.makedirs(outdir, exist_ok=True)
    layers = slice_layers(vol, ctx)
    files = []
    for z, im in enumerate(layers):
        name = "layer_%02d.png" % z
        im.save(os.path.join(outdir, name))
        files.append(name)

    preview = render_stack(layers, angle=-20.0)
    preview.resize((preview.width * scale, preview.height * scale), Image.NEAREST) \
           .save(os.path.join(outdir, "preview.png"))

    colors = _color_count(layers)
    meta = {
        "version": 1,
        "kind": ctx["kind"],
        "name": ctx["name"],
        "seed": ctx["seed"],
        "cell": [vol.cell, vol.cell],
        "layers": vol.height,
        "pivot": [vol.cell // 2, vol.cell - 1],
        "lift": 1,
        "squash": 0.75,
        "palette": ctx["palette"],
        "colors": colors,
        "files": files,
    }
    with open(os.path.join(outdir, "stack.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    if angles:
        bake(outdir, angles=angles, layers=layers, meta=meta)
    return meta, layers


def bake(outdir, angles=16, layers=None, meta=None):
    """把已有切片烘成 N 方向表 + Godot/Aseprite 双 atlas。"""
    if layers is None:
        meta, layers = load_stack(outdir)
    angles = max(4, min(64, int(angles)))
    frames = []
    for i in range(angles):
        ang = 360.0 * i / angles
        frames.append(render_stack(layers, angle=ang))
    cell = frames[0].size
    sheet, atlas = pipeline.make_sheet(frames, cols=angles, cell=cell, pad=0)
    sheet.save(os.path.join(outdir, "sheet.png"))
    atlas = dict(atlas)
    atlas["meta"]["angles"] = angles
    atlas["meta"]["source"] = "stack"
    with open(os.path.join(outdir, "sheet.json"), "w", encoding="utf-8") as f:
        json.dump(atlas, f, ensure_ascii=False, indent=2)
    asp = pipeline.to_aseprite_json(atlas, "sheet.png", fps=12)
    with open(os.path.join(outdir, "sheet.aseprite.json"), "w", encoding="utf-8") as f:
        json.dump(asp, f, ensure_ascii=False, indent=2)
    if meta is not None:
        meta["sheet"] = {"angles": angles, "png": "sheet.png", "atlas": "sheet.json"}
        with open(os.path.join(outdir, "stack.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    return {"sheet": "sheet.png", "atlas": atlas, "angles": angles}


def load_stack(outdir):
    with open(os.path.join(outdir, "stack.json"), "r", encoding="utf-8") as f:
        meta = json.load(f)
    layers = [Image.open(os.path.join(outdir, n)).convert("RGBA") for n in meta["files"]]
    return meta, layers


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="Stack Flow · 体积切片")
    ap.add_argument("kind", nargs="?", default="neon_tower")
    ap.add_argument("--size", type=int, default=64)
    ap.add_argument("--palette", default="fengshen")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--angles", type=int, default=0, help="烘 8/16/32 方向表")
    ap.add_argument("--out", default="")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)

    if args.list:
        for it in list_kinds():
            print("%-12s %s  %-6s %2d 层" % (it["id"], it["cat"], it["name"], it["layers"]))
        return 0

    t0 = time.time()
    vol, ctx = build(args.kind, args.size, args.palette, args.seed)
    outdir = args.out or os.path.join("assets", "out",
                                      "stack_%s_%d" % (ctx["kind"], ctx["seed"]))
    meta, layers = export(vol, ctx, outdir, angles=args.angles)
    ms = int((time.time() - t0) * 1000)
    print("%s → %s" % (outdir, json.dumps({k: meta[k] for k in
          ("kind", "layers", "colors", "cell")}, ensure_ascii=False)))
    print("耗时 %d ms · %d 层 · %d 色" % (ms, meta["layers"], meta["colors"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())






