# 安全策略

## 支持的版本

只有 `main` 上的最新版本会修安全问题，旧版本请先升级。

| 版本 | 支持 |
|---|---|
| 1.5.x | ✅ |
| < 1.5 | ❌ |

## 这个项目的攻击面

像素工作台是一个**只监听 `127.0.0.1` 的本地工具**，默认不对外提供服务。它会在本机读写 `assets/`、调用本地 ComfyUI（`8188`），并在你配置了 Token 时访问 PixelLab 等云端接口。因此重点关注：

- 服务被改成监听 `0.0.0.0` 后，同网段其他人可以直接调用你的生成接口和本机模型
- `config.json`、API 池台账（`api_pool_path`）里的密钥被误提交或随日志外泄
- 第三方依赖（Pillow / numpy / requests）的已知漏洞
- `vendor/pixelmon` 是外部项目，漏洞请报给上游

## 密钥约定

- `config.json` 存 Token，已在 `.gitignore` 中，**不要**为了「方便复现」把它提交上去
- 仓库只提供 `config.example.json`，Token 字段为空串
- 代码里只从 `config.json` 或环境变量（如 `PIXELLAB_TOKEN`）读取，不接受硬编码
- `tools/verify_repo.py` 会在 CI 里扫描常见密钥字面量；本地提交前也可以跑一遍
- 一旦怀疑泄露：先到对应平台吊销 / 轮换 Token，再处理 git 历史（`git filter-repo`），不要只删最新一次提交

> 注意：`.gitignore` 只能挡住「还没被跟踪」的文件。如果密钥已经进过历史，删文件不够，必须改写历史并强推，然后轮换密钥。

## 报告漏洞

请**不要**在公开 Issue 里贴 Token、内网地址或可利用细节。优先用 GitHub 的私密报告：

1. 打开仓库的 **Security → Advisories → Report a vulnerability**
2. 写清版本（`VERSION`）、复现步骤、影响范围
3. 我会在 7 天内回复；确认后一起约定披露时间

如果私密报告入口不可用，可以开一个不含细节的 Issue，只说「安全问题，请开私密通道」，我会把联系方式补上。

## 不在范围内

- 你自己改配置把服务暴露到公网导致的问题
- 第三方模型、LoRA、素材站的许可与内容问题
- 云端生成通道（PixelLab / Pollinations / API 池）本身的账号与计费争议
