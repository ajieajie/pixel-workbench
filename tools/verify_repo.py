#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""仓库卫生自检：密钥、配置、JSON 完整性与 README 链接。

用法：python tools/verify_repo.py
CI 里会在每次 push / PR 时跑；本地提交前跑一遍也能挡住大部分误提交。

检查项
1. 敏感文件没有被跟踪（config.json / art_apis.json / *.pem / .env*）
2. 被跟踪的文本文件里没有常见密钥字面量
3. 关键 JSON 能解析（config.example.json / palettes.json / presets.json / workflows）
4. README 里的本地图片与文档链接真实存在
5. VERSION 是合法版本号
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_EXT = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".zip", ".ico", ".woff", ".woff2",
    ".ttf", ".mp4", ".aseprite", ".pyc", ".safetensors", ".onnx",
}

# 与 docs/SECURITY.md 里的口径保持一致；别把真实 token 写进这个文件
SECRET_PATTERNS = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("openai_key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{24,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("bearer_literal", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]{24,}")),
    ("assigned_secret", re.compile(
        r"(?i)\b(?:api[_-]?key|apikey|secret|secret_key|access[_-]?token|auth[_-]?token|password|passwd)"
        r"\b\s*[:=]\s*['\"]([^'\"]{12,})['\"]"
    )),
    ("pixellab_token", re.compile(r"(?i)pixellab[_\-]?token\s*[:=]\s*['\"]?([A-Za-z0-9\-_]{16,})")),
    ("url_with_password", re.compile(r"[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@")),
]

FORBIDDEN_TRACKED = [
    re.compile(r"(^|/)config\.json$"),
    re.compile(r"(^|/)art_apis\.json$"),
    re.compile(r"(^|/)\.env(\..+)?$"),
    re.compile(r"\.(pem|p12|pfx)$", re.I),
    re.compile(r"(^|/)secrets/"),
]

REQUIRED_JSON = [
    "config.example.json",
    "palettes.json",
    "presets.json",
    "workflows/18-pixel-rdflow64.json",
]

errors: list[str] = []
warnings: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def tracked_files() -> list[str]:
    """优先问 git；没有 .git 的源码包场景退化为遍历目录。"""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("utf-8", "ignore")
        files = [p for p in out.split("\0") if p]
        if files:
            return files
    except (OSError, subprocess.CalledProcessError):
        pass
    skip_dirs = {".git", "vendor", "logs", "__pycache__", ".venv", "node_modules", "video_project"}
    files = []
    for p in ROOT.rglob("*"):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & skip_dirs):
            files.append(p.relative_to(ROOT).as_posix())
    return files


def check_forbidden(files: list[str]) -> None:
    for f in files:
        for rx in FORBIDDEN_TRACKED:
            if rx.search(f):
                fail(f"敏感文件被 git 跟踪：{f}（应写入 .gitignore 并 git rm --cached）")
                break


def check_secrets(files: list[str]) -> None:
    scanned = 0
    for f in files:
        p = ROOT / f
        if p.suffix.lower() in SKIP_EXT or not p.is_file():
            continue
        if p.stat().st_size > 2_000_000:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        for lineno, line in enumerate(text.splitlines(), 1):
            for name, rx in SECRET_PATTERNS:
                m = rx.search(line)
                if not m:
                    continue
                # 空串 / 明显占位符放行
                value = m.group(1) if m.groups() else m.group(0)
                if value.strip("<>{}[]()_- ") == "" or value.lower() in {"your_token", "changeme", "xxx"}:
                    continue
                fail(f"疑似密钥 {name}：{f}:{lineno} → {m.group(0)[:40]}")
    print(f"[secret] 扫描 {scanned} 个文本文件")


def check_json() -> None:
    for rel in REQUIRED_JSON:
        p = ROOT / rel
        if not p.exists():
            fail(f"缺少 JSON：{rel}")
            continue
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            fail(f"JSON 解析失败：{rel} → {e}")
        except OSError as e:
            fail(f"读不了 {rel}：{e}")
    for p in sorted((ROOT / "workflows").glob("*.json")):
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            fail(f"工作流 JSON 解析失败：{p.name} → {e}")


def check_readme_links() -> None:
    readme = ROOT / "README.md"
    if not readme.exists():
        fail("缺少 README.md")
        return
    text = readme.read_text(encoding="utf-8", errors="ignore")
    links = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text)
    checked = 0
    for link in links:
        target = link.strip().split("#", 1)[0]
        if not target or "://" in target or target.startswith(("mailto:", "#")):
            continue
        # 去掉行内 title 与 URL 编码
        target = target.split(' "', 1)[0].replace("%20", " ")
        p = (ROOT / target).resolve()
        checked += 1
        if not p.exists():
            fail(f"README 链接指向不存在的文件：{target}")
    print(f"[readme] 校验 {checked} 个本地链接")


def check_version() -> None:
    p = ROOT / "VERSION"
    if not p.exists():
        fail("缺少 VERSION")
        return
    v = p.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", v):
        fail(f"VERSION 不是 x.y.z：{v!r}")


def main() -> int:
    files = tracked_files()
    print(f"[git] 跟踪文件 {len(files)} 个")
    check_forbidden(files)
    check_secrets(files)
    check_json()
    check_readme_links()
    check_version()

    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    if errors:
        print(f"\n自检未通过：{len(errors)} 个错误")
        return 1
    print("\n自检通过：无敏感文件、无密钥字面量、JSON 与 README 链接正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
