# Rainy 手写提问插件

本插件随 WebUI 一起编译，使用原生 Svelte 组件和 FastAPI 路由。当前作用范围为 Rainy 工作区的单模型 Codex 普通会话。账号需要聊天上传权限。临时会话不启用手写。

点输入框的 **＋ → 手写 / 画图** 原位展开。半屏画纸最大高度 24 rem，横屏小窗口按窗口高度缩小。全屏和半屏复用同一个画布。点「完成」回到文字输入，再点缩略图继续改，或再打开一次画布添加另一张。点「发送」会连同暂存的文字和其他附件一起发送。平板默认开启仅触控笔。撤销栈只保留在当前编辑会话中。

## 维护范围

前端入口为本目录的 `index.ts`。每个 Chat 通过 Svelte context 提供独立的手写控制器。画布与位图编码从高分子课程的 ink.js、raster.js 移植，去掉了课程状态和页面级触控拦截。后端位于 `backend/open_webui/plugins/handwriting/`。

| 宿主接入点 | 上游合并后核对 |
| --- | --- |
| `src/lib/components/chat/Chat.svelte` | 安装会话控制器，恢复和保存草稿，在队列与提交前把本机画稿换成图片引用 |
| `src/lib/components/chat/MessageInput.svelte` | 挂载画布，绑定文件和普通发送事件，输入法保持收起 |
| `src/lib/components/chat/MessageInput/InputMenu.svelte` | 在上传旁挂载菜单项 |
| `src/lib/components/common/FileItem.svelte` | 分派手写缩略图与历史图，沿用移除回调 |
| `backend/open_webui/routers/rainy_chat_attachments.py` | 提供工作区授权和收件箱位置，注册专用路由 |
| `backend/open_webui/utils/agents/runner.py` | 发送本轮手写原图并扣减图片预算 |
| `backend/open_webui/utils/agents/codex_visualization_store.py` | 复用删除消息及对话后的通知，检查剩余引用 |

插件主体和宿主适配分开提交。需要暂时退回旧界面时，可先回退适配提交并重新构建。请保留手写目录，旧版本缺少手写图预览和输入支持。

## 存储和生命周期

- 未发送的手写图随当前标签页的输入草稿存入 sessionStorage。刷新可恢复，关闭标签页、清除站点数据或浏览器存储空间不足均可能丢失未发送内容。
- 发送时上传固定尺寸的 R2 图块。支持 gzip 的浏览器会尝试压缩至少 4 KiB 的画稿，体积变小才启用。服务器分别限制请求大小和解压大小，只接受有效的 R2 图块。
- 服务器用固定的 16 色表生成 1600 × 1000 的白底无损 WebP。原有 PNG 按原引用读取，无需迁移。聊天只保存 `type=handwriting` 和 `ink_id` 等引用信息。同一账号下，编码后字节一致的图片只保存一次。每账号 256 MiB，单图 2 MiB，达到 80% 提醒，满额拒绝新写入并保留本地草稿。
- `DATA_DIR/chat-handwriting/` 与普通附件和可视化快照分开。图片读取按账户隔离。聊天记录备份若要恢复手写图，也要保留此目录。手写图不执行普通附件的 24 小时过期规则。
- 消息删除后检查其他消息和分支引用。未完成的上传有 24 小时保护期，之后在后续上传或删除操作中检查。仅清理没有引用的文件，不需要新增定时任务。
- 保存和存入收件箱均保留实际文件格式。复制标注会用白底色表还原画稿并新建草稿，原消息不变。仅本轮的手写原图作为图片直接送给模型。
- 画纸、色块、草稿缩略图、消息和大图均跟随 WebUI 的明暗主题。插件只在显示时映射颜色，暗色下保留红蓝笔的色相。预览用的本地 Blob URL 加上 `#rainy-handwriting`，让移到页面根部的放大图也沿用同一规则。普通图片、画稿数据、下载和模型输入不受主题影响。

## 升级核对

在仓库根目录运行 `PYTHONPATH=backend python -B -m unittest discover -s test/rainy -v` 和 `npm run test:frontend -- --run src/lib/plugins/handwriting`。合并后应检查普通附件仍可预览、临时聊天不显示手写、两张图可和文字一起发送、旧 PNG 和新 WebP 在明暗两种主题下可查看、放大和复制标注、分支仍引用时原图可读。实际平板还需核对笔尖跟随、防误触和旋转屏幕。
