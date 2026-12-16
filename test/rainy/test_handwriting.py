import base64
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib

from open_webui.plugins.handwriting import prepare_turn, store


def tile(color=5):
    data = bytes([1, color << 4] + [15, 255] * 36 + [15, 227])
    return base64.b64encode(data).decode()


INK = 'R2|0:' + tile() + '|159:' + tile(15)


class HandwritingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        mock = patch.object(store, 'data_path', side_effect=lambda name: root / name)
        mock.start()
        self.addCleanup(mock.stop)
        self.directory = root / 'chat-handwriting'

    def test_png_geometry_palette_and_erased_paper(self):
        data = store.render_png(INK)
        self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(struct.unpack('>IIBB', data[16:26]), (1600, 1000, 8, 3))
        palette = data.split(b'PLTE', 1)[1][:48]
        self.assertEqual(palette[:3], b'\xff' * 3)
        self.assertEqual(palette[15:18], bytes.fromhex('17313c'))
        self.assertEqual(palette[-3:], bytes.fromhex('1566c1'))
        rows = zlib.decompress(data.split(b'IDAT', 1)[1])
        self.assertEqual(len(rows), 1601 * 1000)
        self.assertEqual(rows[1:3], b'\x05\x00')
        self.assertEqual(rows[900 * 1601 + 1501], 15)

    def test_only_valid_nonempty_raster_is_accepted(self):
        for ink in (
            '',
            'R2|',
            'R2|00:' + tile(),
            'R2|160:' + tile(),
            'R2|0:AAAA',
            'R2|0:' + tile(0),
            INK + '|1:' + tile(),
            INK + '|159:' + tile(),
            'R2|0:' + ('A' * store.MAX_RASTER),
        ):
            with self.subTest(size=len(ink)), self.assertRaises(ValueError):
                store.save_drawing('owner', ink)
        self.assertFalse(self.directory.exists())

    def test_concurrent_retry_and_owner_isolation(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: store.save_drawing('owner', INK), range(6)))
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(len(list(self.directory.iterdir())), 1)
        key = results[0]['ink_id']
        self.assertEqual(store.read_drawing('owner', key), store.render_png(INK))
        self.assertIsNone(store.read_drawing('other', key))
        self.assertIsNone(store.read_drawing('owner', '../' + key))
        self.assertNotEqual(store.save_drawing('other', INK)['ink_id'], key)

    def test_full_does_not_evict_and_low_disk_fails_safely(self):
        first = store.save_drawing('owner', INK)
        with patch.object(store, 'MAX_BYTES', first['used']):
            with self.assertRaises(store.OutOfSpace):
                store.save_drawing('owner', 'R2|1:' + tile())
            self.assertEqual(store.save_drawing('owner', INK)['ink_id'], first['ink_id'])
        with patch.object(store, 'MIN_CHAT_FREE_BYTES', 2**64), self.assertRaises(store.OutOfSpace):
            store.save_drawing('other', INK)
        self.assertIsNotNone(store.read_drawing('owner', first['ink_id']))

    async def test_handwriting_is_direct_image_input_for_this_turn_only(self):
        key = store.save_drawing('owner', INK)['ink_id']
        files = [{'type': 'handwriting', 'ink_id': key}, {'type': 'filesystem', 'path': 'test'}]
        images = []
        text, left = await prepare_turn('owner', files, True, '', images, 10**6)
        self.assertIn('手写', text)
        self.assertEqual(images, ['data:image/png;base64,' + base64.b64encode(store.render_png(INK)).decode()])
        self.assertEqual(left, 10**6 - len(store.render_png(INK)))
        self.assertEqual((await prepare_turn('owner', files, True, '看图', [], 10**6))[0], '看图')
        self.assertEqual(await prepare_turn('owner', files[1:], False, 'ok', [], 50), ('ok', 50))
        for owner, supported, limit in [('other', True, 10**6), ('owner', False, 10**6), ('owner', True, 10)]:
            with self.assertRaises(ValueError):
                await prepare_turn(owner, files, supported, '', [], limit)

    def test_expired_upload_sweep_keeps_fork_and_concurrent_retries(self):
        key = store.save_drawing('owner', INK)['ink_id']
        store.drawing_images('owner', [{'type': 'handwriting', 'ink_id': key}], 10**6)
        orphan = store.save_drawing('owner', 'R2|2:' + tile())['ink_id']
        cutoff = time.time() - 86400
        self.assertEqual(set(store._candidates(True, cutoff)), {key})
        for path in self.directory.iterdir():
            os.utime(path, (1, 1))
        candidates = store._candidates(False, cutoff)
        self.assertEqual(set(candidates), {key, orphan})
        store.save_drawing('owner', 'R2|2:' + tile())
        store._remove_unreferenced(candidates, {key})
        self.assertIsNotNone(store.read_drawing('owner', key))
        self.assertIsNotNone(store.read_drawing('owner', orphan))
        store._remove_unreferenced(store._candidates(True, cutoff), set())
        self.assertIsNone(store.read_drawing('owner', key))


class HandwritingRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_upload_preview_and_inbox(self):
        import importlib
        import sys
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from fastapi import APIRouter, HTTPException
        from starlette.requests import Request

        with patch.dict(sys.modules, {'open_webui.utils.auth': SimpleNamespace(get_verified_user=lambda: None)}):
            api = importlib.import_module('open_webui.plugins.handwriting.routes')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        scoped = patch.object(store, 'data_path', side_effect=lambda name: root / name)
        scoped.start()
        self.addCleanup(scoped.stop)
        router = APIRouter()
        machine, write = AsyncMock(), AsyncMock()
        api.register(router, machine, write, root)
        routes = {r.name: r.endpoint for r in router.routes}
        user = SimpleNamespace(id='one')

        def req(t, body=b''):
            return Request(
                {'type': 'http', 'headers': [(b'content-type', t)]},
                receive=AsyncMock(return_value={'type': 'http.request', 'body': body}),
            )

        with self.assertRaises(HTTPException) as error:
            await routes['upload_handwriting'](
                req(b'application/octet-stream', b'0' * (store.MAX_RASTER + 1)), 'pc', user
            )
        self.assertEqual(error.exception.status_code, 413)
        result = await routes['upload_handwriting'](req(b'application/octet-stream', INK.encode()), 'pc', user)
        ink = result['ink_id']
        content = await routes['get_handwriting'](req(b''), 'pc', ink, user)
        self.assertEqual(content.body, store.render_png(INK))
        self.assertEqual(content.headers['cache-control'], 'private, no-store')
        with self.assertRaises(HTTPException) as error:
            await routes['get_handwriting'](req(b''), 'pc', ink, SimpleNamespace(id='two'))
        self.assertEqual(error.exception.status_code, 404)

        def intake(args, **kwargs):
            src = Path(args[-1])
            self.assertEqual(src.read_bytes(), content.body)
            return SimpleNamespace(stdout=str(root / 'inbox' / 'date' / src.name) + '\n')

        with patch('open_webui.utils.rainy_chat_attachments.subprocess.run', side_effect=intake):
            result = await routes['save_handwriting'](req(b'application/json'), 'pc', ink, user)
            self.assertEqual(result['name'], f'手写-{ink[:10]}.png')
        self.assertEqual(machine.await_count, 5)
        self.assertEqual(write.await_count, 3)
        write.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException) as error:
            await routes['upload_handwriting'](req(b'application/octet-stream', INK.encode()), 'pc', user)
        self.assertEqual(error.exception.status_code, 403)
