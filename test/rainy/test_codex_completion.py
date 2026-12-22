"""Regressions for Codex completion notifications on a shared connection."""

import asyncio
from contextlib import contextmanager
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from open_webui.utils.agents import codex
from open_webui.utils.agents import codex_visualization_store as store
from open_webui.utils.agents import codex_visualizations as visualize


@contextmanager
def isolated_storage(data_dir):
    root = Path(data_dir) / 'staging'
    root.mkdir(mode=0o700)
    with (
        patch.object(visualize, 'STAGING_ROOT', root),
        patch.object(visualize, '_bounded_staging_volume', return_value=True),
        patch.object(store, 'data_path', side_effect=lambda name: Path(data_dir) / name),
    ):
        yield root


class Transport:
    def __init__(self, notifications, responses=None):
        self.messages = asyncio.Queue()
        self.notifications = notifications
        self.requests = []
        self.params = {}
        self.responses = responses or {}

    async def write(self, raw):
        message = json.loads(raw)
        method = message['method']
        self.requests.append(method)
        if 'id' in message:
            self.params[method] = message['params']
            responses = {
                'thread/start': {'thread': {'id': 'parent'}},
                'turn/start': {'turn': {'id': 'parent-turn'}},
                **self.responses,
            }
            await self.messages.put({'id': message['id'], 'result': responses.get(method, {})})
        if method == 'turn/start':
            for notification in self.notifications:
                await self.messages.put(notification)

    async def read_messages(self):
        while True:
            yield await self.messages.get()


class Output:
    def __init__(self):
        self.state = {}
        self.texts = []

    async def flush(self, **options):
        pass

    async def text(self, text):
        self.texts.append(text)


class VisualizeTransport(Transport):
    machine_id = 'rainy-workspace'
    url = 'http://127.0.0.1:17861'
    service = 'open_terminal'
    chat_uploads = 'filesystem'
    sandbox = {
        'type': 'workspaceWrite',
        'networkAccess': False,
        'excludeSlashTmp': True,
        'excludeTmpdirEnvVar': True,
        'writableRoots': ['/already-writable'],
    }

    async def write(self, raw):
        message = json.loads(raw)
        if message['method'] == 'thread/start':
            self.instructions = message['params']['developerInstructions']
            await self.messages.put(
                {'id': message['id'], 'result': {'thread': {'id': 'parent'}, 'sandbox': self.sandbox}}
            )
            return
        if message['method'] == 'turn/start':
            self.policy = message['params']['sandboxPolicy']
            self.stage = Path(self.policy['writableRoots'][-1])
            (self.stage / 'test-chart.html').write_text('<input type="range">')
            reference = visualize.REF_START + json.dumps({'path': str(self.stage / 'test-chart.html')}) + '\ue201'
            text = f'Before\n{reference}\nAfter'
            coordinates = {'threadId': 'parent', 'turnId': 'parent-turn'}
            item = {'id': 'the-message', 'type': 'agentMessage', 'phase': 'final_answer', 'text': text}
            self.notifications = [
                {
                    'method': 'item/completed',
                    'params': {**coordinates, 'threadId': 'different-thread', 'item': item},
                },
                *(
                    {
                        'method': 'item/agentMessage/delta',
                        'params': {**coordinates, 'itemId': item['id'], 'delta': delta},
                    }
                    for delta in (text[:10], text[10:20], text[20:])
                ),
                {'method': 'item/completed', 'params': {**coordinates, 'item': item}},
                {'method': 'item/completed', 'params': {**coordinates, 'item': item}},
                completion('parent', 'parent-turn'),
            ]
        await super().write(raw)


class VisualizeOutput(Output):
    metadata = {'chat_id': 'chat', 'message_id': 'message'}

    async def visualization(self, card):
        self.texts.append(card)


def completion(thread, turn, status='completed', error=None):
    return {
        'method': 'turn/completed',
        'params': {'threadId': thread, 'turn': {'id': turn, 'status': status, 'error': error}},
    }


