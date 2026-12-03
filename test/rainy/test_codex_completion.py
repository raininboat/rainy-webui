"""Regressions for Codex completion notifications on a shared connection."""

import asyncio
import json
import unittest

from open_webui.utils.agents import codex


class Transport:
    def __init__(self, notifications):
        self.messages = asyncio.Queue()
        self.notifications = notifications
        self.requests = []

    async def write(self, raw):
        message = json.loads(raw)
        method = message['method']
        self.requests.append(method)
        if 'id' in message:
            responses = {
                'thread/start': {'thread': {'id': 'parent'}},
                'turn/start': {'turn': {'id': 'parent-turn'}},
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


def completion(thread, turn, status='completed', error=None):
    return {
        'method': 'turn/completed',
        'params': {'threadId': thread, 'turn': {'id': turn, 'status': status, 'error': error}},
    }


class CompletionTests(unittest.IsolatedAsyncioTestCase):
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


if __name__ == '__main__':
    unittest.main()
