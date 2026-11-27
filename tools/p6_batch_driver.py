#!/usr/bin/env python3
"""P6 美术量产驱动：按批次台账依次提交工作台 pixelmon 任务。

只走本地工作台 HTTP，不直接调用 ComfyUI / pixelmon。
用法:
    python tools/p6_batch_driver.py            # 顺序跑完所有 pending
    python tools/p6_batch_driver.py --retry    # 连同 failed 一起重跑
"""
import hashlib
import json
import os
import sys
import time
import urllib.request
from datetime import date

WORKBENCH = "http://127.0.0.1:8765"
WB_ROOT = r"F:/AI/pixel-workbench"
LEDGER = r"F:/AI/fengshen-art/source/p6_jobs.json"
MANIFEST = r"F:/AI/fengshen-art/registry/asset-manifest.json"
ART_ROOT = r"F:/AI/fengshen-tower-v2.0/godot/art"
PROTECTED = [
    "godot/art/enemies/enemy_normal.png",
    "godot/art/enemies/enemy_guard.png",
    "godot/art/enemies/enemy_boss.png",
    "godot/art/portraits/shengongbao.png",
]
PRESET = {
    "base": "SSD-1B.safetensors",
    "lora": "pixel_art_xl.safetensors",
    "palette": "ENDESGA-32",
    "steps": 16,
    "cell_strength": 0.35,
    "fill": 0.8,
    "style": "clean,finalfantasy",
    "seed_base": 330078,
}
PORTRAIT_STYLE = "clean,detailed"
EMBLEM_STYLE = "clean"

