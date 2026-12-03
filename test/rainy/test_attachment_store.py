import io
import os
from pathlib import Path
import tempfile
import threading
import unittest

from open_webui.utils.rainy_chat_attachments import Expired, InvalidDestination, NotFound, Store, TooLarge, TTL_SECONDS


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
            self.store.save(record.id, 'user-a', 'rainy-workspace', self.project, project_root=self.project)
        self.assertEqual(self.store.cleanup(), 1)
        self.assertFalse(record.path.exists())
        self.assertEqual(source.read(), b'test')
        self.assertEqual(external_file.read_bytes(), b'keep')
        self.assertEqual((unrelated / 'unrelated').read_text(), 'keep')
        with self.assertRaises(NotFound):
            self.store.get_path(record.path, 'user-a', 'rainy-workspace')

    def test_save_creates_editable_copy_without_overwriting_or_following_outside_destination(self):
        record = self.put()
        existing = self.project / record.name
        existing.write_bytes(b'existing')
        copy = self.store.save(record.id, 'user-a', 'rainy-workspace', '.', project_root=self.project)
        self.assertEqual(copy, self.project / 'figure (2).png')
        self.assertEqual(existing.read_bytes(), b'existing')
        self.assertEqual(copy.read_bytes(), b'test')
        copy.write_bytes(b'edited')
        self.assertEqual(record.path.read_bytes(), b'test')

        outside = self.home / 'outside'
        outside.mkdir()
        (self.project / 'outside').symlink_to(outside, target_is_directory=True)
        with self.assertRaises(InvalidDestination):
            self.store.save(record.id, 'user-a', 'rainy-workspace', 'outside', project_root=self.project)
        self.assertEqual(list(outside.iterdir()), [])
        self.now += TTL_SECONDS
        self.assertEqual(self.store.cleanup(), 1)
        self.assertEqual(copy.read_bytes(), b'edited')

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
