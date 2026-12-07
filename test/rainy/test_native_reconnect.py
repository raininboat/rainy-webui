"""Run native-agent reconnect regressions without a listening socket."""

import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import aiohttp


def load_transport():
    # Stub machine discovery rather than importing WebUI configuration and its database.
    env = ModuleType('open_webui.env')
    env.AIOHTTP_CLIENT_SESSION_TOOL_SERVER_SSL = True
    machines = ModuleType('open_webui.utils.machines')
    machines.get_machine_url = lambda connection: connection['url']
    machines.machine_chat_uploads = lambda connection: None
    machines.get_machine_client = machines.resolve_machine_connection = None
    source = Path(__file__).resolve().parents[2] / 'backend/open_webui/utils/agents/transport.py'
    spec = importlib.util.spec_from_file_location('transport_under_test', source)
    transport = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'open_webui.env': env, 'open_webui.utils.machines': machines}):
        spec.loader.exec_module(transport)
    return transport


def make_transport(module, open_socket):
    @asynccontextmanager
    async def client(*args, **kwargs):
        yield SimpleNamespace(ws_connect=open_socket)

    module.get_machine_client = client
    return module.MachineTransport({'url': 'http://loopback.invalid'}, {}, {}, 'isolated')


class NativeReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def assert_retry_budget(self, *, stalled):
        module = load_transport()
        module.RECONNECT_TIMEOUT = 2.5
        module.CONNECT_TIMEOUT = 1
        attempts = 0

        class RejectedSocket:
            async def send_str(self, frame):
                pass

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

        @asynccontextmanager
        async def open_socket(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            if stalled:
                await asyncio.Event().wait()
            yield RejectedSocket()

        transport = make_transport(module, open_socket)
        worker = asyncio.create_task(transport._pump())
        try:
            error = await asyncio.wait_for(transport.messages.get(), 5)
            self.assertIsInstance(error, ConnectionError)
            self.assertIn('Agent environment disconnected', str(error))
            self.assertGreaterEqual(attempts, 2)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_repeated_rejection_spends_retry_budget(self):
        await self.assert_retry_budget(stalled=False)

    async def test_stalled_handshake_spends_retry_budget(self):
        await self.assert_retry_budget(stalled=True)

    async def test_a_reattached_quiet_socket_gets_a_fresh_retry_budget(self):
        module = load_transport()
        attempts = 0
        virtual_time = 0

        class QuietSocket:
            async def send_str(self, frame):
                pass

            async def __aiter__(self):
                nonlocal virtual_time
                if attempts < 3:
                    virtual_time += 62
                else:
                    yield SimpleNamespace(
                        type=aiohttp.WSMsgType.TEXT,
                        data=json.dumps({'type': 'output', 'sequence': 1, 'data': '{"recovered": true}'}),
                    )
                    await asyncio.Event().wait()

        @asynccontextmanager
        async def open_socket(*args, **kwargs):
            nonlocal attempts
            attempts += 1
            yield QuietSocket()

        module.time = SimpleNamespace(monotonic=lambda: virtual_time)
        transport = make_transport(module, open_socket)
        worker = asyncio.create_task(transport._pump())
        try:
            self.assertEqual(await asyncio.wait_for(transport.messages.get(), 4), {'recovered': True})
            self.assertEqual(attempts, 3)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
