"""零模型像素生成器 —— 纯 numpy/PIL，按种子程序化画图，不依赖 ComfyUI / 任何权重。

设计：
  * 每个种类由若干几何图元（椭圆、矩形、胶囊、三角、多边形）叠加出剪影
  * 用自上而下的光照梯度做明暗，再叠少量细节（眼睛、牙、金属高光、木纹）
  * 最后统一走 pipeline 的调色板量化 + 描边，保证与工作台其他产出一致

输出 RGBA，透明底；同 seed 完全可复现。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

import pipeline


# ---------------------------------------------------------------- 几何图元
def _coords(n):
    yy, xx = np.mgrid[0:n, 0:n]
    return (xx + 0.5) / n, (yy + 0.5) / n


def ellipse(xx, yy, cx, cy, rx, ry):
    return ((xx - cx) / max(rx, 1e-6)) ** 2 + ((yy - cy) / max(ry, 1e-6)) ** 2 <= 1.0


def rect(xx, yy, x0, y0, x1, y1):
    return (xx >= x0) & (xx <= x1) & (yy >= y0) & (yy <= y1)


def capsule(xx, yy, x0, y0, x1, y1, r):
    dx, dy = x1 - x0, y1 - y0
    ll = dx * dx + dy * dy
    if ll < 1e-9:
        return ellipse(xx, yy, x0, y0, r, r)
    t = np.clip(((xx - x0) * dx + (yy - y0) * dy) / ll, 0, 1)
    px, py = x0 + t * dx, y0 + t * dy
    return (xx - px) ** 2 + (yy - py) ** 2 <= r * r


def tri(xx, yy, p1, p2, p3):
    def sign(ax, ay, bx, by, cx, cy):
        return (ax - cx) * (by - cy) - (bx - cx) * (ay - cy)
    d1 = sign(xx, yy, *p1, *p2)
    d2 = sign(xx, yy, *p2, *p3)
    d3 = sign(xx, yy, *p3, *p1)
    neg = (d1 < 0) | (d2 < 0) | (d3 < 0)
    pos = (d1 > 0) | (d2 > 0) | (d3 > 0)
    return ~(neg & pos)


def polygon(xx, yy, pts):
    inside = np.zeros(xx.shape, dtype=bool)
    j = len(pts) - 1
    for i in range(len(pts)):
        xi, yi = pts[i]
        xj, yj = pts[j]
        den = yj - yi
        if abs(den) < 1e-12:
            j = i
            continue
        cond = ((yi > yy) != (yj > yy)) & \
               (xx < (xj - xi) * (yy - yi) / den + xi)
        inside ^= cond
        j = i
    return inside


def rrect(xx, yy, x0, y0, x1, y1, r):
    return (rect(xx, yy, x0 + r, y0, x1 - r, y1) | rect(xx, yy, x0, y0 + r, x1, y1 - r) |
            ellipse(xx, yy, x0 + r, y0 + r, r, r) | ellipse(xx, yy, x1 - r, y0 + r, r, r) |
            ellipse(xx, yy, x0 + r, y1 - r, r, r) | ellipse(xx, yy, x1 - r, y1 - r, r, r))


# ---------------------------------------------------------------- 画布
class Art:
    def __init__(self, n, seed):
        self.n = n
        self.rng = np.random.default_rng(seed)
        self.xx, self.yy = _coords(n)
        self.rgb = np.zeros((n, n, 3), dtype=np.float32)
        self.a = np.zeros((n, n), dtype=np.float32)

    def fill(self, mask, color, shade=0.0, grad=0.0):
        """color: (r,g,b) 0..255；shade: 整体明暗；grad: 上下光照梯度强度。"""
        c = np.array(color, dtype=np.float32)
        f = np.ones((self.n, self.n), dtype=np.float32)
        if grad:
            f = 1.0 + grad * (0.5 - self.yy) * 2.0
        c = np.clip(c[None, None, :] * (f * (1.0 + shade))[..., None], 0, 255)
        self.rgb[mask] = c[mask]
        self.a[mask] = 1.0

    def dot(self, x, y, r, color):
        m = ellipse(self.xx, self.yy, x, y, r, r)
        self.rgb[m] = np.array(color, dtype=np.float32)
        self.a[m] = 1.0

    def line(self, x0, y0, x1, y1, w, color, mask_only=None):
        m = capsule(self.xx, self.yy, x0, y0, x1, y1, w)
        if mask_only is not None:
            m &= mask_only
        self.fill(m, color, grad=0.35)

    def img(self):
        arr = np.dstack([self.rgb, self.a * 255.0]).astype(np.uint8)
        return Image.fromarray(arr, "RGBA")


# ---------------------------------------------------------------- 调色辅助
def hsv(h, s, v):
    """极简 HSV -> RGB（0..255），够画素材用。"""
    h = (h % 360) / 60.0
    c = v * s
    x = c * (1 - abs(h % 2 - 1))
    m = v - c
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(h) % 6]
    return (int((r + m) * 255), int((g + m) * 255), int((b + m) * 255))


def skin(hue, sat=0.55, val=0.82, jitter=0.0, rng=None):
    """jitter：色相抖动 ±jitter 度、明度抖动 ±jitter*0.01（5 就是±5°、±0.05）。"""
    if jitter and rng is not None:
        hue = hue + float(rng.uniform(-jitter, jitter))
        val = val + float(rng.uniform(-jitter * 0.006, jitter * 0.012))
    return hsv(hue, sat, min(1.0, max(0.15, val)))


# ---------------------------------------------------------------- 生物
def _eyes(art, x0, x1, y, r, dark, white):
    for x in (x0, x1):
        art.dot(x, y, r, white)
        art.dot(x + r * 0.12, y + r * 0.05, r * 0.55, dark)
        art.dot(x - r * 0.12, y - r * 0.2, r * 0.22, (255, 255, 255))


def gen_slime(art, rng):
    body = ellipse(art.xx, art.yy, 0.5, 0.60, 0.35, 0.30) | \
           ellipse(art.xx, art.yy, 0.5, 0.42, 0.24, 0.22)
    body |= ellipse(art.xx, art.yy, 0.5, 0.72, 0.38, 0.16)
    col = skin(150, 0.55, 0.62, 12, rng)   # 青绿
    art.fill(body, col, grad=0.30)
    # 高光
    hl = ellipse(art.xx, art.yy, 0.38, 0.45, 0.09, 0.07) & body
    art.fill(hl, (255, 255, 255), shade=0.0)
    _eyes(art, 0.42, 0.58, 0.55, 0.055, (20, 25, 30), (240, 245, 250))
    mouth = ellipse(art.xx, art.yy, 0.5, 0.64, 0.075, 0.045)
    art.fill(mouth, (60, 20, 25))
    art.fill(rect(art.xx, art.yy, 0.46, 0.615, 0.54, 0.628) & mouth, (250, 250, 250))
    return body


def gen_ghost(art, rng):
    top = ellipse(art.xx, art.yy, 0.5, 0.36, 0.22, 0.20)
    body = top | rect(art.xx, art.yy, 0.28, 0.36, 0.72, 0.70)
    # 下摆波浪
    for i, x in enumerate(np.linspace(0.28, 0.72, 5)):
        body |= ellipse(art.xx, art.yy, float(x), 0.70, 0.075, 0.075 if i % 2 == 0 else 0.05)
    col = skin(200, 0.25, 0.92, 6, rng)
    art.fill(body, col, grad=0.34)
    _eyes(art, 0.43, 0.57, 0.36, 0.045, (35, 45, 70), (250, 252, 255))
    art.fill(ellipse(art.xx, art.yy, 0.5, 0.46, 0.035, 0.05) & body, (40, 50, 75))
    return body


def gen_bat(art, rng):
    body = ellipse(art.xx, art.yy, 0.5, 0.55, 0.10, 0.12)
    head = ellipse(art.xx, art.yy, 0.5, 0.44, 0.085, 0.075)
    wing_l = tri(art.xx, art.yy, (0.40, 0.50), (0.10, 0.30), (0.14, 0.62)) | \
             tri(art.xx, art.yy, (0.40, 0.52), (0.14, 0.62), (0.34, 0.66))
    wing_r = tri(art.xx, art.yy, (0.60, 0.50), (0.90, 0.30), (0.86, 0.62)) | \
             tri(art.xx, art.yy, (0.60, 0.52), (0.86, 0.62), (0.66, 0.66))
    ears = tri(art.xx, art.yy, (0.44, 0.40), (0.46, 0.30), (0.50, 0.40)) | \
           tri(art.xx, art.yy, (0.56, 0.40), (0.54, 0.30), (0.50, 0.40))
    col = skin(285, 0.45, 0.45, 10, rng)
    art.fill(body | head | ears, col, grad=0.28)
    art.fill(wing_l | wing_r, col, shade=-0.12, grad=0.24)
    art.dot(0.46, 0.44, 0.02, (255, 210, 90))
    art.dot(0.54, 0.44, 0.02, (255, 210, 90))
    art.fill(rect(art.xx, art.yy, 0.47, 0.475, 0.49, 0.49), (250, 250, 250))
    art.fill(rect(art.xx, art.yy, 0.51, 0.475, 0.53, 0.49), (250, 250, 250))
    return body | head | ears | wing_l | wing_r


def gen_mushroom(art, rng):
    stem = rrect(art.xx, art.yy, 0.42, 0.52, 0.58, 0.86, 0.05)
    cap = ellipse(art.xx, art.yy, 0.5, 0.52, 0.34, 0.26)
    cap &= ~(art.yy > 0.54)
    col_cap = skin(0, 0.62, 0.72, 8, rng)
    col_stem = skin(40, 0.18, 0.88, 4, rng)
    art.fill(cap, col_cap, grad=0.30)
    art.fill(stem, col_stem, grad=0.25)
    for (sx, sy, sr) in [(0.38, 0.42, 0.05), (0.55, 0.36, 0.04), (0.64, 0.47, 0.035)]:
        art.fill(ellipse(art.xx, art.yy, sx, sy, sr, sr * 0.8) & cap, (250, 245, 235))
    art.fill(ellipse(art.xx, art.yy, 0.47, 0.60, 0.02, 0.02), (40, 30, 30))
    art.fill(ellipse(art.xx, art.yy, 0.53, 0.60, 0.02, 0.02), (40, 30, 30))
    return cap | stem


def gen_goblin(art, rng):
    head = ellipse(art.xx, art.yy, 0.50, 0.30, 0.115, 0.105)
    ear_l = tri(art.xx, art.yy, (0.395, 0.27), (0.235, 0.20), (0.375, 0.36))
    ear_r = tri(art.xx, art.yy, (0.605, 0.27), (0.765, 0.20), (0.625, 0.36))
    neck = rect(art.xx, art.yy, 0.47, 0.38, 0.53, 0.44)
    torso = rrect(art.xx, art.yy, 0.385, 0.42, 0.615, 0.70, 0.05)
    hip = rect(art.xx, art.yy, 0.40, 0.66, 0.60, 0.72)
    leg_l = capsule(art.xx, art.yy, 0.435, 0.70, 0.415, 0.86, 0.032)
    leg_r = capsule(art.xx, art.yy, 0.565, 0.70, 0.585, 0.86, 0.032)
    arm_l = capsule(art.xx, art.yy, 0.40, 0.46, 0.335, 0.60, 0.028)
    arm_r = capsule(art.xx, art.yy, 0.60, 0.46, 0.675, 0.55, 0.028)
    skin_col = skin(96, 0.42, 0.52, 10, rng)
    cloth = skin(24, 0.38, 0.48, 6, rng)
    art.fill(leg_l | leg_r, skin_col, grad=0.24)
    art.fill(torso | hip, cloth, grad=0.26)
    art.fill(arm_l | arm_r | neck, skin_col, grad=0.24)
    art.fill(head | ear_l | ear_r, skin_col, grad=0.28)
    # 眼睛
    art.dot(0.455, 0.295, 0.024, (250, 240, 190))
    art.dot(0.545, 0.295, 0.024, (250, 240, 190))
    art.dot(0.458, 0.30, 0.011, (25, 25, 30))
    art.dot(0.548, 0.30, 0.011, (25, 25, 30))
    art.fill(rect(art.xx, art.yy, 0.462, 0.345, 0.538, 0.357), (45, 25, 30))   # 嘴
    art.fill(rect(art.xx, art.yy, 0.478, 0.345, 0.487, 0.357), (240, 240, 225))  # 牙
    art.fill(rect(art.xx, art.yy, 0.512, 0.345, 0.521, 0.357), (240, 240, 225))
    # 腰带
    art.fill(rect(art.xx, art.yy, 0.385, 0.60, 0.615, 0.628) & (torso | hip), (85, 55, 35), shade=-0.05)
    # 匕首
    art.line(0.665, 0.62, 0.775, 0.40, 0.014, (205, 212, 225))
    art.fill(rect(art.xx, art.yy, 0.642, 0.60, 0.70, 0.628), (160, 120, 60), shade=0.05)
    art.fill(rect(art.xx, art.yy, 0.663, 0.628, 0.677, 0.665), (105, 70, 42), shade=0.05)
    return head | ear_l | ear_r | torso | hip | leg_l | leg_r | arm_l | arm_r


def gen_skeleton(art, rng):
    skull = ellipse(art.xx, art.yy, 0.5, 0.32, 0.14, 0.13)
    jaw = rrect(art.xx, art.yy, 0.44, 0.40, 0.56, 0.46, 0.02)
    spine = rect(art.xx, art.yy, 0.485, 0.45, 0.515, 0.66)
    ribs = np.zeros_like(skull)
    for y in (0.50, 0.55, 0.60):
        ribs |= (ellipse(art.xx, art.yy, 0.5, y, 0.12, 0.022) & ~rect(art.xx, art.yy, 0.485, 0, 0.515, 1))
    legs = capsule(art.xx, art.yy, 0.50, 0.66, 0.43, 0.84, 0.018) | \
           capsule(art.xx, art.yy, 0.50, 0.66, 0.57, 0.84, 0.018)
    arms = capsule(art.xx, art.yy, 0.47, 0.50, 0.36, 0.62, 0.016) | \
           capsule(art.xx, art.yy, 0.53, 0.50, 0.64, 0.62, 0.016)
    col = skin(45, 0.12, 0.92, 4, rng)
    all_b = skull | jaw | spine | ribs | legs | arms
    art.fill(all_b, col, grad=0.24)
    art.dot(0.44, 0.31, 0.028, (30, 30, 40))
    art.dot(0.56, 0.31, 0.028, (30, 30, 40))
    art.fill(rect(art.xx, art.yy, 0.48, 0.345, 0.52, 0.365), (40, 40, 45))
    for x in (0.465, 0.49, 0.515, 0.54):
        art.fill(rect(art.xx, art.yy, x, 0.425, x + 0.004, 0.45), (60, 60, 65))
    return all_b


# ---------------------------------------------------------------- 道具
def gen_potion(art, rng):
    body = rrect(art.xx, art.yy, 0.34, 0.42, 0.66, 0.86, 0.07)
    neck = rect(art.xx, art.yy, 0.44, 0.24, 0.56, 0.44)
    cork = rrect(art.xx, art.yy, 0.42, 0.18, 0.58, 0.27, 0.02)
    glass = body | neck
    art.fill(glass, (120, 150, 175), shade=0.05, grad=0.22)
    liquid = body & (art.yy > 0.48)
    art.fill(liquid, skin(0, 0.85, 0.85, 6, rng), grad=0.30)
    art.fill(ellipse(art.xx, art.yy, 0.5, 0.49, 0.14, 0.02) & body, (255, 120, 120))
    art.fill(cork, (150, 105, 60), grad=0.3)
    art.fill(rect(art.xx, art.yy, 0.36, 0.60, 0.40, 0.78) & body, (230, 240, 250), shade=-0.1)  # 玻璃反光
    art.fill(rect(art.xx, art.yy, 0.58, 0.62, 0.64, 0.72) & body, (40, 45, 60), shade=0.2)
    return glass


def gen_sword(art, rng):
    blade = rect(art.xx, art.yy, 0.455, 0.10, 0.545, 0.62)
    tip = tri(art.xx, art.yy, (0.455, 0.12), (0.545, 0.12), (0.50, 0.03))
    guard = rrect(art.xx, art.yy, 0.33, 0.62, 0.67, 0.68, 0.02)
    hilt = rect(art.xx, art.yy, 0.47, 0.68, 0.53, 0.80)
    pommel = ellipse(art.xx, art.yy, 0.5, 0.82, 0.05, 0.05)
    art.fill(blade | tip, (205, 215, 230), grad=0.18)
    art.fill(rect(art.xx, art.yy, 0.50, 0.10, 0.512, 0.62) & (blade | tip), (255, 255, 255), shade=0.02)
    art.fill(rect(art.xx, art.yy, 0.455, 0.10, 0.47, 0.62) & (blade | tip), (120, 135, 160), shade=0.1)
    art.fill(guard, (200, 165, 70), grad=0.25)
    art.fill(hilt, (110, 70, 40), grad=0.25)
    art.fill(ellipse(art.xx, art.yy, 0.5, 0.71, 0.018, 0.018), (220, 190, 90))
    art.fill(ellipse(art.xx, art.yy, 0.5, 0.76, 0.018, 0.018), (220, 190, 90))
    art.fill(pommel, (200, 165, 70), grad=0.2)
    return blade | tip | guard | hilt | pommel


def gen_key(art, rng):
    bow = ellipse(art.xx, art.yy, 0.30, 0.45, 0.10, 0.12) & ~ellipse(art.xx, art.yy, 0.30, 0.45, 0.045, 0.06)
    shaft = rect(art.xx, art.yy, 0.38, 0.425, 0.80, 0.475)
    teeth = rect(art.xx, art.yy, 0.70, 0.475, 0.74, 0.58) | rect(art.xx, art.yy, 0.78, 0.475, 0.82, 0.55)
    col = (215, 180, 75)
    art.fill(bow | shaft | teeth, col, grad=0.2)
    art.fill(rect(art.xx, art.yy, 0.40, 0.433, 0.78, 0.442) & (shaft | teeth), (255, 235, 150), shade=0.0)
    art.fill(rect(art.xx, art.yy, 0.40, 0.462, 0.78, 0.470) & (shaft | teeth), (140, 110, 40), shade=0.05)
    return bow | shaft | teeth


def gen_heart(art, rng):
    lobe = ellipse(art.xx, art.yy, 0.36, 0.33, 0.145, 0.145) | \
           ellipse(art.xx, art.yy, 0.64, 0.33, 0.145, 0.145)
    tip = tri(art.xx, art.yy, (0.225, 0.355), (0.775, 0.355), (0.5, 0.92))
    body = lobe | tip
    col = skin(348, 0.80, 0.88, 5, rng)
    art.fill(body, col, grad=0.28)
    art.fill(ellipse(art.xx, art.yy, 0.30, 0.285, 0.045, 0.035) & body, (255, 195, 205), shade=0.0)
    art.fill(ellipse(art.xx, art.yy, 0.355, 0.235, 0.022, 0.018) & body, (255, 240, 245))
    return body


def gen_gem(art, rng):
    top = polygon(art.xx, art.yy, [(0.38, 0.30), (0.62, 0.30), (0.72, 0.46), (0.5, 0.86), (0.28, 0.46)])
    facet = polygon(art.xx, art.yy, [(0.38, 0.30), (0.5, 0.46), (0.28, 0.46)])
    facet2 = polygon(art.xx, art.yy, [(0.62, 0.30), (0.72, 0.46), (0.5, 0.46)])
    art.fill(top, skin(202, 0.78, 0.60, 6, rng), grad=0.20)
    art.fill(facet, (215, 250, 255), shade=0.05)
    art.fill(facet2, (90, 190, 235), shade=0.02)
    art.fill(polygon(art.xx, art.yy, [(0.5, 0.46), (0.5, 0.86), (0.28, 0.46)]), (45, 120, 175), shade=-0.05)
    art.fill(polygon(art.xx, art.yy, [(0.36, 0.36), (0.44, 0.36), (0.40, 0.42)]), (255, 255, 255))
    return top


def gen_coin(art, rng):
    disc = ellipse(art.xx, art.yy, 0.5, 0.5, 0.30, 0.30)
    inner = ellipse(art.xx, art.yy, 0.5, 0.5, 0.24, 0.24)
    art.fill(disc, (190, 150, 45), grad=0.22)
    art.fill(inner, (235, 200, 80), grad=0.20)
    art.fill(ellipse(art.xx, art.yy, 0.5, 0.5, 0.10, 0.13) & inner, (190, 150, 45), shade=0.05)
    art.fill(rect(art.xx, art.yy, 0.47, 0.40, 0.53, 0.60) & inner, (190, 150, 45), shade=0.05)
    art.fill(ellipse(art.xx, art.yy, 0.40, 0.38, 0.05, 0.04), (255, 245, 190), shade=0.0)
    return disc


def gen_chest(art, rng):
    box = rect(art.xx, art.yy, 0.24, 0.50, 0.76, 0.84)
    lid = rrect(art.xx, art.yy, 0.24, 0.30, 0.76, 0.52, 0.10)
    wood = skin(30, 0.45, 0.52, 6, rng)
    art.fill(box | lid, wood, grad=0.25)
    art.fill(rect(art.xx, art.yy, 0.24, 0.50, 0.76, 0.525), (60, 40, 25))
    for x in (0.30, 0.42, 0.54, 0.66):
        art.fill(rect(art.xx, art.yy, x, 0.52, x + 0.012, 0.84), (45, 30, 20), shade=0.05)
    lock = rrect(art.xx, art.yy, 0.46, 0.48, 0.54, 0.60, 0.015)
    art.fill(lock, (210, 175, 70), grad=0.2)
    art.fill(ellipse(art.xx, art.yy, 0.5, 0.535, 0.012, 0.014), (60, 45, 20))
    art.fill(rect(art.xx, art.yy, 0.24, 0.30, 0.76, 0.33), (190, 160, 90), shade=0.0)
    return box | lid | lock


# ---------------------------------------------------------------- 地形（不透明）
def _tex(art, base, variance, rng, freq=6):
    noise = rng.random((art.n, art.n))
    smooth = pipeline.__dict__.get("_blur", None)
    arr = base[None, None, :] + (noise[..., None] * variance)
    art.rgb = np.clip(arr, 0, 255).astype(np.float32)
    art.a = np.ones((art.n, art.n), dtype=np.float32)


def gen_tile(art, rng, kind="stone"):
    n = art.n
    if kind == "brick":
        art.rgb[:] = 0
        art.a[:] = 1
        rows = 8
        for r in range(rows):
            y0, y1 = r / rows, (r + 1) / rows
            offset = 0.0 if r % 2 == 0 else 0.5
            cols = 4
            for c in range(cols + 1):
                x0 = (c - offset) / cols
                x1 = (c + 1 - offset) / cols
                m = rect(art.xx, art.yy, x0 + 0.012, y0 + 0.012, x1 - 0.012, y1 - 0.012)
                base = skin(12, 0.45, 0.55 + float(rng.uniform(-0.06, 0.06)), 0, rng)
                art.fill(m, base, grad=0.10)
        return art.a.astype(bool)
    if kind == "grass":
        base = skin(96, 0.42, 0.40, 8, rng)
        art.rgb[:] = np.array(base, dtype=np.float32)
        art.a[:] = 1
        for _ in range(int(n * 0.9)):
            x = rng.uniform(0, 1)
            y = rng.uniform(0, 1)
            h = rng.uniform(0.02, 0.05)
            col = skin(98, 0.48, 0.34 + float(rng.uniform(0, 0.28)), 0, rng)
            art.line(x, y, x + rng.uniform(-0.02, 0.02), y - h, 0.006, col)
        return art.a.astype(bool)
    if kind == "wood":
        art.rgb[:] = 0
        art.a[:] = 1
        planks = 5
        for i in range(planks):
            x0, x1 = i / planks, (i + 1) / planks
            base = skin(28, 0.44, 0.42 + float(rng.uniform(-0.05, 0.06)), 0, rng)
            art.fill(rect(art.xx, art.yy, x0 + 0.005, 0, x1 - 0.005, 1), base, grad=0.10)
            art.fill(rect(art.xx, art.yy, x1 - 0.008, 0, x1, 1), (40, 25, 15), shade=0.0)
        for _ in range(int(n * 0.5)):
            x = rng.uniform(0, 1); y = rng.uniform(0, 1)
            art.fill(rect(art.xx, art.yy, x, y, x + 0.01, y + 0.004), (60, 40, 25), shade=0.1)
        return art.a.astype(bool)
    if kind == "water":
        base = skin(200, 0.55, 0.45, 5, rng)
        art.rgb[:] = np.array(base, dtype=np.float32)
        art.a[:] = 1
        for i in range(4):
            y = 0.1 + i * 0.22 + float(rng.uniform(-0.03, 0.03))
            art.fill(rect(art.xx, art.yy, 0, y, 1, y + 0.012), (150, 220, 245), shade=0.0)
        return art.a.astype(bool)
    # stone / cobble：错缝铺石块，留出深色灰缝，四边不出界以保证可平铺
    art.rgb[:] = np.array((34, 36, 42), dtype=np.float32)
    art.a[:] = 1
    rows, cols = 4, 4
    for r in range(rows):
        y0, y1 = r / rows, (r + 1) / rows
        off = 0.5 if r % 2 else 0.0
        for c in range(cols + 1):
            x0 = (c - off) / cols
            x1 = (c + 1 - off) / cols
            if x1 <= 0 or x0 >= 1:
                continue
            jx = float(rng.uniform(-0.015, 0.015))
            jy = float(rng.uniform(-0.012, 0.012))
            m = rrect(art.xx, art.yy, max(0.0, x0 + 0.018 + jx), y0 + 0.018 + jy,
                      min(1.0, x1 - 0.018 + jx), y1 - 0.018 + jy, 0.035)
            base = skin(212, 0.10, 0.52 + float(rng.uniform(-0.06, 0.08)), 0, rng)
            art.fill(m, base, grad=0.16)
            art.fill(m & rect(art.xx, art.yy, 0, y0 + 0.02, 1, y0 + 0.035), (150, 158, 172), shade=0.02)
            art.fill(m & rect(art.xx, art.yy, 0, y1 - 0.05, 1, y1 - 0.03), (45, 47, 55), shade=0.0)
    for _ in range(int(n * 0.15)):
        x, y = rng.uniform(0, 1), rng.uniform(0, 1)
        art.fill(rect(art.xx, art.yy, x, y, x + 0.008, y + 0.004), (120, 126, 140), shade=0.05)
    return art.a.astype(bool)


# ---------------------------------------------------------------- 组装 + 出图
KINDS = {
    "slime": ("生物", "史莱姆", gen_slime), "ghost": ("生物", "幽灵", gen_ghost),
    "bat": ("生物", "蝙蝠", gen_bat), "mushroom": ("生物", "蘑菇怪", gen_mushroom),
    "goblin": ("生物", "哥布林", gen_goblin), "skeleton": ("生物", "骷髅", gen_skeleton),
    "potion": ("道具", "药水", gen_potion), "sword": ("道具", "长剑", gen_sword),
    "key": ("道具", "钥匙", gen_key), "heart": ("道具", "红心", gen_heart),
    "gem": ("道具", "宝石", gen_gem), "coin": ("道具", "金币", gen_coin),
    "chest": ("道具", "宝箱", gen_chest),
}
TILE_KINDS = {"brick": "砖墙", "grass": "草地", "stone": "石板", "wood": "木板", "water": "水面"}


def generate(kind="slime", size=64, palette="endesga32", seed=0, outline=True, tile=False):
    """返回 (RGBA Image, 实际 kind)。"""
    n = max(16, min(192, int(size)))
    art = Art(n, int(seed))
    if kind in TILE_KINDS:
        gen_tile(art, art.rng, kind)
        im = art.img().convert("RGBA")
        colors = pipeline.PALETTES.get(palette, pipeline.PALETTES["endesga32"])["colors"]
        rgb = pipeline._map_to_palette(im, colors, 0.0)
        rgb = rgb.convert("RGBA")
        rgb.putalpha(255)
        return rgb, kind
    if kind not in KINDS:
        kind = "slime"
    KINDS[kind][2](art, art.rng)
    im = art.img()
    # 透明底 + 轻微内缩留边
    alpha = np.array(im.getchannel("A"))
    if alpha.max() == 0:
        return im, kind
    ys, xs = np.where(alpha > 0)
    pad = max(1, int(round(n * 0.04)))
    x0, x1 = max(0, xs.min() - pad), min(n, xs.max() + pad + 1)
    y0, y1 = max(0, ys.min() - pad), min(n, ys.max() + pad + 1)
    im = im.crop((x0, y0, x1, y1))
    canvas = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((n - im.width) // 2, (n - im.height) // 2))
    colors = pipeline.PALETTES.get(palette, pipeline.PALETTES["endesga32"])["colors"]
    rgb = pipeline._map_to_palette(canvas, colors, 0.0).convert("RGBA")
    rgb.putalpha(canvas.getchannel("A"))
    rgb = pipeline.binarize_alpha(rgb, 128)
    if outline:
        darkest = min(colors, key=lambda c: sum(pipeline.hex_to_rgb(c)))
        rgb = pipeline.add_outline(rgb, darkest, 1)
    return rgb, kind
