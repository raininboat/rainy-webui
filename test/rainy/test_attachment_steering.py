"""Rainy attachments must be accepted as a batch or left to the normal queued turn."""

import asyncio
import base64
from io import BytesIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from open_webui import routers
from open_webui.plugins.attachment_steering import carry_pending_messages, steer_attachments
from open_webui.plugins.handwriting import store
from open_webui.utils.agents import codex
from open_webui.utils.rainy_chat_attachments import MACHINE_ID, Expired, NotFound, Store, TTL_SECONDS


class SteeringTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, 'data_path', side_effect=lambda name: root / name))
        self.user = SimpleNamespace(id='owner')
        self.ended = asyncio.Event()
        self.out = SimpleNamespace(
            state={'provider': 'codex', 'machine_id': MACHINE_ID},
            metadata={'chat_id': 'chat', 'message_id': 'reply'},
            can_steer=Mock(return_value=True),
            steer=AsyncMock(),
        )
        self.now = 2_000_000_000
        self.router = SimpleNamespace(
            authorize_machine=AsyncMock(),
            require_upload_permission=AsyncMock(),
            store=Store(root / 'files', clock=lambda: self.now),
            attachment_prompt=Mock(return_value='\n\nverified references'),
        )
        self.enterContext(patch.object(routers, 'rainy_chat_attachments', self.router, create=True))
        self.reload = AsyncMock()
        self.enterContext(
            patch.dict(sys.modules, {'open_webui.utils.subagents': SimpleNamespace(get_queued_messages=self.reload)})
        )
        self.files = []
        self.batch = [{'user_id': self.user.id, 'content': '', 'files': self.files}]
        self.reload.return_value = self.batch

    def drawing(self):
        tile = base64.b64encode(bytes([1, 80] + [15, 255] * 36 + [15, 227])).decode()
        saved = store.save_drawing(self.user.id, 'R2|0:' + tile + '|159:' + tile)
        return {'type': 'handwriting', 'ink_id': saved['ink_id'], 'status': 'uploaded'}

    def upload(self, name='photo.jpg', owner='owner'):
        saved = self.router.store.put(BytesIO(b'private bytes'), name, owner, MACHINE_ID)
        return dict(
            saved.as_dict(), type='filesystem', status='uploaded', machine_id=MACHINE_ID, attachment_id=saved.id
        )

    async def send(self, budget=10 * 1024**2):
        return await steer_attachments(None, self.user, self.out, self.ended, self.batch, budget)

    async def test_drawing_only_has_default_question_and_real_webp(self):
        ink = self.drawing()
        self.files.append(ink)
        self.assertTrue(await self.send())
        prompt, images = self.out.steer.await_args.args
        self.assertIn('手写图', prompt)
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].startswith('data:image/webp;base64,'))
        self.assertEqual(base64.b64decode(images[0].split(',')[1]), store.read_drawing('owner', ink['ink_id']))
        self.assertEqual(self.batch[0]['content'], '')
        self.router.attachment_prompt.assert_not_called()

    async def test_current_files_only_in_order_with_text_and_ink(self):
        photo, pdf = self.upload(), self.upload('report.pdf')
        self.files.extend([photo, self.drawing()])
        self.batch[0]['content'] = 'first'
        self.batch.append({'user_id': 'owner', 'content': 'second', 'files': [pdf]})
        self.assertTrue(await self.send())
        self.router.authorize_machine.assert_awaited_once_with(None, self.user, MACHINE_ID)
        self.router.require_upload_permission.assert_awaited_once_with(self.user)
        self.router.attachment_prompt.assert_called_once_with({'files': [photo, pdf]}, [], 'owner', MACHINE_ID)
        self.reload.assert_awaited_once_with('chat', 'owner', 'reply')
        prompt, images = self.out.steer.await_args.args
        self.assertEqual(prompt, 'first\n\nsecond\n\nverified references')
        self.assertEqual(len(images), 1)

    async def test_unsupported_batches_do_not_send_a_text_only_subset(self):
        photo = self.upload()
        self.batch[0]['content'] = 'depends on the attachment'
        for change in (
            {'type': 'image'},
            {'status': 'uploading'},
            {'machine_id': 'other'},
            {'attachment_id': None},
            {'session_id': 'chat'},
            {'type': 'file'},
        ):
            self.files[:] = [photo, {**photo, **change}]
            self.assertFalse(await self.send())
        self.files[:] = [photo]
        for state in ({'provider': 'claude-code'}, {'machine_id': 'remote'}):
            with patch.dict(self.out.state, state):
                self.assertFalse(await self.send())
        for message in ({'user_id': 'other'}, {'meta': {'internal': True}}):
            with patch.dict(self.batch[0], message):
                self.assertFalse(await self.send())
        self.router.authorize_machine.assert_not_called()
        self.out.steer.assert_not_awaited()

    async def test_invalid_references_permissions_and_budget_never_steer(self):
        photo = self.upload()
        for file, error in (
            (self.upload(owner='other'), NotFound),
            ({**photo, 'path': '/etc/hosts'}, ValueError),
            ({**photo, 'id': 'other'}, ValueError),
            ({**self.drawing(), 'ink_id': '0' * 64}, ValueError),
            (self.drawing(), ValueError),
        ):
            self.files[:] = [file]
            with self.assertRaises(error):
                await self.send(budget=1)
        self.files[:] = [photo]
        self.router.require_upload_permission.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            await self.send()
        self.router.require_upload_permission.side_effect = None
        self.now += TTL_SECONDS
        with self.assertRaises(Expired):
            await self.send()
        self.out.steer.assert_not_awaited()

    async def test_recheck_queue_and_running_reply_after_preparation(self):
        self.files.append(self.upload())
        self.reload.return_value = []
        self.assertFalse(await self.send())
        self.reload.return_value = self.batch
        self.out.can_steer.return_value = False
        self.assertFalse(await self.send())
        self.out.can_steer.return_value = True
        self.ended.set()
        self.assertFalse(await self.send())
        self.out.steer.assert_not_awaited()

    async def test_declined_steer_propagates_to_normal_queue_fallback(self):
        self.files.append(self.upload())
        self.out.steer.side_effect = ValueError('turn ended')
        with self.assertRaisesRegex(ValueError, 'turn ended'):
            await self.send()
        self.out.steer.assert_awaited_once_with('\n\nverified references', [])

    def test_move_only_pending_user_input_received_during_steer(self):
        pending = dict(role='user', parentId='reply', meta={'status': 'pending'})
        messages = {
            'late': dict(pending, files=[self.upload()]),
            'other': dict(pending, meta={'status': 'pending', 'internal': True}),
            'branch': dict(pending, meta={}),
        }
        reply = {'id': 'reply', 'childrenIds': [*messages, 'accepted']}
        current = {'id': 'next', 'childrenIds': []}
        self.assertEqual(carry_pending_messages(messages, reply, current), [messages['late']])
        self.assertEqual(reply['childrenIds'], ['other', 'branch', 'accepted'])
        self.assertEqual(current['childrenIds'], ['late'])
        self.assertEqual(messages['late']['parentId'], 'next')


class CodexInputTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_and_attachment_rpc_use_the_running_turn(self):
        client = AsyncMock()
        client.request.side_effect = [
            {'thread': {'id': 'thread'}},
            {'turn': {'id': 'current'}},
            {},
            {'turnId': 'current'},
            {'turnId': 'stale'},
        ]
        output = SimpleNamespace(state={}, flush=AsyncMock())
        image = 'data:image/webp;base64,UklGRg=='

        async def next_event():
            await output.steer('text')
            await output.steer('drawing', [image])
            with self.assertRaisesRegex(ValueError, 'active turn'):
                await output.steer('staged files', [])
            return {'method': 'turn/completed', 'params': {'turn': {'id': 'current', 'status': 'completed'}}}

        client.events.get.side_effect = next_event
        with patch.object(codex, 'CodexAppServer', return_value=client):
            await codex.run(object(), output, 'drawing', [image], {'cwd': '/tmp', 'model': 'test'})
        calls = client.request.await_args_list
        self.assertEqual(
            [c.args[0] for c in calls], ['thread/start', 'turn/start', 'turn/steer', 'turn/steer', 'turn/steer']
        )
        self.assertEqual(calls[2].args[1]['input'], [{'type': 'text', 'text': 'text'}])
        self.assertEqual(
            calls[3].args[1],
            {
                'threadId': 'thread',
                'expectedTurnId': 'current',
                'input': [{'type': 'text', 'text': 'drawing'}, {'type': 'image', 'url': image}],
            },
        )
        self.assertEqual(calls[1].args[1]['input'], calls[3].args[1]['input'])
