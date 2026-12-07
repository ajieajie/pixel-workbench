# 像素素材工作台 · Pixel Workbench

[![License: MIT](https://img.shields.io/badge/license-MIT-3DA639.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.5.0-7C4DFF.svg)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![CI](https://github.com/ajieajie/pixel-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/ajieajie/pixel-workbench/actions/workflows/ci.yml)

### 本地一条龙：生成 → 后处理 → 精灵表 → 素材库。6GB 显存跑通，0 云费，素材可商用。

<img src="assets/readme/hero.gif" width="900" alt="同一个角色：四向 4 帧 / 行走 6 帧 / 攻击 6 帧，全部本地生成">

### 三行跑起来

```bash
git clone https://github.com/ajieajie/pixel-workbench.git && cd pixel-workbench
py -3 -m venv .venv && .\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy config.example.json config.json    # 只填你要用的通道；全空也能跑零模型的两条
```

然后双击 `像素工作台.html`。没有显卡、没装 ComfyUI 也能先用 **Stack Flow** 和 **纯代码** 两条零模型通道出素材（毫秒级、可复现）。

<details>
<summary><b>English summary</b></summary>

**Pixel Workbench** — a local-first pixel art pipeline for game developers: generate → post-process → sprite sheet → asset library, all on your own machine.

- 8 generation backends: local ComfyUI, RD Flow 64 (native 64×64), Stack Flow (voxel slicing, zero model), PixelLab, Pollinations, API pool, pure-code, pixelmon
- 9-step post-processing: background removal, auto-crop, grid snapping, palette quantization, dithering, outline, alpha binarize
- Sprite sheets: 4×1 turnaround + 6×4 walk/attack, export Godot atlas JSON and Aseprite JSON
- Measured on an RTX 3060 Laptop 6GB: 768px image in 20–45 s, Stack Flow prop in 0.15–0.6 s, post-process under 1 s
- Zero cloud cost, MIT licensed, Windows one-click launcher (`注册一键启动.bat`)

Quickstart: `git clone` → `pip install -r requirements.txt` → copy `config.example.json` to `config.json` → double-click `像素工作台.html`.
No GPU? Use the two zero-model backends — they finish in milliseconds and are fully reproducible.

</details>

> 作者：锦鲤阿杰（[@ajieajie](https://github.com/ajieajie)）｜一个爱用国产 AI 做游戏的博主

**目录**：[效果预览](#效果预览) · [从仓库拉起](#〇从仓库拉起新机器) · [启动](#一启动) · [功能模块](#二四条功能模块) · [目录结构](#三目录结构) · [pixelmon 与 API 池](#四pixelmon-与-api-池怎么接的) · [常见问题](#五常见问题) · [实测记录](#六实测记录本机-rtx-3060-laptop-6gb) · [参与贡献](#八参与贡献)

---

## 效果预览

真实产出，没调色、没后期，全部是工作台里点出来的原图：

<img src="assets/readme/showcase.png" width="900" alt="Stack Flow 切片对照 / 霓虹小楼 / 纯代码 18 类样张 / 52 帧动作图集 / 局部修脸">

同一条产线，一个角色走完四向 → 行走 → 攻击，输出 PNG 图集 + JSON：

<img src="assets/readme/pipeline.png" width="900" alt="生成 → 后处理 → 精灵表 → 素材库，以及同一角色的四向 / 行走 / 攻击帧">

工作台本体（深色主题，八条生成通道 + 九步后处理 + 素材库）：

<img src="assets/readme/workbench.png" width="620" alt="像素工作台界面">

---

## 〇、从仓库拉起（新机器）

```bash
git clone https://github.com/ajieajie/pixel-workbench.git
cd pixel-workbench
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy config.example.json config.json   # 按自己的 ComfyUI / 模型 / Token 改一遍
```

仓库里**没有**两样东西，需要自己准备：

- `vendor/pixelmon/` —— 第三方项目 [grymmjack/pixelmon](https://github.com/grymmjack/pixelmon)（MIT），体积大且可自行 clone，请 `git clone https://github.com/grymmjack/pixelmon.git vendor/pixelmon` 后使用；调用它的通道、`palettes.json`、`presets.json` 都来自那里
- `video_project/` —— 本机的视频工程与渲染中间件，不含任何工作台功能

`config.json` 已在 `.gitignore` 里，存了 Token 也不会被提交。

**许可**：本项目代码采用 [MIT](LICENSE)。`palettes.json` / `presets.json` 由 pixelmon 的数据重建，调色板原始出处为各开源调色板集合，遵循其原许可；`vendor/pixelmon` 为 MIT。内置素材仅作示例，商用请自行确认。

---

## 一、启动

**推荐：双击 `像素工作台.html`** —— 服务没开时，页面顶部会亮一条提醒，内含「启动本地服务」按钮，点一下即自动拉起工作台与 ComfyUI；ComfyUI 加载期间页面持续检测，好了自动变绿，不需要刷新。

首次使用建议双击一次 **`注册一键启动.bat`**（约 10 秒，无需管理员权限），它会做两件事：

1. 注册 `pwbench://` 协议 —— 页面上的启动按钮才能调起本地启动器；
2. 写入登录自启 —— 以后开机登录即静默启动两个服务，**双击 HTML 直接就能用**。

两个细节：

- 页面按钮第一次点击时，Chrome 会弹「是否允许打开 wscript.exe」，点允许即可；之后每次点击都可能再确认一次，这是浏览器的安全限制，页面自身无法绕过（网页没有权限直接运行本地程序）。
- 不想常驻显存就双击 `取消自启.bat`，之后改为需要时手动点页面按钮（或双击 `启动全部.bat`）。

| 脚本 | 作用 |
|---|---|
| `注册一键启动.bat` | 注册协议 + 登录自启（只需一次） |
| `取消自启.bat` | 移除上述两项 |
| `启动全部.bat` | 手动启动 ComfyUI + 工作台，并打开页面 |
| `启动工作台.bat` | 只启动工作台（不占显存，云端通道与后处理可用） |
| `launcher.ps1 status / stop` | 查看状态 / 停止两个服务 |

服务状态都写在 `logs\launcher.log`；ComfyUI 与工作台的输出分别在 `logs\comfyui.*.log`、`logs\workbench.*.log`。启动器带并发锁，重复点击不会拉起第二个 ComfyUI。

> ComfyUI 直接由 venv 里的 python 拉起，不经过 `启动-ComfyUI-6GB.bat`（那个脚本里的中文注释在非 UTF-8 控制台会解析失败）。

> 打开方式：双击 `像素工作台.html` 就行。服务没起时页面会自己调 `pwbench://` 把工作台和 ComfyUI 一起拉起来；ComfyUI 冷启动的 60–120 秒里页面每 5 秒探一次，连上后自动灌入底模 / LoRA / pixelmon 信息并点亮状态灯，不用手动点「重新连接」。

### v1.5 新增

- **Stack Flow 通道（第 8 条）**：`stack_flow.py` 走「体素体积 → 水平切片 → 方向表」，零模型、零显存、纯本地；12 种配方 / 4 档切片尺寸 / 2·8·16·32 方向烘焙，单件 0.15–0.6 秒
- 新增接口 `GET /api/stack/kinds`、`GET /api/stack/status`、`POST /api/stack/generate`、`POST /api/stack/bake`、`POST /api/stack/quality`
- `quality.check_stack()`：切片专用质量门（层数 / 等尺寸 / 越界色 / 半透明 / 悬空 / 重心漂移 / 边缘裁切），不与单图口径混用
- 结果卡内置逐帧旋转预览、`烘焙` 重烘与方向表下载；产出 `stack.json` + `sheet.json`（Godot）+ `sheet.aseprite.json`（Aseprite）

### v1.4 新增

- **RD Flow 64 原生像素通道**：读 `workflows/18-pixel-rdflow64.json` 的真实节点（`RDFlow64Loader` / `RDFlow64Generate` / `SaveImage` ×2 / `ImageScale`），自动补长描述尾巴、`seed >>> 0`、锁封神 24 色、透明底；短句不再糊成一团。新增「预热权重」与状态探针（权重文件 + 节点注册），不可用时提示降级到本地通用通道
- **API 用量台账**：`assets/out/usage.json` + `GET /api/usage`、`POST /api/usage/clear`；生成页卡片按通道汇总调用数 / 成功 / 失败 / 平均耗时，并列出最近 15 条。只记本机经手任务，不猜平台余额
- **多 seed 对比**：同描述跑 2–8 个种子（去重、并发 2），全部结束后自动拼带 14px 标签条的对比图；`make_sheet(labels=)` 支持逐格标签
- **Aseprite / Godot 双导出**：`pipeline.to_aseprite_json()` 生成带 `frameTags` 的 Aseprite JSON；`/api/sheet` 支持 `format=godot|aseprite|both`，坐标随导出倍率同步缩放；新增 `tools/verify_atlas.py` 校验 PNG 与两份 JSON 是否自洽
- **质量门收口**：`POST /api/quality_batch`（4 线程、批量 CSV）、`/api/process` 409 拦截、`/api/sheet` 400 预检、成品旁 `.quality.json`；前端弹确认后可 `force` 重试
- **工程化**：`VERSION`（1.4.0）、`requirements.txt`、`tools/selftest.py`（8 项自检）、`使用手册.html`（8 章，左侧粘性目录）、顶栏手册入口
- 调色板新增 `fengshen`（封神 24 色，取自 18 号工作流）

### v1.3 新增

- 新增 `quality.py` 质量门：把像素教材里的硬规则变成 10 项可判定指标（整数倍网格、用色预算、调色板越界、半透明、孤立像素、描边覆盖、剪影空洞、边缘裁切、alpha 覆盖、尺寸），自动识别 2/3/4/6/8/16× 放大图并降回 1× 再算
- 新接口 `POST /api/quality`（只算不写盘）；`/api/process` 的响应多一个 `quality` 字段
- 「导出」栏新增「质量门」一行：通过显示色数/描边/孤立摘要，不通过直接列待修项
- 规则来源：`Pixel Logic`、`So you want to learn pixel art?` 与像素教材通用检查项，详见 `docs/资源接入评估.md`

### v1.2 新增

- 全新的 `launcher.ps1` 统一启动器：`$args` 冲突、中文编码、并发重复启动、启动顺序四个问题已修
- 页面新增「启动本地服务」入口，服务未连通时可一键自动拉起，并显示启动进度
- 注册 `pwbench://` 协议与登录自启，实现「打开 HTML 即用」
- 启动器输出独立日志，失败原因可直接查
- PixelLab 通道打通：修掉请求缺 `Content-Type` 导致的 422，Token 存在 `config.json`，页面只显示掩码
- 顶部徽标显示 PixelLab 额度（调 `/v2/balance`，后台线程刷新，不拖慢状态轮询）
- 并进 pixelmon 的三件东西：57 套 GPL 调色板、30 个风格预设、像素网格吸附（详见第五节）
- 新增「API 池」后端：读 `config.json` 里 `api_pool_path` 指向的密钥台账，按 `usage_order` 自动降级（未配置则该后端不启用）
- 新增「纯代码」后端：18 类程序化素材（13 单体 + 5 地形），零模型、零网络、毫秒级、可复现
- 打通 pixelmon 通道：装它自带的调色板节点包，用 `SSD-1B` + `pixel_art_xl` 覆盖默认底模，64px 单张约 50 秒

### v1.1 新增

- 本地服务 / ComfyUI 独立状态灯、重新连接、模型手动刷新、超时与中文错误提示
- 生成参数与后处理参数自动记忆；刷新页面后恢复
- 生成任务取消（同步中断 ComfyUI）、失败按上次参数重试、轮询断线自动重连
- 批量生成时单张失败不阻断剩余任务
- 多选素材批量后处理，逐张显示成功 / 失败，支持中途取消
- 素材库文件名搜索，以及处理、拼表、下载、删除操作
- 后处理预览增加请求序号，避免快速拖动参数时旧结果覆盖新结果

依赖：Python 3.10+ 以及 `pillow`、`numpy`。建议把环境放在项目内的 `.venv`，不和 ComfyUI 的 venv 混用；也可以放到任意路径，用环境变量 `PB_PYTHON` 或 `config.json` 的 `python_exe` 指过去。

启动器按 `PB_PYTHON` → `config.json` 的 `python_exe` → 项目 `.venv` → ComfyUI 的 venv → `py -3` → PATH 的顺序逐个探测，并且必须真的 `import PIL, numpy` 通过才采用，所以不依赖系统 PATH。

重建环境（换机器或误删时）：

```
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

---

## 二、四条功能模块

### 1. AI 生成（八条通道，界面可切换）

| 通道 | 成本 | 速度 | 适合 |
|---|---|---|---|
| **Stack Flow** | 零成本、零模型 | 0.15–0.6 秒/件 | 建筑、街具、载具、道具的体素切片与 16 方向表，可复现 |
| **RD Flow 64** | 免费（吃本机显存） | 约 25–40 秒/张；预热后更快 | 真 64×64 原生像素、游戏小怪/角色/道具，默认锁封神 24 色 |
| **本地 ComfyUI** | 免费无限量 | 768px 约 20–45 秒/张 | 正式素材，可批量刷 |
| **PixelLab** | 免费额度 | 快（约 10 秒/张） | 角色 8 方向 / 透明底，Token 已配置，64–128px 出图最稳 |
| **Pollinations** | 免费无 key | 约 45 秒/张（限流） | 打草稿，有角标，不量产 |
| **API 池** | 各账号免费额度 | 10–60 秒/张 | 本地显存吃紧时的备用通道，自动降级 |
| **纯代码** | 零成本、零模型 | 毫秒级 | 基础角色 / 道具 / 地形块，参数化、可复现、可批量 |
| **pixelmon** | 免费（吃本机显存） | 64px 约 50 秒/张 | 想要 pixelmon 原版风格（SDXL + 像素 LoRA + 它自己的后处理） |

**本机实测最优配置（已设为默认）**

- 底模：`SSD-1B.safetensors`（SDXL 蒸馏轻量版，6GB 显存可跑）
- 像素 LoRA：`pixel_art_xl.safetensors`，强度 `0.85`
- 画布：`768×768`，步数 `28`，CFG `7.0`，采样器 euler / normal
- 提示词模板：`pixel art, a single {主体}, one subject only, centered, full body, plain flat white background, no scenery, no map, no grid, game sprite, 16 bit`
- 负向提示词已预填，主要压制「画成地图 / 多个主体 / 写实」

> 换成 SD1.5 组合（`v1-5-pruned-emaonly` + `PixelArtRedmond15V-SD15`）也能用，速度更快但单体服从度差，容易把"史莱姆"画成一张贴图地图 —— 这是 SD1.5 的能力天花板，不是参数问题。

生成完可勾选「自动后处理」，一步出 32/48/64 的成品。生成中可点「取消当前任务」；失败后可按上次参数重试。提示词、Seed、步数、模型、自动处理等配置会保存在浏览器本地。

> 实测：同一 seed 下，短提示词（只说 "a small blue slime"）+ 512 画布有概率输出成横向重复的贴图阵列；同一 seed 换 768 画布 + 完整模板提示词则是干净的单体史莱姆。所以缩短提示词后如果出图变成纹理条，先把主体、单个、居中、白底写全，或把画布调回 768。工作台在提示词缺这些约束时会弹一条轻提示。

### 1.1 纯代码通道（零模型、零网络）

`gen_code.py` 是一个不依赖任何模型和网络的程序化生成器：用椭圆 / 矩形 / 胶囊 / 三角 / 多边形拼剪影，加上自上而下的光照梯度与五官细节，最后复用 `pipeline` 的调色板量化、Alpha 二值化与描边出图。

- 13 种单体：史莱姆、幽灵、蝙蝠、蘑菇怪、哥布林、骷髅、药水、长剑、钥匙、红心、宝石、金币、宝箱
- 5 种可平铺地形：砖墙、草地、石板、木板、水面（四边无缝，直接当 tile）
- 可调：32–128px、57 套调色板任选、描边开关、Seed（同一 Seed + 同参数必得同一张）
- 出图直接是硬边透明底，不用再做抠图和后处理；毫秒级，适合先铺量再用 AI 精修

> 这条路线的意义不是替代模型，而是给「我就是想要一个 64px 的绿史莱姆，别等 50 秒」这类需求一个确定性的兜底：`gen_code.generate(kind, size, palette, seed, outline, tile)` 也可单独当库用。18 类样张见 `assets\out\code_samples.png`。

### 1.2 pixelmon 通道

工作台把 `vendor\pixelmon\pixelmon.py` 当子进程调用，走它自己的完整管线（提示词改写 → SDXL 采样 → 像素化 / 调色板 / 缩放到 `--out`），然后补一步抠底（pixelmon 默认铺纯色底，透明底要走它的 `--transparent`，那需要额外的 BiRefNet 模型，本机没有）。

- 底模 `SSD-1B.safetensors` + `pixel_art_xl.safetensors`，20 步，128px 画布采样后缩到 32/48/64/128
- 页面可选 pixelmon 的风格词（clean / 16bit / finalfantasy / detailed / cute，也可组合），走它的 `--style`
- 调色板直接读 `--list-palettes`（PICO-8 / ENDESGA-32 / DAWNBRINGER-16 / NES / GAMEBOY / C=64 / Custom），与工作台的调色板 key 按「去符号小写」对齐
- 实测 64px 单张 47.8 秒（6GB 显存），出图自带描边与配色，和本地 ComfyUI 通道是两种味道

### 1.3 pixelmon 四向 + 动作帧

页面「生成后端 → pixelmon」里打开 **四向 + 动作帧** 开关，主按钮会改走 `POST /api/sprite_anim`，后台执行一条长任务，不再按单张生成：

1. `pixelmon.py --moves walk,attack --directions 4 --view topdown --size 128`
2. 先画正面 standing 参考（`*_ref.png`），再按 s / e / n / w 四个方向各画一遍；每个方向再按 OpenPose 骨架逐帧画 walk / attack，共约 52 帧
3. 本机 `controlnet-openpose-sdxl.safetensors` 是专用模型，`build_graph` 里跳过只适用于 union 的 `SetUnionControlNetType`，`ControlNetLoader` 直连 `ControlNetApplyAdvanced`
4. 四向和逐帧原来靠 BiRefNet 抠图，本机没有该模型：`sprites.py` 改成按纯色/渐变底色做边缘 flood fill（`_solid_mask`），不依赖 `rmbg` 节点
5. 画完由 `sprite_anim.py` 拼装：四向 4×1 / 2×2、每个动作 6×4（行序 down / left / up / right）、atlas.json，并打包 ZIP；左向统一用右向镜像，避免 pixelmon 的 w 视图仍朝右
6. 成品写到 `assets\sheet\anim_<日期>_<时分秒>_<四位随机>\`，页面结果区直接显示总览 / 四向 / 动作表，并提供 ZIP 与 atlas 按钮

耗时：128px、16–18 步、walk+attack、四向约 **30–45 分钟**（52 帧 × 约 40 秒）；只跑 walk 约 20 分钟。任务期间可取消，已完成帧会保留在输出目录。

### 1.4 RD Flow 64 原生像素

- 直接提交 `workflows/18-pixel-rdflow64.json`：节点 1 `RDFlow64Loader` → 节点 2 `RDFlow64Generate` → 节点 3 存 1×、节点 4 `ImageScale 256 nearest-exact` → 节点 5 存 `_preview4x`
- 出图固定 **64×64**，`background=transparent`，`palette` 传所选板的空格分隔 hex（默认 `fengshen` 24 色）
- 短提示词自动补 `RD_CAPTION_TAIL`（单主体、正面、透明底、平涂、单描边、无文字）；≥80 词或 ≥600 字符不补
- `steps` 4–40（默认 16）、`guidance` 1–10（默认 4.0）、`seed` 按 32 位无符号归一；`batch_size` 固定 1，靠「数量 / 多 seed」扩展
- 「预热权重」提交一张 4 步小图并丢弃，把 0.5GB 权重常驻显存；状态探针同时检查权重文件与 `RDFlow64Generate` 节点
- 本机实测：16 步单张约 40 秒（含首次加载），质量门 21–22 色、越界 0、描边覆盖 88%、无半透明

### 1.5 Stack Flow 体素切片（零模型）

和第 1.4 节的 RD Flow 平级，是第 8 条独立通道。思路来自 Sprite Stacking：把物件堆成体素体积，沿 Z 轴切成一层层透明 PNG，运行时按层错位叠回去，就有伪 3D 的立体感。

- `stack_flow.py` 里 12 个配方函数（建筑：霓虹小楼 / 街边摊 / 电玩城 / 牌楼；街具：路灯 / 灯箱 / 空调外机 / 售货机；载具：悬浮车 / 货箱堆；自然：像素树 / 石堆）
- 体积按「24 格基准高 → 目标切片尺寸」等比放大层数：64px 的霓虹小楼是 43 层，16px 只有 11 层，避免出成一张扁平板
- 颜色在体素阶段就锁定：`role_map()` 按色相把调色板分成墙/墙2/顶/强调/发光/金属/石/木/叶，暗面用 `tone_tables()` 在同色相 ±30° 内取暗档（不是 RGB 直接乘系数，深青会被拉成墨绿）
- 切片规则：每层外圈 1px 按朝向分暗部（back 1.08 / side 0.94 / front 0.74），**y 最大侧是正面**——招牌、窗、灯箱这些必须外凸 1–2 格，缩在里面会被上层盖住
- 导出 `layer_00.png … layer_NN.png` + `stack.json`（cell / layers / pivot / squash / palette / files）+ `preview.png` 4× 预览；开方向表则再烘 `sheet.png` / `sheet.json` / `sheet.aseprite.json`
- 服务端默认 `angles=16`，一次生成就带方向表（+0.26 秒）；前端结果卡用 sheet 逐帧播放，`旋转` 打开 320px 预览台，`烘焙` 可按面板角度重烘
- 质量门走 `quality.check_stack()`：层数区间、切片等尺寸、越界色、半透明、悬空（上层宽度 > 下层 1.5 倍，顶部 1/4 的屋檐不判）、重心漂移（> 画布 35% 才报）、边缘裁切
- 本机实测：build 80 ms、导出 43 层 + 4× 预览 270–420 ms、16 方向烘焙 79–120 ms；单件端到端 0.15–0.59 秒，常驻服务后无 import 开销

> 边界：v1 只做程序化体素，不接 AI 四视图（AI 画的多视图比例对不齐，切出来会歪）；不做 3D 编辑器和运行时，`.stack.json` 交给引擎自己叠。方向表里 0°/90°/180°/270° 是正面立面（billboard 堆叠的固有特性），45° 斜向帧才是立体感最强的那几张。目前只有霓虹小楼把窗铺到了四个面，其它配方的细节集中在正面，转背面会偏素。样例见 `assets/out/_stack_samples/seed_matrix.png`。

### 2. 后处理流水线

步骤可单独开关，参数实时预览（拖动滑块自动重算）：

1. **去背景** — 默认「主体隔离」：取边框色当背景、只保留最大连通主体，对花背景也稳；另有四角填充 / 四边填充 / 纯白阈值 / 绿幕色键
2. **裁剪并居中** — 裁到主体外接框，放到正方形透明画布，留边比例可调
3. **像素网格吸附** — 自动探测原生像素块（2/3/4/6/8px 或自动），把图重新对齐到真实网格，避免缩放后块边糊成半透明；这一步来自 pixelmon 的 snap 思路
4. **缩放到目标尺寸** — 16–192px，降采样可选「最近邻（锐利，推荐）/ 区域平均 / Lanczos」
5. **调色板量化** — 57 套固定调色板（PICO-8 / ENDESGA-32 / EGA / C64 / NES 55 / VGA / GameBoy…）或自适应 MedianCut，OKLab 最近色匹配
6. **有序抖动** — Bayer 4×4，强度可调，默认关
7. **去杂点** — 孤立同色小岛并入邻色，阈值 0–4
8. **描边** — 1–3px 外描边，任意颜色
9. **Alpha 二值化** — 硬边透明，游戏引擎友好

导出：整倍放大 1–16×，同时落盘 `xxx_1x.png`（游戏用）和 `xxx_x8.png`（预览用）；1× 时只保存一份。

批量处理：在右栏点「选择多张素材」，可复用当前全部参数一次处理最多 64 张，单张失败不会中断，结果写入 `assets/out/`。

### 3. 精灵表 / 动画

- 从生成结果、素材库或本地上传加入帧，顺序即播放顺序（可左右调序、删除）
- 列数、间距、单帧尺寸、放大倍数可调
- 实时循环播放预览，每行可命名动作（idle / walk / attack）并单独设帧率
- 导出 `sheet_xxx.png` + `sheet_xxx.json`（帧矩形 + 动画分组 + fps），Godot / Unity 可直接读
- v1.4 增加 **Aseprite JSON**（`sheet_xxx.aseprite.json`，含 `frameTags` 与逐帧 duration）：导出格式可选 Godot / Aseprite / 两者都导
- 导出后跑 `python tools/verify_atlas.py assets/sheet/sheet_xxx.png` 校验 PNG 与 JSON 是否自洽

### 4. 素材库 / 资源导航

- 自动扫描 `assets/` 下的 gen / out / sheet / refs，缩略图墙 + 按组过滤 + 文件名搜索
- 每张素材可直接后处理、加入精灵表、下载或删除；删除精灵表时会同时删除同名 atlas
- 资源页内置 12 个免费素材站与许可标注（Kenney CC0、OpenGameArt CC-BY、CraftPix 禁止训练 AI 等）

---

## 三、目录结构

```
pixel-workbench\
├─ 像素工作台.html      前端（单文件，可直接双击）
├─ 使用手册.html        使用手册（单文件，8 章 + 粘性目录）
├─ server.py           本地服务（127.0.0.1:8765）
├─ pipeline.py         图像处理核心 + atlas / Aseprite 导出
├─ quality.py          像素质量门（10 项指标 + 切片专用 check_stack）
├─ sprite_anim.py      四向 + 动作帧装配（turnaround / 6×4 动作表 / atlas / ZIP）
├─ stack_flow.py       Stack Flow 体素切片（12 配方 / 切片 / 方向表烘焙）
├─ gen_code.py         纯代码生成器（零模型：13 类单体 + 5 类地形）
├─ launcher.ps1        统一启动器（起 ComfyUI / 服务 / 注册协议）
├─ VERSION             版本号（1.5.0）
├─ requirements.txt    pillow / numpy 版本约束
├─ 一键启动.vbs        协议与自启调用的静默入口
├─ 注册一键启动.bat    注册协议 + 登录自启（只需一次）
├─ 取消自启.bat        移除协议与自启
├─ 启动全部.bat        手动启动全部
├─ 启动工作台.bat      只启动工作台
├─ palettes.json       调色板库（57 套，含 pixelmon 的 GPL）
├─ presets.json        pixelmon 风格预设（30 个）
├─ config.json         通道配置（首次保存设置后生成）
├─ tools\
│  ├─ selftest.py         8 项环境自检（依赖 / 权重 / ComfyUI / 磁盘 / 端口）
│  ├─ verify_atlas.py     校验 PNG 与 atlas / Aseprite JSON
│  ├─ merge_palettes.py   重建 palettes.json（从 vendor\pixelmon 的 GPL 读）
│  └─ import_presets.py   重建 presets.json（从 vendor\pixelmon 的 presets 读）
├─ workflows\
│  └─ 18-pixel-rdflow64.json  RD Flow 64 的 API 工作流模板
├─ vendor\pixelmon\    pixelmon 源码（CLI 通道直接调用；调色板 / 预设 / 网格吸附另被工作台复用）
├─ logs\               启动器 / ComfyUI / 服务日志
├─ assets\
│  ├─ gen\             原始生成图（含 API 池的 pool_*、pixelmon 的 px_*、纯代码的 code_*）
│  ├─ out\             后处理成品 + Stack Flow 的 stack_<kind>_<seed>\（切片目录）
│  ├─ sheet\           精灵表 + atlas
│  └─ refs\            上传的参考图
```

---

## 四、pixelmon 与 API 池怎么接的

**pixelmon（grymmjack/pixelmon）** 是把 ComfyUI + SDXL + Pixel Art XL 包成一条命令的 CLI。它的 `download-models.sh` 默认要 `sd_xl_base_1.0`（6.9GB）、BiRefNet、controlnet-depth/union、inpainting UNet、IPAdapter + CLIP-ViT-H、Hunyuan3D 等约 7.6GB，本机 F 盘空间和 6GB 显存都不划算，所以分两层接：

1. **CLI 通道（已跑通）**：节点包只装它自带的 `pixelart_palette`（PixelArtPalette / SeamlessTile / TilePreview / CircularVAEDecode，内置 GPL 调色板），底模换成本机现成的 `SSD-1B.safetensors` + `pixel_art_xl.safetensors`，用 `--base` / `--lora` 覆盖默认，绕开 `--transparent`（那会触发 BiRefNet 的 RemoveBackground 节点）。实测 64px 单张 47.8 秒。
2. **可复用的零件（不依赖模型）**：调色板、网格吸附、预设直接进工作台。

| 取用 | 落地位置 | 说明 |
|---|---|---|
| 64 套 GPL 调色板 | `palettes.json` | 去掉与内置重复和 >96 色的，合并成 57 套（PICO-8、ENDESGA-16/32/64、EGA、C64、NES 55、SEGA、ZX Spectrum…） |
| 像素网格吸附 | `pipeline.py: detect_pixel_size / snap_grid` | 对 2–16px 的候选网格做对齐误差比较，取最小可信网格，再降采样+最近邻还原 |
| 30 个成品种类预设 | `presets.json` + 页面「pixelmon 预设」 | 提示词、负向词、目标尺寸、调色板、透明、吸附一次套好 |
| 完整出图管线 | 页面「pixelmon」通道 | 服务端调 `pixelmon.py`，`--size 128 --out 32/48/64/128`，再补一步四角抠底 |

它的 `--depth` / `--transparent` / `--animate` 仍依赖没装的模型和节点，不做假接入；要开这些，在 `vendor\pixelmon` 里跑它自己的 `install.sh` + `download-models.sh`（约 7.6GB）。

**API 池**是可选后端，需要你自己在一份密钥台账 JSON 里登记 provider 与 key，再把路径写进 `config.json` 的 `api_pool_path`（工作台只读不写）：

- 页面「API 池」通道可选具体 provider，或「自动降级」
- 自动链按台账 `usage_order` → `usage_order_general`，跳过 `status: excluded` 的（当前是 spriteai），实测链为 pixellab → meowa → freeai → aihorde
- 实际调用走 `config.json` 的 `pixel_api_script` 指定的脚本（需自行实现 `-p provider -t prompt --size N --out 目录` 这套入参），密钥/异步轮询/用量记录都在它那边，工作台不重复实现
- 失败信息带上游原文（缺库、401、429 都能直接看到）

> 依赖：`pip install requests`（artgen.py 需要；本机已装 2.34）。

---

## 五、常见问题

**页面提示 Failed to fetch / 模型一直加载中** — 点页面顶部「启动本地服务」，等 10 秒左右工作台就会起来；ComfyUI 首次加载要 60–120 秒，期间状态灯显示「未连接」属正常。若点击后毫无反应，说明协议没注册：双击一次 `注册一键启动.bat`。

**双击 HTML 没有自动启动** — Chrome 规定页面只能用「真实点击」调起本地程序，纯自动触发会被拦。所以兜底有两条：点页面上的启动链接，或依赖登录自启（已注册时无需任何操作）。

**ComfyUI 显示未连接** — 用 `启动-ComfyUI-6GB.bat`（或你自己的 ComfyUI 启动脚本，路径填进 `config.json` 的 `comfyui_dir`）启动，等状态栏变绿，再点「重新连接」或底模右侧「刷新」。服务端是 Python 代理，不需要浏览器直接跨域访问 ComfyUI。

**显存不足 / OOM** — 画布降到 512，或改用 `启动-ComfyUI-省显存模式.bat`。本机 6GB 实测 768×768 正常。

**PixelLab 不可用** — 到 api.pixellab.ai 注册取 Token，填进「设置」，会存到本地 `config.json`，不会进 HTML。

**Pollinations 返回 402** — 免费通道单 IP 有冷却（约 45 秒/张），等一会儿再点，或改用本地通道。

**生成的东西像地图不像单体** — 换 SSD-1B 底模（默认已是），并把提示词里的 `{主体}` 写成具体的「一个什么」，不要只写品类。

**CraftPix 素材** — 可商用但要看清站点许可：禁止转售源文件，**禁止拿来训练 LoRA**。

---

## 六、实测记录（本机 RTX 3060 Laptop 6GB）

| 项目 | 结果 |
|---|---|
| SD1.5 + PixelArtRedmond15V，512px，24 步 | 首图 ~26 秒，后续 ~7 秒 |
| SSD-1B + pixel_art_xl，768px，28 步 | ~20–45 秒/张 |
| 后处理（512 → 64，含抠图+量化） | < 1 秒 |
| Pollinations 单张 | 约 5–45 秒（视限流） |
| 精灵表 4 帧 64px | < 1 秒 |
| 直接打开 HTML + 跨域模型/素材加载 | 通过，控制台无错误 |
| 生成取消 | 通过，ComfyUI 队列同步清空，状态为 cancelled |
| 批处理 2 成功 + 1 个无效路径 | 通过，返回 2 成功 / 1 失败，不中断 |
| 参数刷新恢复 | 通过，提示词、数量、目标尺寸与自动处理均恢复 |
| 协议拉起（`pwbench://start`） | 通过：2 秒起工作台，约 60 秒后 ComfyUI 就绪 |
| 登录自启 | 已写入 HKCU Run，下次登录静默启动 |
| 网格吸附（768 的 SDXL 单体图） | 识别为 2px 块，0.12 秒；吸附后 64px、11 色（PICO-8）无残留半透明块边 |
| 网格吸附（PixelLab 64 图） | 识别为 1，直接放行，不会误伤已经是整数像素的图 |
| pixelmon 预设套用（哥布林） | 提示词、64px、ENDESGA-32、自动后处理、吸附一次到位 |
| API 池（freeai） | 通过：1024×1024、约 50 秒；台账降级链与失败原样透出 |
| API 池（artgen 缺 requests） | 已修：装 2.34 后 freeai/aihorde 通道正常调用 |
| 状态接口 | 292ms（PixelLab 额度改后台线程后不再阻塞） |
| 纯代码 18 类样张（118px 单元格） | 全部可辨认；heart 首版因 HSV 抖动把 value 压到 0.15 变黑，已修；gem 因多边形射线法把负斜率截断成 1e-9 变成方块，已修 |
| 纯代码 64px 哥布林 ×3（同 seed 组） | 3 张 < 0.1 秒，输出严格 64×64 透明底 |
| Stack Flow 单件（64px，43 层，含 16 方向表） | 端到端 0.48–0.59 秒；拆分：build 80ms / 导出 270–420ms / 烘焙 79–120ms |
| Stack Flow 三配方 × 两 seed（6 件） | 合计 1.29–1.66 秒；其中售货机 27 层 0.15 秒、悬浮车 24 层 0.15 秒 |
| Stack Flow 切片质量门 | 43 层 / 9 色 / 越界 0 / 半透明 0 / 悬空 0 / 等尺寸 true，一次通过 |
| 纯代码 32px 砖墙（PICO-8，关闭描边） | 通过，四边无缝 |
| pixelmon CLI（SSD-1B + pixel_art_xl，20 步，64px） | 47.8 秒/张，调色板 ENDESGA-32 生效 |
| pixelmon 通道（页面点击） | 通过：约 50 秒出图，自动抠底，结果 64×64 透明底 |
| pixelmon 四向 + 行走/攻击（128px，16 步） | 通过：52 帧约 45 分钟；四向 4×1、walk/attack 6×4、atlas、ZIP 自动生成；左向由右向镜像 |
| RD Flow 64（16 步，`fengshen`，透明底） | 通过：64×64、约 40 秒/张；质量门 21 色 / 越界 0 / 描边 88.5% / 半透明 0 |
| RD Flow 多 seed（20261202、42） | 通过：两张均 PASS（22 色 / 越界 0），带标签对比图 130×78 |
| 多 seed 对比拼表（2×2 + 标签） | 通过：140×158、4 帧、每格 14px 标签条，atlas `label_h=14` |
| Aseprite 导出（双格式 + 两行动作） | 通过：4 帧、2 个 `frameTags`；duration 167/167/100/100ms 与 6/10fps 一致 |
| `tools/verify_atlas.py` | 通过：PNG 尺寸、帧矩形、帧数、sourceSize、duration、tags 全部自洽 |
| 质量门批量体检（3 张） | 通过：0/3 PASS，CSV 落盘；放大图、越界色、孤立像素均给出中文原因 |
| 用量台账（5 次：3 成 2 败） | 通过：`total=5 / ok=3 / fail=2`，按通道聚合与最近 15 条正确 |
| 409 / 400 拦截 | 通过：4× 预览 `/api/process` 返回 409；含放大帧 `/api/sheet` 返回 400 + bad_frames，force 后 200 |

---

## 七、可继续扩展的方向

- 接 ComfyUI 的 ControlNet，用现成精灵表锁定姿势做同角色多动作（pixelmon 的 `--depth` 就是这个思路）
- 加 Critter / 动画帧插值节点，从单帧生成走路循环
- 从 Lospec 拉全量调色板（现在是 pixelmon 的 57 套，可继续扩）
- 用 `pipeline.py` 的 `process()` 编写自定义批处理脚本（工作台已内置多选批处理）

---

## 八、参与贡献

- 提交前跑 `python tools/verify_repo.py`（密钥 / JSON / README 链接）与 `python tools/selftest.py`（环境与端口）
- 代码约定、Issue 要求见 [CONTRIBUTING.md](CONTRIBUTING.md)；安全问题走 [SECURITY.md](SECURITY.md) 的私密通道，不要在 Issue 里贴 Token
- 每个版本改了什么见 [CHANGELOG.md](CHANGELOG.md)；使用说明见 `使用手册.html`，内部资源评估记录在 `docs/资源接入评估.md`
- 代码以 [MIT](LICENSE) 发布；素材与第三方项目的许可见上文「许可」一节

如果这个工作台帮你省了时间，点个 Star 就够了。

