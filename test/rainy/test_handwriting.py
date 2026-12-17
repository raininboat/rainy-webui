import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
from io import BytesIO
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image

from open_webui.plugins.handwriting import prepare_turn, store


def tile(color=5):
    data = bytes([1, color << 4] + [15, 255] * 36 + [15, 227])
    return base64.b64encode(data).decode()


INK = 'R2|0:' + tile() + '|159:' + tile(15)


def legacy_png():
    stream = BytesIO()
    with Image.new('P', (1600, 1000)) as image:
        image.putpalette(store.RASTER_PALETTE)
        image.putpixel((30, 40), 5)
        image.save(stream, format='PNG', bits=8)
    return stream.getvalue()


class HandwritingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        mock = patch.object(store, 'data_path', side_effect=lambda name: root / name)
        mock.start()
        self.addCleanup(mock.stop)
        self.directory = root / 'chat-handwriting'

    def test_webp_restores_paper_and_all_pen_levels(self):
        packed = bytes([0]) + bytes.fromhex('0123456789abcdef') + bytes(4992)
        data = store.render_webp('R2|0:' + base64.b64encode(packed).decode() + '|159:' + tile(15))
        self.assertEqual(data[8:16], b'WEBPVP8L')
        with Image.open(BytesIO(data)) as image:
            self.assertEqual(image.size, (1600, 1000))
            self.assertEqual(image.format, 'WEBP')
            rgb = image.convert('RGB')
            self.assertEqual(rgb.crop((0, 0, 16, 1)).tobytes(), store.RASTER_PALETTE)
            self.assertEqual(rgb.getpixel((1500, 900)), (21, 102, 193))
            self.assertEqual(rgb.getpixel((1599, 999)), (255, 255, 255))

    def test_legacy_png_and_webp_share_quota_and_reference_cleanup(self):
        new = store.save_drawing('owner', INK)
        owner = store._owner('owner')
        png = legacy_png()
        old = hashlib.sha256(owner.encode() + png).hexdigest()
        path = self.directory / f'{owner}.{old}.png'
        path.write_bytes(png)
        self.assertIsNone(store.read_drawing('other', old))
        with patch.object(store, 'MAX_BYTES', new['used'] + path.stat().st_blocks * 512):
            with self.assertRaises(store.OutOfSpace):
                store.save_drawing('owner', 'R2|1:' + tile())
        files = [{'type': 'handwriting', 'ink_id': i} for i in (old, new['ink_id'])]
        images, remaining = store.drawing_images('owner', files, len(png) + new['size'])
        self.assertEqual(remaining, 0)
        self.assertEqual(images[0], 'data:image/png;base64,' + base64.b64encode(png).decode())
        self.assertTrue(images[1].startswith('data:image/webp;base64,'))
        store._remove_unreferenced(store._candidates(True, 0), {old})
        self.assertEqual(list(self.directory.iterdir()), [path])
        store._remove_unreferenced(store._candidates(True, 0), set())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_corrupt_staged_image_is_never_promoted(self):
        result = store.save_drawing('owner', INK)
        (path,) = self.directory.iterdir()
        path.chmod(0o600)
        path.write_bytes(legacy_png())
        self.assertIsNone(store.read_drawing('owner', result['ink_id'], sent=True))
        self.assertTrue(path.exists())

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
        self.assertEqual(store.read_drawing('owner', key), store.render_webp(INK))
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
        self.assertEqual(images, ['data:image/webp;base64,' + base64.b64encode(store.render_webp(INK)).decode()])
        self.assertEqual(left, 10**6 - len(store.render_webp(INK)))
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

        def req(t, body=b'', encoding=None):
            headers = [(b'content-type', t)]
            if encoding:
                headers.append((b'content-encoding', encoding))
            return Request(
                {'type': 'http', 'headers': headers},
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
        self.assertEqual(content.headers['content-type'], 'image/webp')
        self.assertEqual(content.body, store.render_webp(INK))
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
            self.assertEqual(result['name'], f'手写-{ink[:10]}.webp')
        self.assertEqual(machine.await_count, 5)
        self.assertEqual(write.await_count, 3)
        encoded = gzip.compress(INK.encode())
        for wire, encoding, status in (
            (encoded, b'br', 415),
            (b'invalid', b'gzip', 400),
            (encoded[:-1], b'gzip', 400),
            (encoded + encoded, b'gzip', 400),
            (gzip.compress(bytes(store.MAX_RASTER + 1)), b'gzip', 413),
        ):
            with self.subTest(status=status), self.assertRaises(HTTPException) as error:
                await routes['upload_handwriting'](req(b'application/octet-stream', wire, encoding), 'pc', user)
            self.assertEqual(error.exception.status_code, status)
        compressed = await routes['upload_handwriting'](req(b'application/octet-stream', encoded, b'gzip'), 'pc', user)
        self.assertEqual(compressed['ink_id'], ink)
        write.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException) as error:
            await routes['upload_handwriting'](req(b'application/octet-stream', INK.encode()), 'pc', user)
        self.assertEqual(error.exception.status_code, 403)
