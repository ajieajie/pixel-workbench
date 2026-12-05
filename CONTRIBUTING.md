# 贡献指南

感谢愿意一起改这个工作台。它是单人维护的本地工具，优先接受**小而聚焦**的 PR：一个 PR 只做一件事，说清动机和验证方式。

## 开发环境

- Windows 10/11 + PowerShell 7（启动器与 `.bat` 是 Windows 专属；纯后端逻辑在 Linux/macOS 也能跑）
- Python 3.10+
- 依赖只有 `pillow`、`numpy`，API 池通道另需 `requests`

```powershell
git clone https://github.com/ajieajie/pixel-workbench.git
cd pixel-workbench
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy config.example.json config.json   # 按自己的路径与 Token 改；这个文件不会进库
```

启动：双击 `像素工作台.html`，或 `pwsh -NoProfile -File launcher.ps1 workbench`（只起工作台，不占显存）。服务默认 `127.0.0.1:8765`。

## 提交前自检

```powershell
.\.venv\Scripts\python.exe tools\selftest.py      # 环境 / 依赖 / 端口
.\.venv\Scripts\python.exe tools\verify_repo.py   # 密钥、JSON、README 链接
.\.venv\Scripts\python.exe -m compileall -q .     # 语法
```

改动涉及精灵表导出时，再跑 `python tools/verify_atlas.py assets/sheet/<你的表>.png` 校验 PNG 与 JSON 自洽。

## 代码约定

- 后端只用**标准库 + Pillow + numpy**，不引入框架；新增重依赖需要先开 Issue 讨论
- 前端保持单文件 `像素工作台.html`（原生 JS，无构建步骤），不要把逻辑拆成需要打包的模块
- 新增生成通道时的固定套路：
  1. 后端加 `run_<通道>(jid, req)`，任务状态走统一的 `/api/job?id=`
  2. `server.py` 的 `/api/status` 增加该通道探针（不可用时前端要能提示降级）
  3. 前端 `setBackendUI()` / `readGenParams()` / `startGenerate()` 三处同步
  4. 产出目录写进 `docs/` 或 README 的目录结构一节
- 质量门指标要给出**中文、可执行**的原因，不要只返回布尔值
- 路径拼接用 `pathlib`，不要硬编码盘符；示例配置里一律留空或写占位符

## 提交信息

用一句话说清「改了什么 + 为什么」，可用中文。建议前缀：

```
feat: 新增 xxx 通道
fix: 修复 xxx 在 64px 下的越界
docs: 补充 Stack Flow 参数表
chore: 升级 Pillow 约束
```

## 绝对不要提交

- `config.json`、任何 `*token*` / `*.pem` / `.env`
- API 池台账（`art_apis.json` 之类）
- `logs/`、`__pycache__/`、`assets/gen/pool_*` 等运行产物
- 未授权的第三方素材（尤其是标记「禁止训练 AI」的站点资源）

`tools/verify_repo.py` 会挡一部分，但提交前请自己 `git diff --cached` 再看一眼。

## Issue

- Bug 请附：版本（`VERSION`）、系统、复现步骤、期望 / 实际、相关日志（**先删掉 Token 与绝对路径**）
- 功能建议请说明使用场景，以及是否愿意自己提 PR
- 使用问题先看 `使用手册.html` 与 README 的常见问题

## 许可

提交 PR 即表示同意以本项目的 [MIT 许可](LICENSE) 发布你的贡献。