class CompletionTests(unittest.IsolatedAsyncioTestCase):
    async def test_resume_without_replaying_history(self):
        transport = Transport([completion('parent', 'parent-turn')], {'thread/resume': {'thread': {'id': 'parent'}}})
        await codex.run(transport, Output(), 'test', [], {'cwd': '/tmp', 'model': 'test', 'resume': 'parent'})
        self.assertTrue(transport.params['thread/resume']['excludeTurns'])
        self.assertEqual(transport.params['thread/resume']['threadId'], 'parent')
        self.assertNotIn('thread/turns/list', transport.requests)

    async def test_fork_checks_only_the_last_turn_before_sending(self):
        options = {'cwd': '/tmp', 'model': 'test', 'resume': 'source', 'fork': True, 'resume_at': 'target'}
        for ids in (['target', 'previous', 'older'], ['target'], ['wrong', 'target'], []):
            with self.subTest(ids=ids):
                turns = [{'id': turn} for turn in ids]
                transport = Transport(
                    [completion('parent', 'parent-turn')],
                    {'thread/fork': {'thread': {'id': 'parent', 'turns': []}}, 'thread/turns/list': {'data': turns}},
                )
                if ids and ids[0] == 'target':
                    await codex.run(transport, Output(), 'test', [], options)
                    self.assertEqual(transport.params['turn/start']['threadId'], 'parent')
                else:
                    with self.assertRaisesRegex(ValueError, 'fork point'):
                        await codex.run(transport, Output(), 'test', [], options)
                    self.assertNotIn('turn/start', transport.requests)
                self.assertTrue(transport.params['thread/fork']['excludeTurns'])
                self.assertEqual(transport.params['thread/fork']['lastTurnId'], 'target')
                self.assertEqual(
                    transport.params['thread/turns/list'],
                    {'threadId': 'parent', 'sortDirection': 'desc', 'limit': 3, 'itemsView': 'notLoaded'},
                )

    async def test_older_fork_response_includes_turns_in_chronological_order(self):
        thread = {'id': 'parent', 'turns': [{'id': 'previous'}, {'id': 'target'}]}
        transport = Transport([completion('parent', 'parent-turn')], {'thread/fork': {'thread': thread}})
        options = {'cwd': '/tmp', 'model': 'test', 'resume': 'source', 'fork': True, 'resume_at': 'target'}
        await codex.run(transport, Output(), 'test', [], options)
        self.assertNotIn('thread/turns/list', transport.requests)

    async def run_adapter(self, notifications):
        transport = Transport(notifications)
        output = Output()
        await asyncio.wait_for(
            codex.run(transport, output, 'test', [], {'cwd': '/tmp', 'model': 'test'}),
            timeout=2,
        )
        self.assertNotIn('turn/interrupt', transport.requests)
        return output.texts

    async def test_only_current_parent_turn_finishes_output(self):
        texts = await self.run_adapter(
            [
                completion('child', 'child-turn'),
                completion('parent', 'earlier-parent-turn', 'failed', {'message': 'stale error'}),
                {
                    'method': 'item/agentMessage/delta',
                    'params': {'threadId': 'parent', 'turnId': 'parent-turn', 'delta': 'parent continued'},
                },
                completion('parent', 'parent-turn'),
            ]
        )
        self.assertEqual(texts, ['parent continued'])

    async def test_current_parent_failure_is_reported(self):
        with self.assertRaisesRegex(ValueError, 'current parent failed'):
            await self.run_adapter(
                [
                    completion(
                        'parent',
                        'parent-turn',
                        'failed',
                        {'message': 'current parent failed'},
                    )
                ]
            )

    async def test_captures_completed_current_reference_and_keeps_text_order(self):
        transport, output = VisualizeTransport([]), VisualizeOutput()
        with (
            tempfile.TemporaryDirectory() as data_dir,
            patch.dict(os.environ, {'CODEX_VISUALIZE_EXECUTOR_URL': transport.url}),
            isolated_storage(data_dir),
        ):
            await asyncio.wait_for(
                codex.run(transport, output, 'test', [], {'cwd': '/tmp', 'model': 'test'}), timeout=2
            )
            prefix, card, suffix = output.texts
            self.assertEqual((prefix, suffix), ('Before\n', '\nAfter'))
            self.assertEqual(card['status'], 'completed')
            self.assertNotIn(str(transport.stage), str(card))
            self.assertIn(str(transport.stage), transport.instructions)
            self.assertEqual(
                transport.policy, {**transport.sandbox, 'writableRoots': ['/already-writable', str(transport.stage)]}
            )
            self.assertFalse(transport.stage.exists())
            self.assertEqual(store.read_visualization('chat', 'message', card['id']), b'<input type="range">')
            self.assertIsNone(store.read_visualization('another-chat', 'message', card['id']))
            self.assertIsNone(store.read_visualization('chat', 'another-message', card['id']))


