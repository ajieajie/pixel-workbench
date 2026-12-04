"""
像素素材工作台 · 本地服务
启动：python server.py  （然后浏览器打开 http://127.0.0.1:8765）

提供：
  · ComfyUI / PixelLab / Pollinations 三条生成通道
  · 后处理流水线（去背 / 裁剪 / 量化 / 抖动 / 去杂点 / 描边 / 放大）
  · 精灵表拼接 + atlas 导出
  · 本地素材库扫描
"""
from __future__ import annotations

import base64
import csv
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

import numpy as np
from PIL import Image

import pipeline
import quality
import sprite_anim

BASE = os.path.dirname(os.path.abspath(__file__))
ASSET_DIR = os.path.join(BASE, "assets")
TOOLS_DIR = os.path.join(BASE, "tools")
for sub in ("gen", "out", "sheet", "refs"):
    os.makedirs(os.path.join(ASSET_DIR, sub), exist_ok=True)

CONFIG_PATH = os.path.join(BASE, "config.json")
HTML_NAME = "像素工作台.html"
PORT = 8765
STACK_LAST = {"ms": 0, "kind": ""}


def read_version():
    try:
        with open(os.path.join(BASE, "VERSION"), "r", encoding="utf-8") as f:
            return f.read().strip() or "1.4.0"
    except Exception:
        return "1.4.0"


VERSION = read_version()

DEFAULT_CONFIG = {
    "comfyui_url": "http://127.0.0.1:8188",
    "pixellab_token": "",
    "comfy_ckpt": "SSD-1B.safetensors",
    "comfy_lora": "pixel_art_xl.safetensors",
    "comfy_lora_strength": 0.85,
    "comfy_steps": 28,
    "comfy_cfg": 7.0,
    "comfy_width": 768,
    "comfy_height": 768,
    "pollinations_model": "flux",
}


# ------------------------------------------------------------------ 配置
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    # 环境变量优先
    if os.environ.get("PIXELLAB_TOKEN"):
        cfg["pixellab_token"] = os.environ["PIXELLAB_TOKEN"]
    return cfg


def save_config(patch):
    cfg = load_config()
    cfg.update(patch or {})
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


# ------------------------------------------------------------------ 任务队列
JOBS = {}
JOBS_LOCK = threading.Lock()


def new_job(kind, total=1):
    jid = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[jid] = {"id": jid, "kind": kind, "state": "running", "total": total,
                     "done": 0, "images": [], "failures": [], "error": None, "msg": "排队中",
                     "cancel": False, "prompt_id": None, "t0": time.time()}
    return jid


def job_update(jid, **kw):
    with JOBS_LOCK:
        if jid in JOBS:
            JOBS[jid].update(kw)


def job_get(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        return dict(j) if j else None


def job_cancelled(jid):
    with JOBS_LOCK:
        return bool(jid in JOBS and JOBS[jid].get("cancel"))


def cancel_job(jid):
    """标记取消；若是 ComfyUI 任务，同时中断采样并清除待执行队列项。"""
    j = job_get(jid)
    if not j:
        raise ValueError("任务不存在或服务已重启")
    if j.get("state") not in ("running", "cancelling"):
        return j
    job_update(jid, cancel=True, state="cancelling", msg="正在取消…")
    if j.get("kind") == "generate":
        try:
            host = load_config()["comfyui_url"].rstrip("/")
            if j.get("prompt_id"):
                http_json(host + "/interrupt", payload={}, timeout=4)
                http_json(host + "/queue", payload={"delete": [j["prompt_id"]]}, timeout=4)
        except Exception:
            # 本地取消标记仍然有效；ComfyUI 已结束时无需强制报错。
            pass
    return job_get(jid)


# ------------------------------------------------------------------ 工具
def safe_path(rel):
    """把相对路径限制在 ASSET_DIR 内。兼容 'assets/gen/x.png' 与 'gen/x.png' 两种写法。"""
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if rel.startswith("assets/"):
        rel = rel[len("assets/"):]
    p = os.path.normpath(os.path.join(ASSET_DIR, rel))
    try:
        if os.path.commonpath([os.path.normcase(p), os.path.normcase(os.path.normpath(ASSET_DIR))]) != os.path.normcase(os.path.normpath(ASSET_DIR)):
            raise ValueError("路径越界")
    except ValueError:
        raise ValueError("路径越界")
    return p


def rel_url(p):
    return "/" + os.path.relpath(p, BASE).replace("\\", "/")


def load_any(src):
    """src 支持：assets 相对路径 / 绝对路径 / data:base64。"""
    if not src:
        raise ValueError("缺少图片")
    if src.startswith("data:"):
        b64 = src.split(",", 1)[1]
        return pipeline.open_image(base64.b64decode(b64))
    if os.path.isabs(src):
        return pipeline.open_image(src)
    return pipeline.open_image(safe_path(src))


def save_png(im, sub="out", name=None):
    sub_dir = os.path.join(ASSET_DIR, sub)
    os.makedirs(sub_dir, exist_ok=True)
    if not name:
        name = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
    if not name.lower().endswith(".png"):
        name += ".png"
    path = os.path.join(sub_dir, name)
    im.save(path, format="PNG", optimize=True)
    return path


def write_quality_report(image_path, q, cfg=None, src=None):
    """与成品同名的 .quality.json，便于调参前后 diff。"""
    rep = {"version": VERSION, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "src": src, "cfg": cfg or {}, "quality": q}
    rp = os.path.splitext(image_path)[0] + ".quality.json"
    try:
        with open(rp, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return rp


def quality_batch_csv(rows):
    """批量体检表落 CSV（UTF-8-SIG，Excel 直接开不转码）。"""
    name = "quality_" + time.strftime("%Y%m%d_%H%M%S") + ".csv"
    path = os.path.join(ASSET_DIR, "out", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["文件", "结果", "尺寸", "用色", "越界", "半透明", "描边%", "网格", "空洞%", "警告"])
        for r in rows:
            q = r.get("rules") or {}
            size = r.get("size") or [0, 0]
            w.writerow([r.get("name") or r.get("src"), "PASS" if r.get("pass") else "FAIL",
                        "%dx%d" % (size[0], size[1]), r.get("colors", ""),
                        r.get("off_palette", ""), r.get("semi_alpha", ""),
                        q.get("outline_ratio", ""), q.get("block_scale", ""),
                        q.get("holes_pct", ""), "；".join(r.get("warnings") or [])])
    return path


# ------------------------------------------------------------------ 用量台账
USAGE_PATH = os.path.join(ASSET_DIR, "out", "usage.json")
USAGE_LOCK = threading.Lock()
USAGE_MAX = 500
BACKEND_LABEL = {
    "comfyui": "ComfyUI 本地", "pixellab": "PixelLab", "pollinations": "Pollinations",
    "pool": "API 池", "pixelmon": "PixelMon 本地", "code": "程序化绘制",
    "rdflow": "RD Flow 64",
}


def usage_load():
    try:
        with open(USAGE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "records": []}


def usage_save(data):
    os.makedirs(os.path.dirname(USAGE_PATH), exist_ok=True)
    tmp = USAGE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, USAGE_PATH)


def usage_append(rec):
    with USAGE_LOCK:
        data = usage_load()
        recs = data["records"]
        recs.append(rec)
        data["records"] = recs[-USAGE_MAX:]
        usage_save(data)


def usage_public():
    recs = usage_load()["records"]
    agg = {}
    for r in recs:
        k = r.get("backend") or "?"
        a = agg.setdefault(k, {"backend": k, "label": BACKEND_LABEL.get(k, k),
                               "calls": 0, "ok": 0, "fail": 0, "elapsed": 0.0})
        a["calls"] += 1
        a["ok"] += int(r.get("ok") or 0)
        a["fail"] += int(r.get("fail") or 0)
        a["elapsed"] += float(r.get("elapsed") or 0)
    providers = []
    for a in agg.values():
        a["avg_elapsed"] = round(a["elapsed"] / max(1, a["calls"]), 2)
        a.pop("elapsed", None)
        providers.append(a)
    providers.sort(key=lambda x: -x["calls"])
    return {"ok": True, "total": len(recs),
            "ok_count": sum(int(r.get("ok") or 0) for r in recs),
            "fail_count": sum(int(r.get("fail") or 0) for r in recs),
            "providers": providers, "recent": list(reversed(recs[-15:])),
            "path": os.path.relpath(USAGE_PATH, BASE).replace("\\", "/")}


def http_json(url, payload=None, headers=None, timeout=60, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


PL_CACHE = {"at": 0, "msg": "已配置 Token", "quota": None, "loading": False}


def pixellab_balance(token):
    """后台线程刷新额度，绝不阻塞 /api/status（上游偶发要 5 秒以上）。"""
    now = time.time()
    if now - PL_CACHE["at"] >= 120 and not PL_CACHE["loading"]:
        PL_CACHE["loading"] = True

        def work():
            msg, quota = "已配置 Token", None
            try:
                raw = http_bytes("https://api.pixellab.ai/v2/balance",
                                 headers={"Authorization": "Bearer " + token}, timeout=8)
                d = json.loads(raw.decode("utf-8", "ignore"))
                sub = d.get("subscription") or {}
                if sub.get("total"):
                    quota = {"left": sub.get("generations"), "total": sub.get("total"),
                             "status": sub.get("status")}
                    msg = "剩余 %s/%s 次" % (int(sub.get("generations") or 0), int(sub.get("total")))
                cr = d.get("credits") or {}
                if cr.get("usd"):
                    msg += "（$%.2f）" % float(cr["usd"])
            except Exception as e:
                msg = "已配置 Token（额度查询失败：%s）" % type(e).__name__
            PL_CACHE.update({"at": time.time(), "msg": msg, "quota": quota, "loading": False})

        threading.Thread(target=work, daemon=True).start()
    return PL_CACHE["msg"], PL_CACHE["quota"]


def http_bytes(url, payload=None, headers=None, timeout=180):
    data = json.dumps(payload).encode() if payload is not None else None
    h = dict(headers or {})
    if data is not None and not any(k.lower() == "content-type" for k in h):
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "ignore").strip()[:400]
        except Exception:
            pass
        raise RuntimeError("HTTP %s %s%s" % (e.code, e.reason, ("：" + detail) if detail else "")) from None


# ------------------------------------------------------------------ ComfyUI
COMFY_WF_STYLE = {
    "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "{ckpt}"}},
    "2": {"class_type": "LoraLoader", "inputs": {
        "model": ["1", 0], "clip": ["1", 1], "lora_name": "{lora}",
        "strength_model": "{ls}", "strength_clip": "{ls}"}},
}

NEG_DEFAULT = ("blurry, realistic, photo, 3d render, watermark, text, lowres, "
               "scenery, background, ground, rocks, sky, multiple characters")


def build_comfy_workflow(prompt, negative, width, height, seed, steps, cfg,
                         ckpt, lora, lora_strength, filename_prefix="wb"):
    wf = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": negative or NEG_DEFAULT, "clip": ["1", 1]}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}},
        "6": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
            "sampler_name": "euler", "scheduler": "normal",
            "positive": ["3", 0], "negative": ["4", 0],
            "latent_image": ["5", 0], "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
        "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": filename_prefix}},
    }
    if lora and lora not in ("", "none"):
        wf["2"] = {"class_type": "LoraLoader", "inputs": {
            "model": ["1", 0], "clip": ["1", 1], "lora_name": lora,
            "strength_model": float(lora_strength), "strength_clip": float(lora_strength)}}
        wf["3"]["inputs"]["clip"] = ["2", 1]
        wf["4"]["inputs"]["clip"] = ["2", 1]
        wf["6"]["inputs"]["model"] = ["2", 0]
    return wf


