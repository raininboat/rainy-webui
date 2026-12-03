"""
title: Zotero 文库
description: 在当前聊天选择 Zotero 题录、笔记和原文段落。
version: 2.0.0
required_open_webui_version: 0.13.5
"""

import json
from uuid import UUID


class Action:
    icon_url = (
        "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 20 20'%3E"
        "%3Crect x='1' y='1' width='18' height='18' rx='4' fill='%233f6653'/%3E"
        "%3Cpath d='M6 5.5h8l-8 9h8' fill='none' stroke='white' stroke-width='1.8'/%3E%3C/svg%3E"
    )

    async def action(self, body, __event_call__):
        chat_id = str(UUID(body['chat_id']))
        # Both entry points use the same chat- and machine-authorized endpoint.
        code = (
            "if(location.pathname.replace(/\\/$/,'')!=='/c/'+" + json.dumps(chat_id) + ') return false;'
            "const btn=document.getElementById('rainy-zotero-toolbar');"
            'if(!btn?.isConnected) return false;'
            "if(btn.getAttribute('aria-expanded')!=='true') btn.click(); return true;"
        )
        if not __event_call__ or await __event_call__({'type': 'execute', 'data': {'code': code}}) is not True:
            raise ValueError('请在已保存的聊天右上角打开 Zotero 文库。')
