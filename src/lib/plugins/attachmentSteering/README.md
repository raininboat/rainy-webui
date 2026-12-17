# Rainy 附件插话插件

在自己的已保存聊天中启用消息队列，使用单个 Rainy 工作区 Codex 模型。生成过程中照常发送手写图、上传的图片或文档，可同时附文字。插件随 WebUI 编译，不需要另开服务、迁移数据或安装浏览器脚本。

插话沿用文字消息的时机。代理已有可留在上一条回复中的内容，且正在执行工具或刚收到工具结果时，才会尝试插入。正在输出正文、等待批准时仍排队。若本轮结束前没有合适时机或 Codex 拒绝接收，原队列走下一轮发送流程。

手写图沿用手写插件的所有权检查、WebP 编码和单次图片预算。普通上传沿用暂存附件的权限、24 小时有效期和按需读取规则，仅传本批次的文件名、路径和到期时间。机器文件选择器中的任意路径、其他机器和会话绑定的文件继续走原有队列。整个批次一起处理，避免只发送依赖附件的文字。

## 上游合并后核对

前端入口在本目录的 `index.ts`，后端入口在 `backend/open_webui/plugins/attachment_steering/__init__.py`。宿主有以下接入点。

| 文件 | 核对内容 |
| --- | --- |
| `Chat.svelte` | `usesBackendQueue` 允许当前模型的已暂存上传进入后端队列，保留会话、用户及队列开关检查 |
| `MessageInput/QueuedMessageItem.svelte` | 暂存图片使用文件名，避免把工作区路径当作 WebUI 图片 ID |
| `utils/agents/runner.py` | 有附件时调用插件，接收成功后才写入会话，拒绝时保留队列 |
| `utils/agents/codex.py` | `turn/steer` 与 `turn/start` 共用文本及图片输入格式，限定当前回合 |
| `utils/subagents.py` | 入库和回显保留附件引用，接收期间新到的消息跟随正在生成的回复 |

回归可运行 `PYTHONPATH=backend python -B -m unittest discover -s test/rainy -v` 和 `npm run test:frontend -- --run src/lib/plugins/attachmentSteering`。联调时验证手写图单独发送、图片和文档混合发送、生成结束时回退、连续补发及刷新后的历史记录。