def comfy_run(wf, jid=None, timeout=300, skip_preview=True):
    """提交任意 API 工作流并轮询到出图；返回本地保存的图片路径列表。"""
    cfgroot = load_config()
    host = cfgroot["comfyui_url"].rstrip("/")
    with JOBS_LOCK:
        client_id = JOBS.get(jid, {}).get("client", uuid.uuid4().hex[:8]) if jid else uuid.uuid4().hex[:8]
    r = http_json(host + "/prompt", {"prompt": wf, "client_id": client_id}, timeout=30)
    pid = r["prompt_id"]
    if jid:
        job_update(jid, prompt_id=pid, msg="已提交 ComfyUI，等待采样…")

    t0 = time.time()
    while time.time() - t0 < timeout:
        if jid and job_cancelled(jid):
            raise InterruptedError("用户已取消生成")
        time.sleep(1.5)
        try:
            h = http_json(host + "/history/" + pid, timeout=20)
        except Exception:
            continue
        if pid in h:
            outs = h[pid].get("outputs", {})
            imgs = [i for n in outs.values() for i in n.get("images", [])]
            if skip_preview:
                imgs = [i for i in imgs if "preview" not in (i.get("filename") or "").lower()]
            if not imgs:
                if jid and job_cancelled(jid):
                    raise InterruptedError("用户已取消生成")
                raise RuntimeError("生成结果为空")
            paths = []
            for item in imgs:
                q = urllib.parse.urlencode({"filename": item["filename"],
                                            "subfolder": item.get("subfolder", ""),
                                            "type": item.get("type", "output")})
                raw = http_bytes(host + "/view?" + q, timeout=60)
                im = pipeline.open_image(raw)
                paths.append(save_png(im, "gen", "gen_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4]))
            return paths
        if jid:
            queue = None
            try:
                queue = http_json(host + "/queue", timeout=10)
            except Exception:
                pass
            if queue:
                running = len(queue.get("queue_running", []))
                job_update(jid, msg="ComfyUI 生成中（队列 %d）…" % running)
    raise TimeoutError("ComfyUI 生成超时")


def comfy_generate(prompt, negative, width, height, seed, steps, cfg, ckpt, lora, ls, jid=None):
    wf = build_comfy_workflow(prompt, negative, width, height, seed, steps, cfg, ckpt, lora, ls)
    return comfy_run(wf, jid)[0]


# ------------------------------------------------------------------ RD Flow 64
RD_WF_PATH = os.path.join(BASE, "workflows", "18-pixel-rdflow64.json")
RD_CAPTION_TAIL = (" A single pixel art game sprite, full body, front view, centered, standing pose, "
                   "plain transparent background, flat shading, one dark outline throughout, "
                   "limited palette, crisp square pixels, no text, no frame, no extra characters.")


def rdflow_caption(prompt):
    p = (prompt or "").strip()
    if not p:
        return p
    words = len(p.split())
    return p if (len(p) >= 600 or words >= 80) else p + RD_CAPTION_TAIL


def palette_hex_string(name):
    """把调色板名转成 RD Flow 要的空格分隔 hex 串；未知名称按原串透传。"""
    if name and "#" in name:
        return name
    pal = pipeline.PALETTES.get(name or "") or pipeline.PALETTES.get("endesga32") or {}
    cols = list(pal.get("colors") or [])[:24]
    return " ".join(c if c.startswith("#") else "#" + c for c in cols)


def rdflow_node(wf):
    for nid, node in wf.items():
        if node.get("class_type") == "RDFlow64Generate":
            return nid
    return None


def build_rdflow_workflow(prompt, palette="", seed=1, steps=16, guidance=4.0,
                          batch_size=1, background="transparent"):
    with open(RD_WF_PATH, "r", encoding="utf-8") as f:
        wf = json.load(f)
    rid = rdflow_node(wf)
    if not rid:
        raise RuntimeError("18 号工作流里找不到 RDFlow64Generate 节点")
    inp = wf[rid]["inputs"]
    inp["caption"] = rdflow_caption(prompt)
    inp["seed"] = int(seed) & 0xFFFFFFFF
    inp["steps"] = max(4, min(40, int(steps)))
    inp["guidance"] = max(1.0, min(10.0, float(guidance)))
    inp["batch_size"] = max(1, min(4, int(batch_size)))
    inp["background"] = "transparent" if background == "transparent" else "opaque"
    pal = palette_hex_string(palette)
    if pal:
        inp["palette"] = pal
    return wf


def rdflow_generate(prompt, palette, seed, steps, guidance, jid=None, background="transparent"):
    wf = build_rdflow_workflow(prompt, palette, seed, steps, guidance, 1,
                               background or "transparent")
    return comfy_run(wf, jid, timeout=420, skip_preview=True)


def rdflow_status():
    cfgroot = load_config()
    w = cfgroot.get("rdflow_weights") or ""
    file_ok = bool(w and os.path.isfile(w))
    node_ok, comfy_ok = False, False
    try:
        info = http_json(cfgroot["comfyui_url"].rstrip("/") + "/object_info/RDFlow64Generate", timeout=5)
        comfy_ok = True
        node_ok = isinstance(info, dict) and bool(info)
    except Exception:
        pass
    gb = round(os.path.getsize(w) / 1024 ** 3, 2) if file_ok else 0
    if not file_ok:
        msg = "权重缺失：检查设置里的 rdflow_weights"
    elif not comfy_ok:
        msg = "权重 %.2fGB 就绪；ComfyUI 未连接" % gb
    elif not node_ok:
        msg = "权重 %.2fGB 就绪；节点未注册（重启 ComfyUI）" % gb
    else:
        msg = "权重 %.2fGB · 节点就绪" % gb
    return {"ok": file_ok and node_ok, "file": file_ok, "node": node_ok,
            "comfy": comfy_ok, "weights": w, "size_gb": gb, "msg": msg}


# ---------------------------------------------------------------- Stack Flow
def stack_status():
    """Stack Flow 自检：只查模块、调色板、输出目录，刻意不碰 ComfyUI。"""
    try:
        import stack_flow
        n = len(stack_flow.KINDS)
    except Exception as e:
        return {"ok": False, "kinds": 0, "palettes": 0, "msg": "模块不可用：%s" % e}
    out = os.path.join(ASSET_DIR, "out")
    writable = False
    try:
        os.makedirs(out, exist_ok=True)
        probe = os.path.join(out, ".stack_write_test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        writable = True
    except Exception:
        pass
    msg = "%d 种配方 · %d 套调色板 · 毫秒级" % (n, len(pipeline.PALETTES))
    if not writable:
        msg += " · 输出目录不可写"
    return {"ok": writable, "kinds": n, "palettes": len(pipeline.PALETTES),
            "writable": writable, "last_ms": STACK_LAST.get("ms", 0),
            "last_kind": STACK_LAST.get("kind", ""), "msg": msg}


def stack_kinds_public():
    import stack_flow
    return {"ok": True, "items": stack_flow.list_kinds()}


def stack_dir_meta(rel):
    """读 stack.json；rel 是相对 BASE 的目录。"""
    d = safe_path(rel)
    with open(os.path.join(d, "stack.json"), "r", encoding="utf-8") as f:
        meta = json.load(f)
    return d, meta


def run_stack(jid, req):
    """体素 → 切片 → 预览/方向表；零模型、零显存。"""
    t0 = time.time()
    results, failures = [], []
    kind = str(req.get("kind") or "neon_tower")
    cell = max(16, min(128, int(req.get("cell") or 64)))
    palette = str(req.get("palette") or "fengshen")
    angles = int(req.get("angles") if req.get("angles") is not None else 16)
    angles = 0 if angles <= 0 else max(4, min(64, angles))
    squash = float(req.get("squash") or 0.75)
    count = max(1, min(8, int(req.get("count", 1))))
    seed0 = int(req.get("seed", -1))
    if seed0 < 0:
        seed0 = int(np.random.randint(0, 2 ** 31 - 1))
    job_update(jid, total=count)
    try:
        import stack_flow
        for i in range(count):
            if job_cancelled(jid):
                raise InterruptedError("用户已取消生成")
            seed = seed0 + i
            job_update(jid, msg="构建体素 %d/%d · %s" % (i + 1, count, kind))
            vol, ctx = stack_flow.build(kind, cell, palette, seed)
            job_update(jid, msg="切片 %d 层 …" % vol.height)
            name = "stack_%s_%d" % (ctx["kind"], seed)
            outdir = os.path.join(ASSET_DIR, "out", name)
            meta, layers = stack_flow.export(vol, ctx, outdir, angles=angles)
            if angles:
                job_update(jid, msg="烘焙 %d 方向 …" % angles)
            q = quality.check_stack(outdir)
            preview = os.path.join(outdir, "preview.png")
            rel_dir = os.path.relpath(outdir, BASE).replace("\\", "/")
            item = {
                "path": os.path.relpath(preview, BASE).replace("\\", "/"),
                "url": rel_url(preview),
                "seed": seed, "w": cell, "h": cell, "kind": "stack",
                "stack": {
                    "dir": rel_dir, "layers": meta["layers"], "colors": meta["colors"],
                    "palette": meta["palette"], "angles": angles,
                    "squash": squash, "pivot": meta["pivot"],
                    "sheet": rel_url(os.path.join(outdir, "sheet.png")) if angles else "",
                    "atlas": "sheet.json" if angles else "",
                    "cell": meta["cell"],
                    "name": ctx["name"],
                },
                "quality": q,
            }
            results.append(item)
            job_update(jid, done=i + 1, images=results, failures=failures)
        if not results:
            raise RuntimeError("全部生成失败：" + (failures[0]["error"] if failures else "未知错误"))
        took = int((time.time() - t0) * 1000 / max(1, len(results)))
        STACK_LAST.update({"ms": took, "kind": kind})
        job_update(jid, state="done", msg="完成 %d 件 · 平均 %d ms/件" % (len(results), took),
                   images=results, failures=failures)
    except InterruptedError as e:
        job_update(jid, state="cancelled", error=None, msg=str(e))
    except Exception as e:
        traceback.print_exc()
        job_update(jid, state="error", error=str(e), msg=str(e))
    finally:
        try:
            usage_append({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "backend": "stack", "provider": "",
                "prompt": "%s/%d" % (kind, cell), "size": "%dx%d" % (cell, cell),
                "count": len(results) + len(failures),
                "ok": len(results), "fail": len(failures),
                "elapsed": round(time.time() - t0, 2),
            })
        except Exception:
            traceback.print_exc()


def run_warmup(jid):
    t0 = time.time()
    try:
        job_update(jid, msg="加载 RD Flow 权重并跑一张 4 步小图…")
        wf = build_rdflow_workflow("pixel art slime monster, game sprite", "", 1, 4, 3.0, 1, "transparent")
        paths = comfy_run(wf, jid, timeout=600, skip_preview=True)
        for p in paths:
            try:
                os.remove(p)
            except Exception:
                pass
        job_update(jid, state="done", msg="RD Flow 已预热，耗时 %.1fs，模型已常驻" % (time.time() - t0))
    except Exception as e:
        traceback.print_exc()
        job_update(jid, state="error", error=str(e), msg=str(e))


# ------------------------------------------------------------------ PixelLab
def pixellab_generate(prompt, width, height, no_bg, token):
    if not token:
        raise RuntimeError("未配置 PixelLab API Token（在设置里填写）")
    payload = {
        "description": prompt,
        "image_size": {"width": int(width), "height": int(height)},
        "no_background": bool(no_bg),
        "detail": "highly detailed",
    }
    raw = http_bytes("https://api.pixellab.ai/v2/create-image-pixen",
                     payload=payload,
                     headers={"Authorization": "Bearer " + token},
                     timeout=180)
    data = json.loads(raw.decode("utf-8", "ignore"))
    img = data.get("image") or {}
    if isinstance(img, dict) and img.get("base64"):
        im = pipeline.open_image(base64.b64decode(img["base64"]))
        return im
    if isinstance(img, dict) and img.get("url"):
        return pipeline.open_image(http_bytes(img["url"], timeout=60))
    if data.get("images"):
        b = data["images"][0]
        if isinstance(b, str):
            return pipeline.open_image(base64.b64decode(b))
        if isinstance(b, dict) and b.get("base64"):
            return pipeline.open_image(base64.b64decode(b["base64"]))
    raise RuntimeError("PixelLab 返回格式未识别: " + json.dumps(data)[:300])


# ------------------------------------------------------------------ Pollinations
def pollinations_generate(prompt, width, height, seed, model="flux"):
    q = urllib.parse.quote(prompt)
    params = {"width": int(width), "height": int(height),
              "seed": int(seed), "model": model, "nologo": "true"}
    url = "https://image.pollinations.ai/prompt/%s?%s" % (q, urllib.parse.urlencode(params))
    raw = http_bytes(url, timeout=180)
    return pipeline.open_image(raw)


# ------------------------------------------------------------------ 免费 API 池
POOL_DEFAULT = ""
PIXEL_API = ""
POOL_USABLE = ["spriteai", "pixellab", "meowa", "freeai", "aihorde"]


def pixel_api_path():
    """API 池调用脚本由 config.json 的 pixel_api_script 指定；未配置则功能不可用。"""
    return load_config().get("pixel_api_script") or PIXEL_API


def load_pool():
    cfgroot = load_config()
    path = cfgroot.get("api_pool_path") or POOL_DEFAULT
    if not os.path.exists(path):
        return {"providers": {}, "usage_order": [], "usage_order_general": [],
                "fallback_rule": "", "path": path, "exists": False}
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {"providers": raw.get("providers") or {},
            "usage_order": raw.get("usage_order") or [],
            "usage_order_general": raw.get("usage_order_general") or [],
            "fallback_rule": raw.get("fallback_rule", ""),
            "path": path, "exists": True}


def pool_public():
    """给前端看的脱敏视图：只回 key 掩码，不回明文。"""
    pool = load_pool()
    rows = []
    for pid, p in pool["providers"].items():
        key = p.get("key") or ""
        rows.append({
            "id": pid,
            "usable": pid in POOL_USABLE,
            "key_mask": (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("已配置" if key else "免 key"),
            "base": p.get("base", ""),
            "kind": p.get("kind", ""),
            "status": p.get("status", ""),
            "notes": p.get("notes", ""),
            "docs": p.get("docs", ""),
        })
    return {"ok": True, "exists": pool["exists"], "path": pool["path"],
            "providers": rows, "usage_order": pool["usage_order"],
            "usage_order_general": pool["usage_order_general"],
            "chain": pool_chain("auto"),
            "fallback_rule": pool["fallback_rule"]}


def pool_chain(provider):
    pool = load_pool()
    provs = pool["providers"]
    order = (pool["usage_order"] or []) + (pool["usage_order_general"] or [])
    chain = [p for p in order if p in POOL_USABLE and (provs.get(p, {}).get("status") != "excluded")]
    if provider and provider != "auto":
        chain = [provider]
    seen, out = set(), []
    for p in chain + ["freeai", "aihorde"]:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def pool_generate(prompt, size, provider="auto", jid=None):
    """按降级链调用 pixel_api.py（复用它的密钥/异步/用量记录），返回 (im, provider)。"""
    api = pixel_api_path()
    if not api:
        raise RuntimeError("未配置 API 池脚本：请在 config.json 设置 pixel_api_script")
    if not os.path.exists(api):
        raise RuntimeError("找不到 %s" % api)
    errs = []
    for p in pool_chain(provider):
        if job_cancelled(jid):
            raise InterruptedError("用户已取消生成")
        job_update(jid, msg="API 池：尝试 %s…" % p)
        stamp = time.strftime("%H%M%S")
        outdir = os.path.join(BASE, "assets", "gen", "pool_%s_%s_%s" % (p, stamp, uuid.uuid4().hex[:4]))
        os.makedirs(outdir, exist_ok=True)
        cmd = [sys.executable, api, "-p", p, "-t", prompt,
               "--size", str(int(size)), "--out", outdir]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=300)
        except subprocess.TimeoutExpired:
            errs.append("%s: 超时 300s" % p)
            continue
        if proc.returncode != 0:
            tail = (proc.stdout or "")[-180:] + (proc.stderr or "")[-180:]
            errs.append("%s: %s" % (p, tail.strip().replace("\n", " ")[:260]))
            continue
        pngs = []
        for root, _, files in os.walk(outdir):
            for fn in files:
                if fn.lower().endswith(".png"):
                    fp = os.path.join(root, fn)
                    pngs.append((os.path.getmtime(fp), fp))
        if not pngs:
            errs.append("%s: 没有产出 PNG（%s）" % (p, (proc.stdout or "")[-160:].strip()))
            continue
        pngs.sort()
        im = pipeline.open_image(pngs[-1][1])
        return im, p
    raise RuntimeError("API 池全部失败：" + ("；".join(errs) if errs else "无可用通道"))


# ------------------------------------------------------------ pixelmon CLI 通道
PX_DIR = os.path.join(BASE, "vendor", "pixelmon")
PX_SCRIPT = os.path.join(PX_DIR, "pixelmon.py")

def _px_env():
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    e["PYTHONUTF8"] = "1"
    return e

_PX_PALETTES = None


def _norm(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def pixelmon_palettes():
    """解析 pixelmon --list-palettes，缓存 {规范化名: CLI 里的显示名}。"""
    global _PX_PALETTES
    if _PX_PALETTES is not None:
        return _PX_PALETTES
    _PX_PALETTES = {}
    try:
        out = subprocess.run([sys.executable, PX_SCRIPT, "--list-palettes"],
                             cwd=PX_DIR, capture_output=True, text=True,
                             timeout=45, encoding="utf-8", errors="replace").stdout
        for line in out.splitlines():
            if not line.startswith("  ") or not line.strip():
                continue
            name = line.strip().split("  ")[0].strip()
            if name and name != "none":
                _PX_PALETTES[_norm(name)] = name
    except Exception:
        traceback.print_exc()
    return _PX_PALETTES


def pixelmon_generate(prompt, size, palette_key, seed, steps, ckpt, lora, jid, style=None, opts=None):
    """调用 vendor\\pixelmon\\pixelmon.py，返回出图 Image。"""
    from PIL import Image
    pal = pixelmon_palettes()
    cli_palette = "none"
    for cand in (palette_key, _norm(palette_key or "")):
        if cand and _norm(cand) in pal:
            cli_palette = pal[_norm(cand)]
            break
    tmp = os.path.join(ASSET_DIR, "gen", "_px_tmp")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    cmd = [sys.executable, PX_SCRIPT, prompt,
           "--server", str(load_config().get("comfyui_url", "127.0.0.1:8188")).replace("http://", "").replace("https://", ""),
           "--base", ckpt or "SSD-1B.safetensors",
           "--lora", lora or "pixel_art_xl.safetensors",
           "--palette", cli_palette,
           "--size", "128",
           "--out", str(int(size)),
           "--steps", str(max(8, min(40, int(steps)))),
           "--seed", str(int(seed)),
           "--output-to", tmp,
           "--no-open"]
    if style:
        cmd += ["--style", style]

    # --- 像素后处理：与 CLI 同名参数一一对应（v4 对照里验证过的组合）---
    opts = opts or {}

    def _px_path(key, label):
        raw = (opts.get(key) or "").strip().strip('"')
        if not raw:
            return None
        p = raw if os.path.isabs(raw) else os.path.join(BASE, raw)
        if not os.path.isfile(p):
            raise ValueError("%s不存在：%s" % (label, raw))
        return p

    init = _px_path("init", "基底图")
    if init:
        dn = max(0.05, min(1.0, float(opts.get("denoise") or 0.35)))
        cmd += ["--init", init, "--denoise", str(dn)]
    ref = _px_path("palette_from", "取色参考图")
    if ref:
        if "--palette" in cmd:                       # pixelmon 不允许 --palette 与 --palette-from 并存
            i = cmd.index("--palette")
            del cmd[i:i + 2]
        cmd += ["--palette-from", ref, "--palette-max",
                str(max(2, min(256, int(opts.get("palette_max") or 24))))]
    if opts.get("snap"):
        cmd += ["--snap-pixels", "--snap-method", (opts.get("snap_method") or "unfake")]
        cmd += ["--smooth", (opts.get("smooth") or "none")]
    if opts.get("despeckle") is not None:
        cmd += ["--despeckle", str(max(0, min(64, int(opts.get("despeckle") or 0))))]
    job_update(jid, msg="pixelmon 渲染中（本机约 50 秒）…")
    proc = subprocess.run(cmd, cwd=PX_DIR, capture_output=True, text=True,
                          timeout=420, encoding="utf-8", errors="replace", env=_px_env())
    pngs = []
    for root, _, files in os.walk(tmp):
        for fn in files:
            if fn.lower().endswith(".png"):
                pngs.append(os.path.join(root, fn))
    if not pngs:
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-400:]
        raise RuntimeError("pixelmon 没有产出图片：" + tail.strip().replace("\n", " ")[:320])
    im = pipeline.open_image(max(pngs, key=os.path.getmtime))

    # --- v5：生成后的后处理链（px_polish：稀有杂色/去噪/暗部三层/内描边/豹纹）---
    post_ops = [o.strip() for o in str(opts.get("post_ops") or "").split(",") if o.strip()]
    if post_ops:
        allowed = {"rare", "desp", "dark", "outline", "leopard"}
        bad = [o for o in post_ops if o not in allowed]
        if bad:
            raise ValueError("不支持的后处理：" + ", ".join(bad))
        job_update(jid, msg="后处理：%s…" % ",".join(post_ops))
        src_png = os.path.join(tmp, "_post_in.png")
        dst_png = os.path.join(tmp, "_post_out.png")
        im.convert("RGB").save(src_png)
        pcmd = [sys.executable, os.path.join(TOOLS_DIR, "px_polish.py"),
                "--in", src_png, "--out", tmp, "--tag", "post",
                "--ops", ",".join(post_ops), "--reduce", str(im.size[0])]
        spots = (opts.get("post_spots") or "").strip()
        if spots:
            pcmd += ["--spots", spots]
        pproc = subprocess.run(pcmd, capture_output=True, text=True,
                               timeout=300, encoding="utf-8", errors="replace")
        cand = os.path.join(tmp, "post_%d.png" % im.size[0])
        if not os.path.isfile(cand):
            cand = dst_png if os.path.isfile(dst_png) else None
        if cand:
            im = pipeline.open_image(cand)
        else:
            raise RuntimeError("后处理失败：" + ((pproc.stderr or pproc.stdout or "")[-240:]).strip())

    # pixelmon 默认铺一层纯色底（透明底要走它自己的 --transparent，需要额外模型），这里按四角颜色抠掉
    if im.mode != "RGBA" or im.getchannel("A").getextrema()[0] == 255:
        # v4 教训：锚图底色与脸部亮肤色同色，宽松泛洪会把额头抠成透明 → 必须严格 + 只保留与四边连通
        im = pipeline.remove_background(im, tol=12, mode="corners", local_tol=0, max_dist=14)
        bg = np.array(im.getpixel((0, 0))[:3], dtype=np.int16)
        rgb = np.array(im.convert("RGB"), dtype=np.int16)
        a = np.array(im.getchannel("A"))
        a[np.abs(rgb - bg).sum(axis=2) < 14] = 0
        # 只信"从画布四边能走到的透明"，被围住的同色区（脸）恢复为不透明
        h, w = a.shape
        from collections import deque
        seen = np.zeros((h, w), dtype=bool)
        dq = deque()
        for x in range(w):
            for y in (0, h - 1):
                if a[y, x] == 0 and not seen[y, x]:
                    seen[y, x] = True
                    dq.append((x, y))
        for y in range(h):
            for x in (0, w - 1):
                if a[y, x] == 0 and not seen[y, x]:
                    seen[y, x] = True
                    dq.append((x, y))
        while dq:
            x, y = dq.popleft()
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and not seen[ny, nx] and a[ny, nx] == 0:
                    seen[ny, nx] = True
                    dq.append((nx, ny))
        a = np.where(seen, 0, 255).astype(np.uint8)
        out = im.copy()
        out.putalpha(Image.fromarray(a))
        im = pipeline.binarize_alpha(out, 128)
    return im


def pixelmon_public():
    pal = pixelmon_palettes()
    return {"ok": os.path.exists(PX_SCRIPT), "palettes": [{"id": k, "name": v} for k, v in sorted(pal.items())]}


def run_sprite_anim(jid, req):
    """pixelmon 动画：兼容原四向 topdown，也支持侧视单方向逐动作精确帧数。"""
    proc = None
    try:
        prompt = (req.get("prompt") or "").strip()
        ref = (req.get("px_ref") or "").strip()
        if ref and not os.path.isabs(ref):
            ref = os.path.join(BASE, ref)
        if ref and not os.path.isfile(ref):
            raise ValueError("参考精灵不存在：" + ref)
        if not prompt and not ref:
            raise ValueError("提示词为空（或给一张参考精灵）")
        if not prompt:
            prompt = "pixel art character, game sprite"

        raw_moves = req.get("px_moves") or "walk,attack"
        moves = [m.strip() for m in raw_moves.split(",") if m.strip()]
        bad = [m for m in moves if m not in ("walk", "run", "idle", "attack", "hurt", "death", "jump", "stand")]
        if bad:
            raise ValueError("不支持的动作：" + ", ".join(bad))
        if not moves:
            moves = ["walk", "attack"]

        px_view = str(req.get("px_view") or "").lower()
        if not px_view:
            px_view = "side" if (req.get("px_frames") or req.get("px_steer") or req.get("px_sprite_ref")) else "topdown"
        px_directions = int(req.get("px_directions") or (4 if px_view == "topdown" else 1))
        px_facing = str(req.get("px_facing") or "right").lower()
        if px_facing not in ("right", "left", "front", "back"):
            px_facing = "right"

        size = max(32, min(256, int(req.get("px_size") or 128)))
        seed = int(req.get("seed", -1))
        if seed < 0:
            seed = np.random.randint(0, 2 ** 31 - 1)
        pal = pixelmon_palettes()
        cli_palette = "none"
        for cand in (req.get("px_palette") or "endesga32", _norm(req.get("px_palette") or "endesga32")):
            if cand and _norm(cand) in pal:
                cli_palette = pal[_norm(cand)]
                break

        name = "anim_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
        workdir = os.path.join(ASSET_DIR, "sheet", name)
        os.makedirs(workdir, exist_ok=True)
        cfgroot = load_config()
        ckpt = req.get("ckpt") or "SSD-1B.safetensors"
        lora = req.get("lora") or "pixel_art_xl.safetensors"
        steps = str(max(8, min(30, int(req.get("steps") or 18))))
        anim_res = str(max(256, min(1024, int(req.get("px_anim_res") or 768))))
        server = str(cfgroot.get("comfyui_url", "127.0.0.1:8188")).replace("http://", "").replace("https://", "")
        cell_strength = str(float(req.get("px_cell_strength") or 0.35))
        fill = str(float(req.get("px_fill") or 0.8))
        pose_strength = str(float(req.get("px_pose_strength") or 0.9))
        steer = (req.get("px_steer") or "").strip()
        if steer and not os.path.isabs(steer):
            steer = os.path.join(BASE, steer)
        if steer and not os.path.isfile(steer):
            raise ValueError("风格参考图不存在：" + steer)
        steer_strength = str(float(req.get("px_steer_strength") or 0.65))
        sprite_ref = (req.get("px_sprite_ref") or "").strip()
        if sprite_ref and not os.path.isabs(sprite_ref):
            sprite_ref = os.path.join(BASE, sprite_ref)
        if sprite_ref and not os.path.isfile(sprite_ref):
            raise ValueError("角色参考不存在：" + sprite_ref)

        # 侧视单方向：每个动作单独跑一次，才能拿到 4/8/6/2/10 这种逐动作帧数
        if px_view == "side" and px_directions == 1:
            moves = moves[:6]
            defaults = {"walk": 6, "run": 8, "idle": 4, "attack": 6, "hurt": 2,
                        "death": 10, "jump": 6, "stand": 1}
            frames = {}
            for part in str(req.get("px_frames") or "").split(","):
                if ":" in part:
                    k, v = part.split(":", 1)
                    k = k.strip().lower()
                    if k in defaults:
                        try:
                            frames[k] = max(1, min(16, int(v.strip())))
                        except ValueError:
                            pass
            for mv in moves:
                frames.setdefault(mv, defaults[mv])
            group = bool(req.get("px_group"))
            group_n = max(1, min(16, int(req.get("px_group_frames") or 10)))
            if group:
                frames = {m: group_n for m in moves}
                runs = [(",".join(moves), group_n)]
            else:
                runs = [(m, frames[m]) for m in moves]
            total = (len(moves) * group_n) if group else sum(n for _, n in runs)
            job_update(jid, total=total, msg="侧视动画排队中：%d 个动作 / %d 帧…" % (len(moves), total))
            done = 0
            for mi, (mv, n) in enumerate(runs):
                if job_cancelled(jid):
                    raise InterruptedError("用户已取消侧视动画")
                log_path = os.path.join(workdir, "_pixelmon_%s.log" % str(mv).replace(",", "_"))
                cmd = [sys.executable, PX_SCRIPT, prompt,
                       "--name", name,
                       "--moves", mv, "--anim-frames", str(n),
                       "--directions", "1", "--view", "side", "--facing", px_facing,
                       "--size", str(size), "--seed", str(seed + mi),
                       "--server", server, "--base", ckpt, "--lora", lora,
                       "--palette", cli_palette,
                       "--control-model", "controlnet-openpose-sdxl.safetensors",
                       "--steps", steps, "--anim-res", anim_res,
                       "--cell-strength", cell_strength,
                       "--fill", fill,
                       "--pose-strength", pose_strength,
                       "--no-open", "--create-dirs", "--output-to", workdir, "--no-subdirs"]
                if sprite_ref:
                    cmd += ["--sprite-ref", sprite_ref]
                if steer:
                    cmd += ["--steer", steer, "--steer-strength", steer_strength]
                with open(log_path, "w", encoding="utf-8") as logf:
                    logf.write(" ".join(cmd) + "\n\n")
                    logf.flush()
                    proc = subprocess.Popen(cmd, cwd=PX_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding="utf-8", errors="replace", bufsize=1, env=_px_env())
                    last = time.time()
                    for line in proc.stdout:
                        logf.write(line)
                        logf.flush()
                        s = line.strip()
                        if s:
                            if "· frame " in s:
                                done += 1
                            job_update(jid, done=min(done, total), msg=s[:120])
                        if job_cancelled(jid):
                            proc.terminate()
                            raise InterruptedError("用户已取消侧视动画")
                        if time.time() - last > 1800:
                            proc.terminate()
                            raise RuntimeError("%s 动画超时（>30 分钟）" % mv)
                rc = proc.wait(timeout=60)
                if rc != 0:
                    tail = ""
                    try:
                        with open(log_path, encoding="utf-8", errors="replace") as fh:
                            tail = fh.read()[-700:]
                    except Exception:
                        pass
                    raise RuntimeError("pixelmon %s 退出码 %s：%s" % (mv, rc, tail.strip().replace("\n", " ")[:500]))
            if job_cancelled(jid):
                raise InterruptedError("用户已取消侧视动画")
            job_update(jid, msg="侧视图集拼接 / atlas / 打包…")
            pack = sprite_anim.assemble_side(workdir, size, moves, name=name)
            images = []
            for p, role in [(pack["board"], "总览")] + [(v, k) for k, v in pack["sheets"].items()]:
                im = pipeline.open_image(p)
                images.append({"path": os.path.relpath(p, BASE).replace("\\", "/"), "url": rel_url(p),
                               "w": im.width, "h": im.height, "seed": seed, "role": role})
            job_update(jid, state="done", done=total, images=images,
                       pack={"zip": os.path.relpath(pack["pack"], BASE).replace("\\", "/"),
                             "zip_url": rel_url(pack["pack"]),
                             "atlas": os.path.relpath(pack["atlas"], BASE).replace("\\", "/"),
                             "atlas_url": rel_url(pack["atlas"]),
                             "dir": os.path.relpath(workdir, BASE).replace("\\", "/")},
                       msg="侧视动画完成：%d 个动作 / %d 帧" % (len(moves), total))
            return

        # 原四向 topdown 路径
        moves = moves[:2] or ["walk", "attack"]
        cmd = [sys.executable, PX_SCRIPT, prompt,
               "--moves", ",".join(moves), "--directions", "4", "--view", "topdown",
               "--size", str(size), "--seed", str(seed),
               "--server", server,
               "--base", ckpt,
               "--lora", lora,
               "--palette", cli_palette,
               "--control-model", "controlnet-openpose-sdxl.safetensors",
               "--steps", steps,
               "--cell-strength", cell_strength,
               "--fill", fill,
               "--no-open", "--create-dirs", "--output-to", workdir]
        if ref:
            cmd += ["--sprite-ref", ref]
        if req.get("px_style"):
            cmd += ["--style", req["px_style"]]

        total = 4 + 4 * sum(6 if m != "idle" and m != "run" else 6 for m in moves)
        job_update(jid, total=total, msg="pixelmon 四向动画排队中…（预计 20–40 分钟）")
        log_path = os.path.join(workdir, "_pixelmon.log")
        with open(log_path, "w", encoding="utf-8") as logf:
            logf.write(" ".join(cmd) + "\n\n")
            logf.flush()
            proc = subprocess.Popen(cmd, cwd=PX_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1, env=_px_env())
            done = 0
            last = time.time()
            for line in proc.stdout:
                logf.write(line)
                logf.flush()
                s = line.strip()
                if s:
                    if "frame " in s and "·" in s:
                        done += 1
                    job_update(jid, done=min(done, total), msg=s[:120])
                if job_cancelled(jid):
                    proc.terminate()
                    raise InterruptedError("用户已取消四向动画")
                if time.time() - last > 3600:
                    proc.terminate()
                    raise RuntimeError("四向动画超时（>60 分钟）")
            rc = proc.wait(timeout=60)
        if job_cancelled(jid):
            raise InterruptedError("用户已取消四向动画")
        if rc != 0:
            tail = ""
            try:
                with open(log_path, encoding="utf-8", errors="replace") as fh:
                    tail = fh.read()[-500:]
            except Exception:
                pass
            raise RuntimeError("pixelmon 退出码 %s：%s" % (rc, tail.strip().replace("\n", " ")[:400]))
        job_update(jid, msg="拼接图集 / 生成 atlas / 打包…")
        pack = sprite_anim.assemble(workdir, size, moves, name=name)
        images = []
        for p, role in [(pack["board"], "总览"), (pack["turnaround"], "四向")] + \
                       [(v, k) for k, v in pack["sheets"].items()]:
            im = pipeline.open_image(p)
            images.append({"path": os.path.relpath(p, BASE).replace("\\", "/"), "url": rel_url(p),
                           "w": im.width, "h": im.height, "seed": seed, "role": role})
        job_update(jid, state="done", done=total, images=images,
                   pack={"zip": os.path.relpath(pack["pack"], BASE).replace("\\", "/"),
                         "zip_url": rel_url(pack["pack"]),
                         "atlas": os.path.relpath(pack["atlas"], BASE).replace("\\", "/"),
                         "atlas_url": rel_url(pack["atlas"]),
                         "dir": os.path.relpath(workdir, BASE).replace("\\", "/")},
                   msg="四向动画完成：%d 个动作 × 4 向" % len(moves))
    except InterruptedError as e:
        if proc and proc.poll() is None:
            proc.terminate()
        job_update(jid, state="cancelled", msg=str(e))
    except Exception as e:
        traceback.print_exc()
        if proc and proc.poll() is None:
            proc.terminate()
        job_update(jid, state="error", error=str(e), msg=str(e))


# ------------------------------------------------------------------ 生成调度
def run_generation(jid, req):
    t0 = time.time()
    backend = str(req.get("backend", "comfyui"))
    provider = ""
    prompt = str(req.get("prompt") or "").strip()
    size = ""
    results, failures = [], []
    try:
        backend = req.get("backend", "comfyui")
        prompt = req.get("prompt", "").strip()
        if not prompt and backend != "code":
            raise ValueError("提示词为空")
        negative = req.get("negative", "")
        count = max(1, min(16, int(req.get("count", 1))))
        seed0 = int(req.get("seed", -1))
        if seed0 < 0:
            seed0 = np.random.randint(0, 2 ** 31 - 1)
        width = int(req.get("width", 512))
        height = int(req.get("height", 512))
        size = "%dx%d" % (width, height)
        job_update(jid, total=count)

        cfgroot = load_config()
        results, failures = [], []
        for i in range(count):
            if job_cancelled(jid):
                raise InterruptedError("用户已取消生成")
            seed = seed0 + i
            job_update(jid, msg="生成第 %d/%d 张…" % (i + 1, count))
            try:
                if backend == "comfyui":
                    p = comfy_generate(prompt, negative, width, height, seed,
                                       req.get("steps") or cfgroot["comfy_steps"],
                                       req.get("cfg") or cfgroot["comfy_cfg"],
                                       req.get("ckpt") or cfgroot["comfy_ckpt"],
                                       req.get("lora", cfgroot["comfy_lora"]),
                                       req.get("lora_strength", cfgroot["comfy_lora_strength"]),
                                       jid)
                    im = pipeline.open_image(p)
                elif backend == "pixellab":
                    im = pixellab_generate(prompt, width, height,
                                           req.get("no_bg", True), cfgroot["pixellab_token"])
                    p = save_png(im, "gen", "pl_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4])
                elif backend == "pollinations":
                    im = pollinations_generate(prompt, width, height, seed,
                                               cfgroot.get("pollinations_model", "flux"))
                    p = save_png(im, "gen", "poll_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4])
                elif backend == "pool":
                    im, used = pool_generate(prompt, max(width, height),
                                             req.get("provider") or "auto", jid)
                    provider = used
                    p = save_png(im, "gen", "pool_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4])
                    job_update(jid, msg="API 池 %s 出图" % used)
                elif backend == "code":
                    import gen_code
                    im, used = gen_code.generate(
                        req.get("code_kind") or "slime",
                        int(req.get("code_size") or 64),
                        req.get("code_palette") or "endesga32",
                        seed,
                        outline=bool(req.get("code_outline", True)))
                    p = save_png(im, "gen", "code_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4])
                    job_update(jid, msg="程序化绘制 " + used)
                elif backend == "pixelmon":
                    im = pixelmon_generate(prompt, int(req.get("px_size") or 64),
                                           req.get("px_palette") or "endesga32", seed,
                                           req.get("steps") or cfgroot["comfy_steps"],
                                           req.get("ckpt") or "SSD-1B.safetensors",
                                           req.get("lora") or "pixel_art_xl.safetensors", jid,
                                           req.get("px_style"), req.get("px_opts"))
                    p = save_png(im, "gen", "px_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4])
                elif backend == "rdflow":
                    paths = rdflow_generate(prompt,
                                            req.get("rdf_palette") or "endesga32",
                                            seed,
                                            req.get("rdf_steps") or 16,
                                            req.get("rdf_guidance") or 4.0, jid,
                                            req.get("rdf_bg") or "transparent")
                    p = paths[0]
                    im = pipeline.open_image(p)
                    job_update(jid, msg="RD Flow 64 直出原生像素")
                else:
                    raise ValueError("未知后端: " + backend)

                if job_cancelled(jid):
                    raise InterruptedError("用户已取消生成")
                item = {"path": os.path.relpath(p, BASE).replace("\\", "/"),
                        "url": rel_url(p), "seed": seed,
                        "w": im.width, "h": im.height}

                if req.get("auto_process"):
                    try:
                        cfg = req.get("process_cfg") or {}
                        cfg.setdefault("size", req.get("target_size", 64))
                        out = pipeline.process(im, cfg)
                        op = save_png(out, "out", "proc_" + os.path.basename(p))
                        item["processed"] = {
                            "path": os.path.relpath(op, BASE).replace("\\", "/"),
                            "url": rel_url(op), "w": out.width, "h": out.height,
                            "colors": pipeline.color_count(out)}
                    except Exception as e:
                        item["process_error"] = str(e)
                results.append(item)
            except InterruptedError:
                raise
            except Exception as e:
                traceback.print_exc()
                failures.append({"index": i, "seed": seed, "error": str(e)})
            job_update(jid, done=i + 1, images=results, failures=failures)

        if not results:
            raise RuntimeError("全部生成失败：" + (failures[0]["error"] if failures else "未知错误"))
        msg = "完成，共 %d 张" % len(results)
        if failures:
            msg += "，%d 张失败" % len(failures)
        job_update(jid, state="done", msg=msg, images=results, failures=failures)
    except InterruptedError as e:
        job_update(jid, state="cancelled", error=None, msg=str(e))
    except Exception as e:
        traceback.print_exc()
        job_update(jid, state="error", error=str(e), msg=str(e))
    finally:
        try:
            out_size = ("%dx%d" % (results[0]["w"], results[0]["h"])) if results else size
            usage_append({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "backend": backend, "provider": provider or "",
                "prompt": prompt[:60], "size": out_size,
                "count": len(results) + len(failures),
                "ok": len(results), "fail": len(failures),
                "elapsed": round(time.time() - t0, 2),
            })
        except Exception:
            traceback.print_exc()


def run_batch_process(jid, req):
    """按当前后处理参数依次处理多张素材，单张失败不阻断整批。"""
    results, failures = [], []
    sources = (req.get("sources") or [])[:64]
    cfg = req.get("cfg") or {}
    scale = max(1, min(16, int(req.get("scale", 1))))
    job_update(jid, total=len(sources), msg="批量处理中…")
    try:
        if not sources:
            raise ValueError("没有选择图片")
        for i, src in enumerate(sources):
            if job_cancelled(jid):
                raise InterruptedError("用户已取消批处理")
            name = "batch_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:3]
            try:
                im = load_any(src)
                out = pipeline.process(im, cfg)
                preview = pipeline.upscale(out, scale) if scale > 1 else out.copy()
                p1x = save_png(out, "out", name + "_1x")
                pp = save_png(preview, "out", name + "_x%d" % scale) if scale > 1 else p1x
                results.append({
                    "source": src,
                    "path": os.path.relpath(p1x, BASE).replace("\\", "/"),
                    "url": rel_url(p1x), "w": out.width, "h": out.height,
                    "preview": {"path": os.path.relpath(pp, BASE).replace("\\", "/"),
                                "url": rel_url(pp)},
                    "colors": pipeline.color_count(out)})
            except Exception as e:
                failures.append({"source": src, "error": str(e)})
            job_update(jid, done=i + 1, images=results, failures=failures,
                       msg="已处理 %d/%d" % (i + 1, len(sources)))
        if not results:
            raise RuntimeError("全部处理失败：" + (failures[0]["error"] if failures else "未知错误"))
        job_update(jid, state="done", images=results, failures=failures,
                   msg="批处理完成：%d 成功，%d 失败" % (len(results), len(failures)))
    except InterruptedError as e:
        job_update(jid, state="cancelled", error=None, msg=str(e), images=results, failures=failures)
    except Exception as e:
        traceback.print_exc()
        job_update(jid, state="error", error=str(e), msg=str(e), images=results, failures=failures)


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "PixelWorkbench/1.1"

    def end_headers(self):
        # file:// 的来源是 null；只放行本地页面，避免其他网站调用本机工作台接口。
        origin = self.headers.get("Origin", "")
        if origin == "null" or re.fullmatch(r"https?://(127\.0\.0\.1|localhost)(:\d+)?", origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt, *args):
        if "/api/" in (args[0] if args else ""):
            return
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- 响应辅助
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path):
        if not os.path.exists(path) or os.path.isdir(path):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---------- GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path in ("/", "/index.html"):
                idx = os.path.join(BASE, HTML_NAME)
                if not os.path.exists(idx):
                    self.send_json({"error": "缺少 %s" % HTML_NAME}, 404)
                else:
                    self.send_file(idx)
                return

            if path in ("/使用手册.html", "/manual.html"):
                return self.send_file(os.path.join(BASE, "使用手册.html"))

            if path.startswith("/api/"):
                return self.handle_api_get(path, qs)

            if path.startswith("/assets/"):
                p = safe_path(path[len("/assets/"):])
                return self.send_file(p)

            if path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return

            self.send_error(404)
        except Exception as e:
            traceback.print_exc()
            self.send_json({"ok": False, "error": str(e)}, 500)

    def handle_api_get(self, path, qs):
        cfg = load_config()

        if path == "/api/status":
            comfy_ok, comfy_msg = False, ""
            try:
                stats = http_json(cfg["comfyui_url"].rstrip("/") + "/system_stats", timeout=4)
                comfy_ok = True
                dev = (stats.get("devices") or [{}])[0]
                comfy_msg = "%s · 空闲 %.1f/%.1f GB" % (
                    dev.get("name", "GPU"),
                    dev.get("vram_free", 0) / 1024 ** 3,
                    dev.get("vram_total", 1) / 1024 ** 3)
            except Exception as e:
                comfy_msg = "未连接（%s）" % type(e).__name__
            if cfg.get("pixellab_token"):
                pl_msg, pl_quota = pixellab_balance(cfg["pixellab_token"])
            else:
                pl_msg, pl_quota = "未配置 Token", None
            self.send_json({"ok": True,
                            "comfyui": {"ok": comfy_ok, "msg": comfy_msg, "url": cfg["comfyui_url"]},
                            "pixellab": {"ok": bool(cfg.get("pixellab_token")),
                                         "msg": pl_msg, "quota": pl_quota},
                            "rdflow": rdflow_status(),
                            "stack": stack_status(),
                            "pollinations": {"ok": True, "msg": "免 key（有限流）"}})
            return

        if path == "/api/stack/kinds":
            self.send_json(stack_kinds_public())
            return

        if path == "/api/stack/status":
            self.send_json({"ok": True, "stack": stack_status()})
            return

        if path == "/api/config":
            safe = dict(cfg)
            if safe.get("pixellab_token"):
                tok = safe["pixellab_token"]
                safe["pixellab_token_mask"] = tok[:6] + "…" + tok[-4:] if len(tok) > 12 else "已配置"
                safe["pixellab_token"] = ""
            self.send_json({"ok": True, "config": safe})
            return

        if path == "/api/palettes":
            self.send_json({"ok": True, "palettes": pipeline.PALETTES})
            return

        if path == "/api/presets":
            fp = os.path.join(BASE, "presets.json")
            items = []
            if os.path.exists(fp):
                with open(fp, "r", encoding="utf-8") as f:
                    items = (json.load(f) or {}).get("items", [])
            self.send_json({"ok": True, "presets": items})
            return

        if path == "/api/providers":
            self.send_json(pool_public())
            return

        if path == "/api/pixelmon":
            self.send_json(pixelmon_public())
            return

        if path == "/api/code/kinds":
            import gen_code
            self.send_json({
                "ok": True,
                "chars": [{"id": k, "cat": v[0], "name": v[1]} for k, v in gen_code.KINDS.items()],
                "tiles": [{"id": k, "name": v} for k, v in gen_code.TILE_KINDS.items()],
            })
            return

        if path == "/api/models":
            out = {"checkpoints": [], "loras": [], "ok": False, "msg": ""}
            try:
                host = cfg["comfyui_url"].rstrip("/")
                ci = http_json(host + "/object_info/CheckpointLoaderSimple", timeout=6)
                out["checkpoints"] = ci["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
                li = http_json(host + "/object_info/LoraLoader", timeout=6)
                out["loras"] = li["LoraLoader"]["input"]["required"]["lora_name"][0]
                out["ok"] = True
            except Exception as e:
                out["msg"] = str(e)
            self.send_json(out)
            return

        if path == "/api/job":
            jid = (qs.get("id") or [""])[0]
            j = job_get(jid)
            if not j:
                self.send_json({"ok": False, "error": "任务不存在"}, 404)
            else:
                self.send_json({"ok": True, "job": j})
            return

        if path == "/api/usage":
            self.send_json(usage_public())
            return

        if path == "/api/assets":
            sub = (qs.get("dir") or [""])[0]
            root = safe_path(sub) if sub else ASSET_DIR
            items = []
            for dirpath, _, files in os.walk(root):
                for fn in sorted(files):
                    if not fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
                        continue
                    fp = os.path.join(dirpath, fn)
                    try:
                        with Image.open(fp) as im:
                            w, h = im.size
                    except Exception:
                        w = h = 0
                    items.append({
                        "name": fn,
                        "path": os.path.relpath(fp, BASE).replace("\\", "/"),
                        "url": rel_url(fp),
                        "w": w, "h": h,
                        "size": os.path.getsize(fp),
                        "mtime": os.path.getmtime(fp),
                        "group": os.path.relpath(dirpath, ASSET_DIR).replace("\\", "/").split("/")[0],
                    })
                    if len(items) >= 800:
                        break
            items.sort(key=lambda x: -x["mtime"])
            self.send_json({"ok": True, "items": items, "root": root})
            return

        self.send_json({"ok": False, "error": "未知接口"}, 404)

    # ---------- POST
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self.read_body()

            if path == "/api/usage/clear":
                with USAGE_LOCK:
                    usage_save({"version": 1, "records": []})
                self.send_json({"ok": True})
                return

            if path == "/api/config":
                cfg = save_config(body or {})
                self.send_json({"ok": True, "config": {k: v for k, v in cfg.items() if k != "pixellab_token"}})
                return

            if path == "/api/generate":
                jid = new_job("generate", int(body.get("count", 1)))
                threading.Thread(target=run_generation, args=(jid, body), daemon=True).start()
                self.send_json({"ok": True, "job_id": jid})
                return

            if path == "/api/warmup":
                jid = new_job("warmup", 1)
                threading.Thread(target=run_warmup, args=(jid,), daemon=True).start()
                self.send_json({"ok": True, "job_id": jid})
                return

            if path == "/api/sprite_anim":
                jid = new_job("sprite_anim", 52)
                threading.Thread(target=run_sprite_anim, args=(jid, body), daemon=True).start()
                self.send_json({"ok": True, "job_id": jid})
                return

            if path == "/api/batch_process":
                jid = new_job("batch", len(body.get("sources") or []))
                threading.Thread(target=run_batch_process, args=(jid, body), daemon=True).start()
                self.send_json({"ok": True, "job_id": jid})
                return

            if path == "/api/cancel":
                j = cancel_job(body.get("job_id", ""))
                self.send_json({"ok": True, "job": j})
                return

            if path == "/api/stack/generate":
                jid = new_job("stack", int(body.get("count", 1) or 1))
                threading.Thread(target=run_stack, args=(jid, body), daemon=True).start()
                self.send_json({"ok": True, "job_id": jid})
                return

            if path == "/api/stack/bake":
                rel = body.get("dir") or ""
                d, meta = stack_dir_meta(rel)
                import stack_flow
                angles = int(body.get("angles") or 16)
                t0 = time.time()
                info = stack_flow.bake(d, angles=angles)
                self.send_json({"ok": True, "angles": info["angles"],
                                "sheet": rel_url(os.path.join(d, "sheet.png")),
                                "atlas": info["atlas"],
                                "ms": int((time.time() - t0) * 1000)})
                return

            if path == "/api/stack/quality":
                d, meta = stack_dir_meta(body.get("dir") or "")
                self.send_json({"ok": True, "quality": quality.check_stack(d), "stack": meta})
                return

            if path == "/api/process":
                self.api_process(body)
                return

            if path == "/api/quality":
                self.api_quality(body)
                return

            if path == "/api/quality_batch":
                self.api_quality_batch(body)
                return

            if path == "/api/sheet":
                self.api_sheet(body)
                return

            if path == "/api/upload":
                src = body.get("data", "")
                if not src.startswith("data:"):
                    raise ValueError("需要 data URL")
                im = pipeline.open_image(base64.b64decode(src.split(",", 1)[1]))
                name = body.get("name") or ("up_" + time.strftime("%H%M%S"))
                p = save_png(im, body.get("dir", "refs"), name)
                self.send_json({"ok": True, "path": os.path.relpath(p, BASE).replace("\\", "/"),
                                "url": rel_url(p), "w": im.width, "h": im.height})
                return

            if path == "/api/save":
                src = body.get("src")
                im = load_any(src)
                if body.get("scale", 1) and int(body["scale"]) > 1:
                    im = pipeline.upscale(im, int(body["scale"]))
                p = save_png(im, body.get("dir", "out"), body.get("name"))
                q = quality.check(im, body.get("palette"))
                write_quality_report(p, q, None, src)
                self.send_json({"ok": True, "path": os.path.relpath(p, BASE).replace("\\", "/"),
                                "url": rel_url(p), "quality": q})
                return

            if path == "/api/delete":
                p = safe_path(body.get("path", ""))
                if not os.path.isfile(p):
                    raise ValueError("文件不存在或不是图片文件")
                os.remove(p)
                # 删除精灵表时同步移除同名 atlas，避免留下失效元数据。
                sidecar = os.path.splitext(p)[0] + ".json"
                if os.path.dirname(p) == os.path.join(ASSET_DIR, "sheet") and os.path.isfile(sidecar):
                    os.remove(sidecar)
                self.send_json({"ok": True})
                return

            if path == "/api/probe":
                # 取色：读某张图的指定坐标颜色
                im = load_any(body.get("src"))
                x, y = int(body.get("x", 0)), int(body.get("y", 0))
                rgb = im.convert("RGB").getpixel((min(x, im.width - 1), min(y, im.height - 1)))
                self.send_json({"ok": True, "rgb": list(rgb)})
                return

            self.send_json({"ok": False, "error": "未知接口"}, 404)
        except Exception as e:
            traceback.print_exc()
            self.send_json({"ok": False, "error": str(e)}, 500)

    # ---------- 业务
    def api_quality_batch(self, body):
        """批量体检：一次判一批图，可选落 CSV。"""
        items = body.get("items") or []
        if not items:
            raise ValueError("items 为空")
        pal = body.get("palette") or None

        def one(it):
            if isinstance(it, dict):
                src = it.get("src") or it.get("path")
                name = it.get("name") or os.path.basename(str(src or ""))
                palette = it.get("palette") or pal
            else:
                src, name, palette = it, os.path.basename(str(it)), pal
            try:
                q = quality.check(load_any(src), palette)
                return {"name": name, "src": src, "pass": bool(q["ok"]),
                        "size": q["size"], "colors": q["colors"],
                        "off_palette": q["off_palette"], "semi_alpha": q["semi_alpha"],
                        "rules": {"outline_ratio": q["outline_ratio"], "block_scale": q["grid"],
                                  "holes_pct": q["holes_pct"], "edge_touch": q["edge_touch"]},
                        "warnings": q["warnings"]}
            except Exception as e:
                return {"name": name, "src": src, "pass": False,
                        "warnings": ["读取失败: %s" % e]}

        with ThreadPoolExecutor(max_workers=4) as ex:
            rows = list(ex.map(one, items[:200]))

        passed = sum(1 for r in rows if r.get("pass"))
        csv_info = None
        if body.get("csv", True):
            p = quality_batch_csv(rows)
            csv_info = {"path": os.path.relpath(p, BASE).replace("\\", "/"),
                        "url": rel_url(p), "name": os.path.basename(p)}
        self.send_json({"ok": True, "count": len(rows), "passed": passed,
                        "failed": len(rows) - passed, "rows": rows, "csv": csv_info})

    def api_quality(self, body):
        """质量门：对任意一张图跑指标与规则判定，不写盘。"""
        im = load_any(body.get("src"))
        pal = body.get("palette")
        if not pal and isinstance(body.get("cfg"), dict):
            pal = (body["cfg"].get("quantize") or {}).get("palette")
        self.send_json({"ok": True, "quality": quality.check(im, pal)})

    def api_process(self, body):
        im = load_any(body.get("src"))
        cfg = body.get("cfg") or {}
        out = pipeline.process(im, cfg)
        q = quality.check(out, (cfg.get("quantize") or {}).get("palette"))
        if not body.get("preview_only") and not q["ok"] and not body.get("force"):
            self.send_json({"ok": False,
                            "error": "质量门有 %d 项待修" % len(q["warnings"]),
                            "quality": q}, 409)
            return
        scale = int(body.get("scale", 8) or 8)
        preview = pipeline.upscale(out, scale) if scale > 1 else out

        if body.get("preview_only"):
            # 控制预览体积：长边不超过 384
            while max(preview.width, preview.height) > 384 and preview.width > 1:
                preview = preview.resize((preview.width // 2 or 1, preview.height // 2 or 1), Image.NEAREST)
            self.send_json({"ok": True,
                            "preview_data": pipeline.data_url(preview),
                            "colors": pipeline.color_count(out),
                            "quality": q,
                            "w": out.width, "h": out.height})
            return

        name = body.get("name") or ("proc_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:3])
        p1x = save_png(out, body.get("dir", "out"), name + "_1x")
        pprev = save_png(preview, body.get("dir", "out"), name + "_x%d" % scale) if scale > 1 else p1x
        write_quality_report(p1x, q, cfg, body.get("src"))

        self.send_json({"ok": True,
                        "image": {"path": os.path.relpath(p1x, BASE).replace("\\", "/"),
                                  "url": rel_url(p1x), "w": out.width, "h": out.height},
                        "preview": {"path": os.path.relpath(pprev, BASE).replace("\\", "/"),
                                    "url": rel_url(pprev), "w": preview.width, "h": preview.height},
                        "colors": pipeline.color_count(out),
                        "quality": q,
                        "mode": out.mode})

    def api_sheet(self, body):
        frames = []
        for f in body.get("frames", [])[:64]:
            frames.append(load_any(f))
        if not frames:
            raise ValueError("没有帧")
        if not body.get("force"):
            bad = []
            for i, im in enumerate(frames):
                q = quality.check(im, body.get("palette"))
                if q["semi_alpha"] > 0 or q["grid"] > 1:
                    bad.append({"index": i, "warnings": q["warnings"]})
            if bad:
                self.send_json({"ok": False,
                                "error": "有 %d 帧含半透明或放大图，确认后可强制拼表" % len(bad),
                                "bad_frames": bad}, 400)
                return
        cols = int(body.get("cols") or 0) or None
        cell = body.get("cell")
        cell = (int(cell[0]), int(cell[1])) if cell else None
        pad = int(body.get("pad", 0))
        labels = body.get("labels")
        if labels is not None and not isinstance(labels, list):
            labels = None
        sheet, atlas = pipeline.make_sheet(frames, cols=cols, cell=cell, pad=pad, labels=labels)

        # 动画分组（按行）
        anims = body.get("animations") or []
        if anims:
            cols_n = atlas["meta"]["cols"]
            rows_n = atlas["meta"]["rows"]
            fps_map = {}
            for i, a in enumerate(anims):
                if i < rows_n:
                    fps_map[i] = a
            atlas["animations"] = []
            for row, cfg in fps_map.items():
                start = row * cols_n
                n = min(cols_n, len(frames) - start)
                if n <= 0:
                    continue
                atlas["animations"].append({
                    "name": cfg.get("name", "anim%d" % row),
                    "fps": float(cfg.get("fps", 8)),
                    "loop": bool(cfg.get("loop", True)),
                    "frames": list(range(start, start + n)),
                })

        scale = int(body.get("scale", 1) or 1)
        if scale > 1:
            sheet = pipeline.upscale(sheet, scale)

        name = body.get("name") or ("sheet_" + time.strftime("%H%M%S"))
        p = save_png(sheet, "sheet", name)
        if scale > 1:
            # atlas 坐标必须跟实际 PNG 对齐，否则引擎取帧会错位
            atlas["meta"]["scale"] = scale
            atlas["meta"]["size"] = {"w": atlas["meta"]["size"]["w"] * scale,
                                     "h": atlas["meta"]["size"]["h"] * scale}
            atlas["meta"]["cell"] = {"w": atlas["meta"]["cell"]["w"] * scale,
                                     "h": atlas["meta"]["cell"]["h"] * scale}
            if atlas["meta"].get("label_h"):
                atlas["meta"]["label_h"] *= scale
            for fr in atlas["frames"]:
                fr["x"] *= scale; fr["y"] *= scale
                fr["w"] *= scale; fr["h"] *= scale
        stem = os.path.splitext(os.path.basename(p))[0]
        ap = os.path.join(ASSET_DIR, "sheet", stem + ".json")
        with open(ap, "w", encoding="utf-8") as f:
            json.dump(atlas, f, ensure_ascii=False, indent=2)

        fmt = str(body.get("format") or "godot").lower()
        aseprite = None
        if fmt in ("aseprite", "both"):
            data = pipeline.to_aseprite_json(atlas, os.path.basename(p),
                                             fps=body.get("fps") or 8,
                                             version=VERSION, scale=1)
            asp = os.path.join(ASSET_DIR, "sheet", stem + ".aseprite.json")
            with open(asp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            aseprite = {"path": os.path.relpath(asp, BASE).replace("\\", "/"),
                        "url": rel_url(asp), "frames": len(data["frames"])}

        self.send_json({"ok": True, "format": fmt,
                        "sheet": {"path": os.path.relpath(p, BASE).replace("\\", "/"),
                                  "url": rel_url(p), "w": sheet.width, "h": sheet.height},
                        "atlas": {"path": os.path.relpath(ap, BASE).replace("\\", "/"),
                                  "url": rel_url(ap)},
                        "aseprite": aseprite,
                        "meta": atlas["meta"]})


def main():
    cfg = load_config()
    port = PORT
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d/" % port
    print("=" * 56)
    print("  像素素材工作台")
    print("  服务地址: %s" % url)
    print("  ComfyUI : %s" % cfg["comfyui_url"])
    print("  素材目录: %s" % ASSET_DIR)
    print("  关闭窗口或 Ctrl+C 退出")
    print("=" * 56)
    if os.environ.get("WB_NO_BROWSER") != "1":
        threading.Thread(target=lambda: (time.sleep(1.2), webbrowser.open(url)), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")


if __name__ == "__main__":
    main()
