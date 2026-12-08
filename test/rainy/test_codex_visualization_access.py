"""Regression checks for serving Codex Visualize under the saved reply's access rules."""

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException


def load_router(chats):
    models = ModuleType('open_webui.models.chats')
    models.Chats = chats
    auth = ModuleType('open_webui.utils.auth')
    auth.get_verified_user = lambda: None
    source = Path(__file__).resolve().parents[2] / 'backend/open_webui/routers/codex_visualizations.py'
    spec = importlib.util.spec_from_file_location('codex_visualization_router_under_test', source)
    router = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'open_webui.models.chats': models, 'open_webui.utils.auth': auth}):
        spec.loader.exec_module(router)
    router.asyncio = SimpleNamespace(to_thread=AsyncMock(side_effect=lambda read, *args: read(*args)))
    return router


class CodexVisualizationAccessTests(unittest.IsolatedAsyncioTestCase):
    artifact = 'a' * 32

    async def test_only_the_registered_completed_card_returns_json(self):
        card = {'type': 'codex_visualization', 'id': self.artifact, 'status': 'completed', 'title': 'Growth'}
        chats = SimpleNamespace(
            has_chat_access=AsyncMock(return_value=True),
            get_message_by_id_and_message_id=AsyncMock(return_value={'role': 'assistant', 'output': [card]}),
        )
        router = load_router(chats)
        snapshot = b'<canvas></canvas><script>new Chart()</script>'
        with patch.object(router, 'read_visualization', return_value=snapshot) as read:
            response = await router.get_visualization('chat', 'reply', self.artifact, 'user')
        chats.has_chat_access.assert_awaited_once_with('chat', 'user')
        chats.get_message_by_id_and_message_id.assert_awaited_once_with('chat', 'reply')
        read.assert_called_once_with('chat', 'reply', self.artifact)
        self.assertEqual(response.media_type, 'application/json')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(
            json.loads(response.body),
            {'title': 'Growth', 'html': snapshot.decode(), 'libraries': ['chartjs']},
        )

    async def test_rejects_unknown_chat_reply_or_artifact_without_reading(self):
        card = {'type': 'codex_visualization', 'id': self.artifact, 'status': 'unavailable'}
        for authorized, reply, artifact in (
            (False, None, self.artifact),
            (True, None, self.artifact),
            (True, {'role': 'assistant', 'output': [card]}, self.artifact),
            (True, {'role': 'user', 'output': []}, self.artifact),
            (True, {'role': 'assistant', 'output': []}, 'invalid'),
        ):
            with self.subTest(authorized=authorized, reply=reply, artifact=artifact):
                chats = SimpleNamespace(
                    has_chat_access=AsyncMock(return_value=authorized),
                    get_message_by_id_and_message_id=AsyncMock(return_value=reply),
                )
                router = load_router(chats)
                with patch.object(router, 'read_visualization') as read, self.assertRaises(HTTPException) as error:
                    await router.get_visualization('chat', 'reply', artifact, 'user')
                self.assertEqual(error.exception.status_code, 404)
                read.assert_not_called()

    async def test_authorized_saved_card_with_removed_snapshot_returns_gone(self):
        card = {'type': 'codex_visualization', 'id': self.artifact, 'status': 'completed'}
        chats = SimpleNamespace(
            has_chat_access=AsyncMock(return_value=True),
            get_message_by_id_and_message_id=AsyncMock(return_value={'role': 'assistant', 'output': [card]}),
        )
        router = load_router(chats)
        with (
            patch.object(router, 'read_visualization', return_value=None),
            self.assertRaises(HTTPException) as error,
        ):
            await router.get_visualization('chat', 'reply', self.artifact, 'user')
        self.assertEqual(error.exception.status_code, 410)
        self.assertEqual(error.exception.headers, {'Cache-Control': 'no-store'})