class VisualizationStageTests(unittest.TestCase):
    def test_default_stage_uses_the_registered_local_filesystem_machine(self):
        transport = VisualizeTransport([])
        with (
            tempfile.TemporaryDirectory() as data_dir,
            patch.dict(os.environ, {'CODEX_VISUALIZE_EXECUTOR_URL': ''}),
            isolated_storage(data_dir),
        ):
            stage = visualize.VisualizationStage.for_transport(transport)
            self.assertIsNotNone(stage)
            try:
                sandbox = {**transport.sandbox, 'writableRoots': [str(stage.path.parent.parent)]}
                self.assertIsNone(stage.sandbox_policy(sandbox))
                with patch.object(visualize, '_bounded_staging_volume', return_value=False):
                    self.assertIsNone(visualize.VisualizationStage.for_transport(transport))
                with patch.object(visualize, 'snapshot_space_available', return_value=False):
                    self.assertIsNone(visualize.VisualizationStage.for_transport(transport))
            finally:
                stage.close()
            for key, value in (
                ('machine_id', 'another-machine'),
                ('url', 'http://127.0.0.1:18000'),
                ('service', 'tether'),
                ('chat_uploads', 'api'),
            ):
                with self.subTest(key=key), patch.object(transport, key, value):
                    self.assertIsNone(visualize.VisualizationStage.for_transport(transport))

    def test_code_fence_examples_remain_literal_text(self):
        reference = visualize.REF_START + '{"path":"/example.html"}\ue201'
        text = f'````text\n- ````\n    ````\n{reference}\n````\n- ~~~\n  {reference}\n  ~~~\n'
        stream = codex.AgentMessageText()
        emitted = ''.join(
            stream.take_delta(delta)
            for delta in (text[:2], text[2:12], text[12:35], text[35:], reference[:3], reference[3:])
        )
        [literal, card] = visualize.visualization_parts(text + reference, None, 'chat', 'message', stream.sent)
        self.assertEqual(emitted + literal, text)
        self.assertEqual(card['status'], 'unavailable')
        [quoted, card] = visualize.visualization_parts(f'> ```\n> {reference}\n{reference}', None, 'chat', 'message')
        self.assertEqual(quoted, f'> ```\n> {reference}\n')
        self.assertEqual(card['status'], 'unavailable')

    def test_repeated_references_do_not_overflow_the_display_budget(self):
        reference = visualize.REF_START + '{"path":"/example.html"}\ue201'
        text = ('\n' + reference) * (visualize.MAX_CARDS + 10) + '\nAfter'
        parts = list(visualize.visualization_parts(text, None, 'chat', 'message'))
        self.assertEqual(sum(isinstance(part, dict) for part in parts), visualize.MAX_CARDS)
        self.assertTrue(parts[-1].endswith('\nAfter'))
        self.assertNotIn(reference, ''.join(part for part in parts if isinstance(part, str)))

    def test_turn_limit_applies_across_messages_and_policy_removes_old_staging_roots(self):
        transport = VisualizeTransport([])
        with (
            tempfile.TemporaryDirectory() as data_dir,
            patch.dict(os.environ, {'CODEX_VISUALIZE_EXECUTOR_URL': transport.url}),
            isolated_storage(data_dir),
        ):
            stage = visualize.VisualizationStage.for_transport(transport)
            self.addCleanup(stage.close)
            path = stage.path / 'test-chart.html'
            path.write_text('<input type="range">')
            stale = stage.path.parent / 'turn-stale'
            external = ['/already-writable', f'{stage.path.parent}-external/turn-other']
            sandbox = {**transport.sandbox, 'writableRoots': [*external, str(stale), str(stale / 'children')]}
            self.assertEqual(stage.sandbox_policy(sandbox), {**sandbox, 'writableRoots': [*external, str(stage.path)]})
            reference = visualize.REF_START + json.dumps({'path': str(path)}) + '\ue201'
            for index in range(visualize.MAX_CAPTURES + 1):
                message = f'message-{index}'
                [card] = visualize.visualization_parts(reference, stage, 'chat', message)
                self.assertEqual(card['status'], 'completed' if index < visualize.MAX_CAPTURES else 'unavailable')
                self.assertEqual(
                    store.read_visualization('chat', message, card['id']),
                    b'<input type="range">' if index < visualize.MAX_CAPTURES else None,
                )

    def test_only_bounded_regular_registered_files_in_the_current_stage_are_captured(self):
        transport = VisualizeTransport([])
        with (
            tempfile.TemporaryDirectory() as data_dir,
            patch.dict(os.environ, {'CODEX_VISUALIZE_EXECUTOR_URL': transport.url}),
            isolated_storage(data_dir),
        ):
            outside = Path(data_dir) / 'outside.html'
            outside.write_text('outside')
            stage = visualize.VisualizationStage.for_transport(transport)
            other_stage = visualize.VisualizationStage.for_transport(transport)
            try:
                (stage.path / 'symlink.html').symlink_to(outside)
                os.link(outside, stage.path / 'hardlink.html')
                os.mkfifo(stage.path / 'special.html')
                (stage.path / 'oversized.html').write_bytes(b'x' * (visualize.MAX_BYTES + 1))
                (other_stage.path / 'another-turn.html').write_text('from a different turn')
                (stage.path / 'another-turn.html').write_text('same basename')
                rejected_paths = [
                    str(stage.path / name)
                    for name in ('symlink.html', 'hardlink.html', 'special.html', 'oversized.html')
                ]
                rejected_paths += [str(outside), str(other_stage.path / 'another-turn.html'), 'another-turn.html']
                for path in rejected_paths:
                    with self.subTest(path=path):
                        reference = visualize.REF_START + json.dumps({'path': path}) + '\ue201'
                        [card] = visualize.visualization_parts(reference, stage, 'chat', 'message')
                        self.assertEqual(card['status'], 'unavailable')
                        self.assertIsNone(store.read_visualization('chat', 'message', card['id']))
            finally:
                stage.close()
                other_stage.close()


if __name__ == '__main__':
    unittest.main()
