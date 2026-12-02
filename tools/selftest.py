#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""环境自检：一条命令看清这台机器能不能跑工作台。

用法：
    python tools/selftest.py
    python tools/selftest.py --log     # 同时写 logs/selftest.log

检查 8 项：Python 依赖 / 调色板与预设 / ComfyUI / RD Flow 权重与节点 /
PixelLab 额度 / 磁盘剩余 / git 状态 / 本地服务端口。

退出码：有 FAIL 返回 1，只有 WARN 返回 0。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

RDFLOW_DEFAULT = (r"D:\AIJarvis\hf_cache\models--Retro-Diffusion--rd-flow-64"
                  r"\snapshots\417cbc4a2719ea016ec2d56c75ee5092dec3985e\rd-flow-64.safetensors")


def load_config():
    try:
        with open(os.path.join(BASE, "config.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def http_json(url, timeout=3, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def check_python():
    try:
        import numpy
        import PIL
        return True, "Python %s · Pillow %s · numpy %s" % (
            sys.version.split()[0], PIL.__version__, numpy.__version__)
    except Exception as e:
        return False, "%s（改用 D:\\AI\\venvs\\pixel-workbench 或 launcher 启动）" % e


def check_assets():
    try:
        import pipeline
        pals = pipeline.load_palettes()
        presets_path = os.path.join(BASE, "presets.json")
        with open(presets_path, "r", encoding="utf-8") as f:
            presets = json.load(f)
        n_p = len(presets) if isinstance(presets, (list, dict)) else 0
        ok = len(pals) >= 10 and n_p >= 1
        return ok, "调色板 %d 套 · 预设 %d 个" % (len(pals), n_p)
    except Exception as e:
        return False, "读取失败：%s" % e


def check_comfy(cfg):
    url = (cfg.get("comfyui_url") or "http://127.0.0.1:8188").rstrip("/")
    try:
        data = http_json(url + "/system_stats", timeout=3)
        dev = (data.get("devices") or [{}])[0]
        free = dev.get("vram_free")
        total = dev.get("vram_total")
        if free and total:
            detail = "已连通 · 显存空闲 %.1f/%.1f GB" % (free / 1024 ** 3, total / 1024 ** 3)
        else:
            detail = "已连通"
        return True, detail
    except Exception as e:
        return False, "连不上 %s（%s）" % (url, e)


def check_rdflow(cfg):
    wf_path = os.path.join(BASE, "workflows", "18-pixel-rdflow64.json")
    if not os.path.exists(wf_path):
        return False, "缺 workflows/18-pixel-rdflow64.json"
    try:
        with open(wf_path, "r", encoding="utf-8") as f:
            wf = json.load(f)
        has_node = any(v.get("class_type") == "RDFlow64Generate" for v in wf.values())
    except Exception as e:
        return False, "工作流读取失败：%s" % e
    weights = cfg.get("rdflow_weights") or RDFLOW_DEFAULT
    if not os.path.exists(weights):
        return False, "缺权重：%s" % weights
    gb = os.path.getsize(weights) / 1024 ** 3
    if not has_node:
        return False, "工作流里没有 RDFlow64Generate 节点"
    return True, "权重 %.2f GB · 节点就绪" % gb


def check_pixellab(cfg):
    token = cfg.get("pixellab_token") or ""
    if not token:
        return None, "未配置 token（云端通道不可用，本地通道不受影响）"
    try:
        data = http_json("https://api.pixellab.ai/v2/balance", timeout=5,
                         headers={"Authorization": "Bearer " + token})
        sub = data.get("subscription") or {}
        cr = data.get("credits") or {}
        parts = []
        if sub.get("total"):
            parts.append("剩余 %s/%s 次" % (int(sub.get("generations") or 0), int(sub.get("total"))))
        if cr.get("usd"):
            parts.append("$%.2f" % float(cr["usd"]))
        return True, " · ".join(parts) or "已配置 Token"
    except Exception as e:
        return None, "查询失败：%s" % e


def check_disk():
    try:
        usage = shutil_disk(BASE)
        free_gb = usage / 1024 ** 3
        return free_gb >= 2, "项目盘剩余 %.1f GB" % free_gb
    except Exception as e:
        return None, "读取失败：%s" % e


def shutil_disk(path):
    import shutil
    return shutil.disk_usage(path).free


def check_git():
    try:
        branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=BASE,
                                capture_output=True, text=True, timeout=5).stdout.strip()
        out = subprocess.run(["git", "status", "--porcelain"], cwd=BASE,
                             capture_output=True, text=True, timeout=5).stdout
        dirty = len([x for x in out.splitlines() if x.strip()])
        return True, "分支 %s · 未提交 %d 项" % (branch or "?", dirty)
    except Exception as e:
        return None, "不是 git 仓库或 git 不可用（%s）" % e


def check_port():
    try:
        with socket.create_connection(("127.0.0.1", 8765), timeout=1):
            return True, "127.0.0.1:8765 已在监听"
    except Exception:
        return None, "未启动（双击 像素工作台.html 或 启动工作台.bat）"


def main():
    cfg = load_config()
    checks = [
        ("1 Python 依赖", check_python),
        ("2 调色板/预设", check_assets),
        ("3 ComfyUI", lambda: check_comfy(cfg)),
        ("4 RD Flow", lambda: check_rdflow(cfg)),
        ("5 PixelLab", lambda: check_pixellab(cfg)),
        ("6 磁盘", check_disk),
        ("7 git", check_git),
        ("8 本地服务", check_port),
    ]
    lines = ["pixel-workbench 自检 · %s" % time.strftime("%Y-%m-%d %H:%M:%S"), ""]
    failed = 0
    for name, fn in checks:
        try:
            ok, detail = fn()
        except Exception as e:
            ok, detail = False, "检查异常：%s" % e
        tag = "PASS" if ok is True else ("WARN" if ok is None else "FAIL")
        if ok is False:
            failed += 1
        lines.append("[%s] %-14s %s" % (tag, name, detail))
    lines += ["", "结论：%s" % ("全部通过" if not failed else "%d 项 FAIL，按上面的提示修" % failed)]
    text = "\n".join(lines)
    print(text)
    if "--log" in sys.argv:
        os.makedirs(os.path.join(BASE, "logs"), exist_ok=True)
        with open(os.path.join(BASE, "logs", "selftest.log"), "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
