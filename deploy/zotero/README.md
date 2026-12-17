# Zotero 索引调度和文库同步

`rainy-zotero-index.timer` 每小时第 10 分钟以 `rainy` 身份检查增量，跳过 04:10 SGT。服务最长 40 分钟，错过一轮不补跑。需要时通过现有桌面唤醒接口启动 Zotero，再调用 CLI 的增量索引逻辑。文章级和段落级沿用 VPS 上的模型和切块设置。部分条目更新失败或遇到其他更新锁时，systemd 记录本轮失败，下一轮继续检查。

## 用户级调度

从本仓库根目录以 `rainy` 身份安装。

```sh
install -d "$HOME/.local/lib" "$HOME/.config/systemd/user"
install -m 0644 deploy/zotero/rainy-zotero-index.py "$HOME/.local/lib/"
install -m 0644 deploy/zotero/rainy-zotero-index.service deploy/zotero/rainy-zotero-index.timer "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now rainy-zotero-index.timer
TZ=Asia/Singapore systemctl --user list-timers rainy-zotero-index.timer --all
journalctl --user -u rainy-zotero-index.service -n 25 --no-pager
```

主机应已有 Zotero CLI、注册的桌面唤醒套接字和 Open WebUI 的 Python 环境。用户级任务由启用了 linger 的用户管理器维持。

## Open WebUI 的立即同步

使用本次交付包中已打好的 `rainy-zotero-library-sync.xpi`。在 VPS 桌面的 Zotero 10 打开「工具 → 插件」，从齿轮菜单选择「从文件安装插件」，粘贴 XPI 的绝对路径。交付包说明附有本次安装路径。按钮随带有该功能的 Open WebUI 签名版本上线。

需要重新制包时，由开发账号在 `open-webui-source` 仓库根目录运行 `python3 -m zipfile -c rainy-zotero-library-sync.xpi deploy/zotero/addon/manifest.json deploy/zotero/addon/bootstrap.js`，再将生成的 XPI 放入交付包。

Zotero 10.0.8 安装器要求声明 HTTPS 更新地址。本扩展使用保留的 `.invalid` 域名，后续版本仍通过交付包手动安装。

工作台与扩展共用 Zotero 数据目录下的私有 `.rainy-webui-sync-token` 文件。VPS 已配置该文件。新安装时可以用 `umask 077; set -C; openssl rand -hex 32 > "$HOME/Zotero/.rainy-webui-sync-token"` 创建。若使用自定义 Zotero 数据目录，WebUI 的 `RAINY_ZOTERO_STORAGE_DIR` 指向其 `storage` 子目录。凭据由服务在本机读取。

工作台管理员在已打开的聊天文库右上角点击「立即同步」。Zotero 先使用现有的个人库同步设置，然后工作台启动同一个索引服务。若同步期间索引服务已有一轮在运行，工作台等这一轮结束，再保证同步之后有新一轮检查。状态显示在文库标题下方。

实机验收时，先给已有条目补上传 PDF，确认 Zotero 正文可读，文章级记录和段落级记录都已更新。另选一份替换了 PDF 的条目，检查后段正文和旧分段的清理。状态和两级集合分别验证。
