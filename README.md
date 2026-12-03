# Open WebUI · Rainy 工作区版

这是 Rainy 为自己的研究工作区维护的 Open WebUI 定制版。上游源码和通用使用文档见 [Open WebUI 上游仓库](https://github.com/open-webui/open-webui)和[上游文档](https://docs.openwebui.com/)。

## 工作区功能

- **Codex 聊天**提供底部状态栏、模型和推理力度选择、Fast 模式，以及原生会话重连。
- **Zotero 侧栏**可在聊天里浏览文库、预览 PDF，并将引用或选段插入输入框。
- **聊天附件**私有暂存 24 小时。点「存入收件箱」可把副本放进按新加坡日期归档的收件箱，同名文件自动编号。

## 构建与发布

站点由 SSO 网关通过 Unix socket 接入 Open WebUI，通过 Open Terminal 连接工作区。认证配置、Zotero 数据和收件箱由部署环境提供。

`dev` 用于开发、隔离测试和 GitHub Actions 候选构建。管理员在本地将候选签名合并到 `main`，以合并提交的 SHA 作为正式版本号。正式 wheel 经校验后部署，发布脚本负责备份和上线健康检查。[发布流程](docs/rainy-release.md)

上游更新从只读的 `upstream` 拉取，在 `dev` 上合入并验证。本版定制随自己的仓库发布。

## 来源与许可

上游原始说明、各语言翻译、横幅和赞助资料保存在[上游资料归档](docs/upstream/README.md)。

本仓库包含受 Open WebUI License 约束的代码及沿用原许可证的历史贡献。许可证条款、品牌要求和历史归属见 [LICENSE](LICENSE)、[LICENSE_NOTICE](LICENSE_NOTICE) 和 [LICENSE_HISTORY](LICENSE_HISTORY)。
