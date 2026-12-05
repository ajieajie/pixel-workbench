# 更新日志

本项目的版本号写在 `VERSION`，页脚与 `/api/status` 都会读它。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，日期为本地提交日期。

## [1.5.0] - 2026-12-04

### 新增

- **Stack Flow 体素切片通道（第 8 条）**：`stack_flow.py` 走「体素体积 → 水平切片 → 方向表」，零模型、零显存；12 种配方、4 档切片尺寸、2/8/16/32 方向烘焙
- 新接口 `GET /api/stack/kinds`、`GET /api/stack/status`、`POST /api/stack/generate`、`POST /api/stack/bake`、`POST /api/stack/quality`
- `quality.check_stack()`：切片专用质量门（层数 / 等尺寸 / 越界色 / 半透明 / 悬空 / 重心漂移 / 边缘裁切），与单图口径分开
- 结果卡支持逐帧旋转、按面板角度重烘、方向表下载；产出 `stack.json` + `sheet.json`（Godot）+ `sheet.aseprite.json`（Aseprite）
- `sprite_anim.assemble_side()`：单方向侧视图集装配

### 文档

- README 增加 §1.5 与通道表；`使用手册.html` 增加 §3.3 与附录接口

## [1.4.0] - 2026-12-02

### 新增

- **RD Flow 64 原生像素通道**：读 `workflows/18-pixel-rdflow64.json` 的真实节点，自动补长描述尾巴、32 位 seed、锁封神 24 色、透明底；带权重预热与节点探针，不可用时提示降级
- **API 用量台账**：`assets/out/usage.json` + `GET /api/usage`、`POST /api/usage/clear`，按通道汇总调用数 / 成功率 / 平均耗时
- **多 seed 对比**：同描述跑 2–8 个种子，结束后拼带标签的对比图
- **Aseprite / Godot 双导出**：`pipeline.to_aseprite_json()` 生成 `frameTags`；`/api/sheet` 支持 `format=godot|aseprite|both`
- **质量门收口**：`POST /api/quality_batch` 批量体检、`/api/process` 409、`/api/sheet` 400 预检、成品旁 `.quality.json`
- **工程化**：`VERSION`、`requirements.txt`、`tools/selftest.py`、`tools/verify_atlas.py`、`使用手册.html`
- 调色板新增 `fengshen`（封神 24 色）

## [1.3.0] - 2026-12-02

### 新增

- `quality.py` 质量门：整数倍网格、用色预算、调色板越界、半透明、孤立像素、描边覆盖、剪影空洞、边缘裁切、alpha 覆盖、尺寸共 10 项指标，自动识别 2/3/4/6/8/16× 放大图并降回 1× 计算
- 新接口 `POST /api/quality`（只算不写盘）；`/api/process` 响应增加 `quality` 字段
- 「导出」栏新增质量门一行：通过时显示色数与描边摘要，不通过直接列待修项

## [1.2.0] - 2026-11-27

### 新增

- 统一启动器 `launcher.ps1`：参数冲突、中文编码、并发重复启动、启动顺序四个问题已修
- 页面「启动本地服务」入口，服务未连通时可一键拉起并显示进度
- 注册 `pwbench://` 协议与登录自启，实现「打开 HTML 即用」
- PixelLab 通道打通（补 `Content-Type` 修 422），Token 存 `config.json`，页面只显示掩码；顶部显示额度
- 并入 pixelmon 的 57 套 GPL 调色板、30 个风格预设、像素网格吸附
- 「API 池」后端：读 `config.json` 的 `api_pool_path`，按 `usage_order` 自动降级
- 「纯代码」后端：18 类程序化素材（13 单体 + 5 地形），零模型零网络

## [1.1.0] - 2026-11-27

### 新增

- 本地服务 / ComfyUI 独立状态灯、重新连接、模型手动刷新、超时与中文错误提示
- 生成参数与后处理参数自动记忆，刷新后恢复
- 生成任务取消、失败重试、轮询断线重连；批量生成单张失败不阻断剩余任务
- 多选素材批量后处理，逐张显示结果并可中途取消
- 素材库文件名搜索，以及处理、拼表、下载、删除操作
- 后处理预览请求序号，避免旧结果覆盖新结果

## [1.0.0] - 2026-11-27

### 新增

- 首次公开：本地服务 + 单文件前端，覆盖生成 → 后处理 → 精灵表 → 素材库主流程
- MIT 许可与作者信息