JOBS = [
    # ---- 招募立绘（pixelmon 单张） ----
    {"id": "leizhenzi", "type": "portrait", "name": "雷震子", "status": "pending", "seed": 340001,
     "prompt": "pixel art, a single Chinese mythological thunder warrior Leizhenzi, young man with blue skin, feathered wings, golden thunder hammer, bust portrait, detailed face, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "tuxingsun", "type": "portrait", "name": "土行孙", "status": "pending", "seed": 340002,
     "prompt": "pixel art, a single short Chinese earth-traveler Tuxingsun, small stature, yellow earth robe, iron staff, bust portrait, detailed face, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "dengchanyu", "type": "portrait", "name": "邓婵玉", "status": "pending", "seed": 340003,
     "prompt": "pixel art, a single Chinese female warrior Deng Chanyu, red and gold armor, five-colored stone in hand, bust portrait, detailed face, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "weihu", "type": "portrait", "name": "韦护", "status": "pending", "seed": 340004,
     "prompt": "pixel art, a single Chinese monk warrior Weihu, bald monk with prayer beads, holding a demon-subduing pestle, bust portrait, detailed face, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "marvin", "type": "portrait", "name": "马文", "status": "pending", "seed": 340005,
     "prompt": "pixel art, a single ordinary Chinese traveller Marvin, worn brown robe, book and walking staff, slightly comic, bust portrait, detailed face, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    # ---- 中立势力徽记 ----
    {"id": "yaozu", "type": "emblem", "name": "妖族散修", "status": "pending", "seed": 350001,
     "prompt": "pixel art emblem, tribal fox mask of the Yao cultivators, red and bone white, round badge, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "longzu", "type": "emblem", "name": "龙族", "status": "pending", "seed": 350002,
     "prompt": "pixel art emblem, dragon coiled around a pearl, jade green and deep blue, round badge, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "youming", "type": "emblem", "name": "幽冥", "status": "pending", "seed": 350003,
     "prompt": "pixel art emblem, ghost flame and black mirror, purple and cold blue, round badge, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "xifang_waiwei", "type": "emblem", "name": "西方教外围", "status": "pending", "seed": 350004,
     "prompt": "pixel art emblem, white lotus and elephant tusk, pale gold and bone white, round badge, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "shanggu_yimin", "type": "emblem", "name": "上古遗民", "status": "pending", "seed": 350005,
     "prompt": "pixel art emblem, bronze fire-cloud totem, aged bronze and dark teal, round badge, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    {"id": "shang_jiang", "type": "emblem", "name": "商朝降将", "status": "pending", "seed": 350006,
     "prompt": "pixel art emblem, broken bronze axe over a Shang banner, bronze and deep red, round badge, centered, plain flat background, ancient Chinese fantasy, 16 bit"},
    # ---- 敌军图集 ----
    {"id": "normal_infantry", "type": "sheet", "kind": "normal", "name": "商军步卒", "status": "ready",
     "seed": 330078,
     "source_dir": "F:/AI/pixel-workbench/assets/sheet/fengshen_4dir_actions_pixelmon",
     "prompt": "ancient Chinese Shang dynasty infantryman, bronze helmet with red tassel, bronze breastplate, brown leather armor, holding a long bronze ji halberd, ancient Chinese fantasy soldier"},
    {"id": "normal_archer", "type": "sheet", "kind": "normal", "name": "商军游卒", "status": "pending",
     "seed": 330079,
     "prompt": "ancient Chinese Shang dynasty archer, bronze helmet with red tassel, bronze breastplate, brown leather armor, holding a longbow, quiver of arrows on back, ancient Chinese fantasy soldier"},
    {"id": "normal_demon", "type": "sheet", "kind": "normal", "name": "妖族散兵", "status": "pending",
     "seed": 330081,
     "prompt": "ancient Chinese demon soldier, horned bronze mask, dark red lacquered armor, ragged black cloak, holding a jagged bronze blade, ancient Chinese fantasy enemy"},
    {"id": "elite_captain", "type": "sheet", "kind": "elite", "name": "商军校尉", "status": "pending",
     "seed": 330082,
     "prompt": "ancient Chinese Shang dynasty elite captain, tall bronze helmet with red plume, ornate gold-trimmed bronze armor, red cape, holding a long bronze ji halberd, ancient Chinese fantasy commander"},
]


def log(msg):
    print("[p6] " + msg, flush=True)


def http_json(path, payload=None, timeout=60):
    url = WORKBENCH + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def init_ledger():
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    if os.path.isfile(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            doc = json.load(f)
    else:
        doc = {"batch": "p6_workbench_v1", "preset": PRESET,
               "created": date.today().isoformat(), "jobs": []}
    known = {str(j.get("id")): j for j in doc.get("jobs", [])}
    merged = []
    for spec in JOBS:
        old = known.get(spec["id"], {})
        job = dict(spec)
        if old:
            # 保留已完成/已就绪状态与产物路径；失败的允许重跑
            if old.get("status") in ("done", "ready", "review"):
                job.update({k: old[k] for k in old if k in (
                    "status", "job_id", "source", "source_dir", "duration_s", "error")})
        merged.append(job)
    doc["jobs"] = merged
    doc["preset"] = PRESET
    write_json(LEDGER, doc)
    return doc


def init_manifest():
    os.makedirs(os.path.dirname(MANIFEST), exist_ok=True)
    if os.path.isfile(MANIFEST):
        with open(MANIFEST, encoding="utf-8") as f:
            doc = json.load(f)
    else:
        doc = {}
    doc.setdefault("version", 1)
    doc.setdefault("batch", "p6_workbench_v1")
    doc.setdefault("generated", date.today().isoformat())
    doc.setdefault("preset", PRESET)
    doc.setdefault("jobs", [])
    doc.setdefault("assets", {})
    protected = doc.setdefault("protected", {})
    for rel in PROTECTED:
        if rel not in protected:
            abs_path = os.path.join(r"F:/AI/fengshen-tower-v2.0", rel)
            if os.path.isfile(abs_path):
                protected[rel] = sha1_file(abs_path)
    write_json(MANIFEST, doc)


def write_json(path, doc):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def wait_job(job_id, timeout=3600):
    t0 = time.time()
    while True:
        if time.time() - t0 > timeout:
            raise TimeoutError("任务超时: " + job_id)
        try:
            res = http_json("/api/job?id=" + job_id, timeout=30)
            job = res.get("job", {})
        except Exception as e:
            raise RuntimeError("轮询任务失败: %s (%s)" % (job_id, e))
        state = str(job.get("state", ""))
        if state in ("done", "error", "cancelled"):
            return job
        time.sleep(20)


def submit_once(job):
    jtype = job["type"]
    prompt = job["prompt"]
    seed = int(job["seed"])
    if jtype == "sheet":
        payload = {
            "prompt": prompt,
            "px_moves": "walk,attack",
            "px_size": 128,
            "seed": seed,
            "px_palette": "ENDESGA-32",
            "steps": 16,
            "px_cell_strength": 0.35,
            "px_fill": 0.8,
            "px_style": PRESET["style"],
            "ckpt": PRESET["base"],
            "lora": PRESET["lora"],
        }
        res = http_json("/api/sprite_anim", payload, timeout=60)
    else:
        style = PORTRAIT_STYLE if jtype == "portrait" else EMBLEM_STYLE
        steps = 18 if jtype == "portrait" else 16
        payload = {
            "backend": "pixelmon",
            "prompt": prompt,
            "count": 1,
            "seed": seed,
            "px_size": 128,
            "px_palette": "ENDESGA-32",
            "steps": steps,
            "px_style": style,
            "ckpt": PRESET["base"],
            "lora": PRESET["lora"],
        }
        res = http_json("/api/generate", payload, timeout=60)
    if not res.get("ok"):
        raise RuntimeError(str(res.get("error", "工作台拒绝任务")))
    job_id = str(res.get("job_id", ""))
    if not job_id:
        raise RuntimeError("工作台没有返回 job_id")
    log("%s 已提交 job=%s seed=%d" % (job["id"], job_id, seed))
    return job_id, wait_job(job_id)


def run_job(job):
    t0 = time.time()
    attempts = 0
    last_error = ""
    while attempts < 2:
        attempts += 1
        try:
            job_id, result = submit_once(job)
            state = str(result.get("state", ""))
            if state != "done":
                raise RuntimeError(str(result.get("error") or result.get("msg") or state))
            if job["type"] == "sheet":
                pack = result.get("pack", {})
                rel_dir = str(pack.get("dir", ""))
                if not rel_dir:
                    raise RuntimeError("任务完成但没有 pack.dir")
                job["source_dir"] = os.path.join(WB_ROOT, rel_dir).replace("\\", "/")
                job["source"] = ""
            else:
                images = result.get("images", [])
                if not images:
                    raise RuntimeError("任务完成但没有图片")
                rel = str(images[0].get("path", ""))
                job["source"] = os.path.join(WB_ROOT, rel).replace("\\", "/")
                job["source_dir"] = ""
            job["job_id"] = job_id
            job["status"] = "done"
            job["duration_s"] = round(time.time() - t0, 1)
            job["error"] = ""
            log("%s 完成 %.1fs -> %s" % (job["id"], job["duration_s"],
                                        job.get("source_dir") or job.get("source")))
            return
        except Exception as e:
            last_error = str(e)
            log("%s 第 %d 次失败: %s" % (job["id"], attempts, last_error))
            if attempts < 2:
                job["seed"] = int(job["seed"]) + 101
                log("%s 重试 seed=%d" % (job["id"], job["seed"]))
                time.sleep(5)
    job["status"] = "failed"
    job["error"] = last_error
    job["duration_s"] = round(time.time() - t0, 1)


def main():
    retry_failed = "--retry" in sys.argv
    ledger = init_ledger()
    init_manifest()
    try:
        status = http_json("/api/status", timeout=10)
        if not status.get("ok"):
            raise RuntimeError("工作台状态异常")
        if not (status.get("comfyui") or {}).get("ok"):
            raise RuntimeError("ComfyUI 未连接")
    except Exception as e:
        log("预检失败: " + str(e))
        sys.exit(2)

    log("开始批次，共 %d 个任务" % len(ledger["jobs"]))
    for job in ledger["jobs"]:
        st = str(job.get("status", "pending"))
        if st in ("done", "ready", "review"):
            log("%s 跳过（%s）" % (job["id"], st))
            continue
        if st == "failed" and not retry_failed:
            log("%s 跳过（failed，--retry 可重跑）" % job["id"])
            continue
        log("---- %s · %s ----" % (job["id"], job.get("name", "")))
        run_job(job)
        write_json(LEDGER, ledger)

    done = sum(1 for j in ledger["jobs"] if j.get("status") in ("done", "ready"))
    failed = [j["id"] for j in ledger["jobs"] if j.get("status") == "failed"]
    log("批次结束: done=%d failed=%s" % (done, ",".join(failed) if failed else "none"))


if __name__ == "__main__":
    main()
