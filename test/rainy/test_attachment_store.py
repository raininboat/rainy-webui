import io
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from open_webui.utils.rainy_chat_attachments import Expired, InboxUnavailable, NotFound, Store, TooLarge, TTL_SECONDS


class AttachmentStoreTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.project = self.home / 'project'
        self.project.mkdir()
        self.now = 2_000_000_000.0
        self.store = Store(self.home / 'chat-attachments', clock=lambda: self.now)

    def put(self, data=b'test', name='figure.png'):
        return self.store.put(io.BytesIO(data), name, 'user-a', 'rainy-workspace')

    def test_upload_keeps_bytes_names_and_access_is_per_owner_and_machine(self):
        first = self.put(name=r'C:\fakepath\截图.png')
        second = self.put(b'different bytes', '截图.png')
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(first.path.name, '截图.png')
        self.assertEqual(first.path.read_bytes(), b'test')
        self.assertEqual(second.path.read_bytes(), b'different bytes')
        self.assertEqual(first.path.stat().st_mode & 0o777, 0o400)
        self.assertEqual(first.as_dict()['path'], str(first.path))
        self.assertNotIn('owner', first.as_dict())
        self.assertEqual(self.store.get_path(first.path, 'user-a', 'rainy-workspace'), first)
        self.assertIsNone(self.store.get_path(self.project / 'ordinary.png', 'user-a', 'rainy-workspace'))
        with self.assertRaises(NotFound):
            self.store.get(first.id, 'user-b', 'rainy-workspace')
        with self.assertRaises(NotFound):
            self.store.get(first.id, 'user-a', 'another-machine')

    def test_read_and_save_expire_exactly_at_deadline_and_cleanup_is_scoped(self):
        record = self.put()
        external_file = self.project / 'keep.png'
        external_file.write_bytes(b'keep')
        unrelated = self.store.root / ('a' * 32)
        unrelated.mkdir()
        (unrelated / 'unrelated').write_text('keep')
        os.utime(record.path, (1, 1))
        self.now += TTL_SECONDS - 0.5
        _, source = self.store.open_for_read(record.id, 'user-a', 'rainy-workspace')
        self.addCleanup(source.close)
        self.assertEqual(self.store.cleanup(), 0)
        self.now += 0.5
        with self.assertRaises(Expired):
            self.store.open_for_read(record.id, 'user-a', 'rainy-workspace')
        with self.assertRaises(Expired):
            self.store.save_to_inbox(record.id, 'user-a', 'rainy-workspace', self.home / 'exchange')
        self.assertEqual(self.store.cleanup(), 1)
        self.assertFalse(record.path.exists())
        self.assertEqual(source.read(), b'test')
        self.assertEqual(external_file.read_bytes(), b'keep')
        self.assertEqual((unrelated / 'unrelated').read_text(), 'keep')
        with self.assertRaises(NotFound):
            self.store.get_path(record.path, 'user-a', 'rainy-workspace')

    def test_send_to_inbox_passes_only_the_authorized_payload(self):
        exchange = self.home / 'exchange'
        record = self.put(name='.' + '图' * 81 + '.png')

        def intake(command, *, pass_fds, **_):
            self.assertEqual(command[1:-1], ['-exchange-dir', str(exchange), 'put', 'inbox'])
            source = Path(command[-1])
            self.assertEqual(source.parent, Path('/proc/self/fd') / str(pass_fds[0]))
            self.assertTrue(source.name.startswith('_.图'))
            self.assertTrue(source.name.endswith('.png'))
            self.assertLessEqual(len(source.name.encode()), 240)
            self.assertEqual(source.read_bytes(), b'test')
            self.assertEqual(source.stat().st_ino, record.path.stat().st_ino)
            return subprocess.CompletedProcess(command, 0, stdout=f'{exchange}/inbox/1203/figure (2).png\n')

        with patch('open_webui.utils.rainy_chat_attachments.subprocess.run', side_effect=intake) as run:
            with self.assertRaises(NotFound):
                self.store.save_to_inbox(record.id, 'user-b', 'rainy-workspace', exchange)
            run.assert_not_called()
            saved = self.store.save_to_inbox(record.id, 'user-a', 'rainy-workspace', exchange)
        self.assertEqual(saved, exchange / 'inbox/1203/figure (2).png')
        self.assertEqual(list(record.path.parent.parent.glob('.inbox-*')), [])
        self.assertEqual(record.path.read_bytes(), b'test')

    def test_failed_inbox_intake_cleans_up_the_temporary_link(self):
        record = self.put()
        with patch('open_webui.utils.rainy_chat_attachments.subprocess.run', side_effect=FileNotFoundError):
            with self.assertRaises(InboxUnavailable):
                self.store.save_to_inbox(record.id, 'user-a', 'rainy-workspace', self.home / 'exchange')
        self.assertEqual(list(record.path.parent.parent.glob('.inbox-*')), [])
        self.assertEqual(record.path.read_bytes(), b'test')

    def test_forged_links_do_not_read_or_delete_outside_store(self):
        record = self.put()
        secret = self.project / 'secret'
        secret.write_bytes(b'test')
        alias = self.project / 'alias'
        alias.symlink_to(record.path)
        with self.assertRaises(NotFound):
            self.store.get_path(alias, 'user-a', 'rainy-workspace')

        record.path.unlink()
        record.path.symlink_to(secret)
        with self.assertRaises(NotFound):
            self.store.open_for_read(record.id, 'user-a', 'rainy-workspace')
        (self.store.root / ('d' * 32)).symlink_to(self.project, target_is_directory=True)
        self.now += TTL_SECONDS
        self.assertEqual(self.store.cleanup(), 1)
        self.assertEqual(secret.read_bytes(), b'test')

    def test_oversized_upload_leaves_no_payload(self):
        with self.assertRaises(TooLarge):
            self.store.put(io.BytesIO(b'test'), 'huge.png', 'user-a', 'rainy-workspace', max_bytes=3)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_sweep_resumes_interrupted_removal_and_abandoned_upload(self):
        self.store.root.mkdir(mode=0o700)
        interrupted = self.store.root / ('.expired-' + 'a' * 32)
        interrupted.mkdir()
        (interrupted / 'file').write_text('interrupted deletion')
        abandoned = self.store.root / ('.upload-' + 'b' * 32)
        abandoned.mkdir()
        (abandoned / 'file').write_text('abandoned upload')
        os.utime(abandoned, (1, 1))

        self.assertEqual(self.store.cleanup(), 2)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_sweep_leaves_an_active_upload_and_uses_completion_time(self):
        entered, release = threading.Event(), threading.Event()
        results = []
        errors = []

        class SlowSource(io.BytesIO):
            def read(self, n=-1):
                entered.set()
                if not release.wait(timeout=3):
                    raise TimeoutError('Test did not release the upload')
                return super().read(n)

        def upload():
            try:
                results.append(self.store.put(SlowSource(b'test'), 'figure.png', 'user-a', 'rainy-workspace'))
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=upload)
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=3))
            (staging,) = self.store.root.iterdir()
            os.utime(staging, (1, 1))
            self.assertEqual(self.store.cleanup(), 0)
            self.now += 10
        finally:
            release.set()
            worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        (record,) = results
        self.assertEqual(record.path.read_bytes(), b'test')
        self.assertEqual(record.expires_at, self.now + TTL_SECONDS)


if __name__ == '__main__':
    unittest.main()
