"""Exercise the private snapshot budget and cleanup without a running WebUI."""

import fcntl
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from open_webui.utils.agents import codex_visualization_store as store
from open_webui.utils.agents import codex_visualizations as visualize


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.snapshot_dir = Path(directory) / 'snapshots'
        self.enterContext(patch.object(store, '_store_path', return_value=self.snapshot_dir))

    def test_deleting_one_reply_preserves_other_replies_and_chats(self):
        first, second, third = ('1' * 32, '2' * 32, '3' * 32)
        self.assertTrue(store.save_visualization('chat-a', 'reply', first, b'one'))
        self.assertTrue(store.save_visualization('chat-a', 'other-reply', second, b'two'))
        self.assertTrue(store.save_visualization('chat-b', 'reply', third, b'three'))

        store._remove_chat_snapshots(['chat-a'], ['reply'])
        self.assertIsNone(store.read_visualization('chat-a', 'reply', first))
        self.assertEqual(store.read_visualization('chat-a', 'other-reply', second), b'two')
        self.assertEqual(store.read_visualization('chat-b', 'reply', third), b'three')

        store._remove_chat_snapshots(['chat-a'], None)
        self.assertEqual(len(list(self.snapshot_dir.iterdir())), 1)
        self.assertEqual(store.read_visualization('chat-b', 'reply', third), b'three')

    def test_full_slot_budget_replaces_oldest_snapshots(self):
        first, second, third, fourth = (str(index) * 32 for index in range(1, 5))
        with patch.object(store, 'MAX_SNAPSHOTS', 2):
            self.assertTrue(store.save_visualization('chat-a', 'reply', first, b'one'))
            older = time.time() - 60
            os.utime(self.snapshot_dir / store._snapshot_name('chat-a', 'reply', first), (older, older))
            self.assertTrue(store.save_visualization('chat-b', 'reply', second, b'two'))
            os.utime(self.snapshot_dir / store._snapshot_name('chat-b', 'reply', second), (older + 1, older + 1))
            self.assertTrue(store.snapshot_space_available())
            self.assertEqual(store.read_visualization('chat-a', 'reply', first), b'one')

            self.assertTrue(store.save_visualization('chat-c', 'reply', third, b'three'))
            self.assertIsNone(store.read_visualization('chat-a', 'reply', first))
            self.assertEqual(store.read_visualization('chat-b', 'reply', second), b'two')

            self.assertTrue(store.save_visualization('chat-d', 'reply', fourth, b'four'))
            self.assertIsNone(store.read_visualization('chat-b', 'reply', second))
            self.assertEqual(store.read_visualization('chat-c', 'reply', third), b'three')
            self.assertEqual(store.read_visualization('chat-d', 'reply', fourth), b'four')
            self.assertEqual(len(list(self.snapshot_dir.iterdir())), 2)

    def test_byte_budget_replaces_only_enough_old_snapshots_to_fit(self):
        block = os.statvfs(self.snapshot_dir.parent).f_frsize
        first, second, third = ('1' * 32, '2' * 32, '3' * 32)
        larger = b'x' * block
        with patch.object(store, 'MAX_STORE_BYTES', 3 * block):
            self.assertTrue(store.save_visualization('chat', 'reply', first, b'one'))
            older = time.time() - 60
            os.utime(self.snapshot_dir / store._snapshot_name('chat', 'reply', first), (older, older))
            self.assertTrue(store.save_visualization('chat', 'reply', second, b'two'))
            self.assertTrue(store.save_visualization('chat', 'reply', third, larger))
            self.assertIsNone(store.read_visualization('chat', 'reply', first))
            self.assertEqual(store.read_visualization('chat', 'reply', second), b'two')
            self.assertEqual(store.read_visualization('chat', 'reply', third), larger)

    def test_invalid_or_failed_write_leaves_existing_snapshots(self):
        first, second = '1' * 32, '2' * 32
        with patch.object(store, 'MAX_SNAPSHOTS', 1):
            self.assertTrue(store.save_visualization('chat', 'reply', first, b'one'))
            self.assertFalse(store.save_visualization('chat', 'reply', second, b' \n '))
            with patch.object(store.os, 'fsync', side_effect=OSError('write failed')):
                with self.assertRaisesRegex(OSError, 'write failed'):
                    store.save_visualization('chat', 'reply', second, b'two')
            self.assertEqual(store.read_visualization('chat', 'reply', first), b'one')
            self.assertIsNone(store.read_visualization('chat', 'reply', second))
            self.assertEqual(len(list(self.snapshot_dir.iterdir())), 1)

    def test_byte_budget_and_reserved_space_reject_writes(self):
        first, second = '1' * 32, '2' * 32
        with patch.object(store, 'MAX_STORE_BYTES', 1):
            self.assertFalse(store.save_visualization('chat', 'reply', first, b'one'))
            self.assertEqual(list(self.snapshot_dir.iterdir()), [])
        self.assertTrue(store.save_visualization('chat', 'reply', first, b'one'))
        with patch.multiple(store, MAX_SNAPSHOTS=1, MIN_CHAT_FREE_BYTES=2**70):
            self.assertFalse(store.snapshot_space_available())
            self.assertFalse(store.save_visualization('chat', 'reply', second, b'two'))
            self.assertEqual(store.read_visualization('chat', 'reply', first), b'one')

    def test_reaper_checks_original_coordinates_and_current_age(self):
        artifact = '1' * 32
        self.assertTrue(store.save_visualization('chat', 'reply', artifact, b'one'))
        (path,) = self.snapshot_dir.iterdir()
        cutoff = time.time() - store.ORPHAN_GRACE_SECONDS
        self.assertEqual(store.snapshots_to_check(cutoff), {})

        os.utime(path, (cutoff - 1, cutoff - 1))
        self.assertEqual(store.snapshots_to_check(cutoff), {path.name: ('chat', 'reply', artifact)})
        os.utime(path, None)
        store.remove_orphan_snapshots([path.name], cutoff)
        self.assertTrue(path.is_file())
        os.utime(path, (cutoff - 1, cutoff - 1))
        store.remove_orphan_snapshots([path.name], cutoff)
        self.assertFalse(path.exists())

        pending = self.snapshot_dir / store.PENDING_SNAPSHOT
        pending.write_bytes(b'unpublished')
        os.utime(pending, (cutoff - 1, cutoff - 1))
        self.assertEqual(store.snapshots_to_check(cutoff), {pending.name: None})
        store.remove_orphan_snapshots([pending.name], cutoff)
        self.assertFalse(pending.exists())

    def test_reaper_preserves_live_staging_directories(self):
        root = self.snapshot_dir
        root.mkdir(mode=0o700)
        active = root / 'turn-active'
        abandoned = root / 'turn-abandoned'
        old = time.time() - store.ORPHAN_GRACE_SECONDS - 10
        for stage in (active, abandoned):
            stage.mkdir(mode=0o700)
            (stage / 'chart.html').write_text('chart')
            os.utime(stage, (old, old))
        fd = store.open_private_directory(active)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with (
                patch.object(visualize, 'STAGING_ROOT', root),
                patch.object(visualize, '_bounded_staging_volume', return_value=True),
            ):
                visualize.reclaim_stale_stages()
        finally:
            os.close(fd)
        self.assertTrue(active.is_dir())
        self.assertFalse(abandoned.exists())

    def test_stage_mount_requires_separate_bounded_storage(self):
        parent_device = self.snapshot_dir.parent.stat().st_dev
        filesystem = SimpleNamespace(
            f_blocks=visualize.MAX_STAGING_BYTES // 4096,
            f_frsize=4096,
            f_files=visualize.MAX_STAGING_INODES,
            f_flag=visualize.STAGING_FLAGS,
        )
        with (
            patch.object(visualize.os, 'fstatvfs', return_value=filesystem),
            patch.object(visualize.os, 'fstat', return_value=SimpleNamespace(st_dev=parent_device + 1)) as mounted,
        ):
            self.assertTrue(visualize._bounded_staging_volume(0, self.snapshot_dir))
            filesystem.f_blocks += 1
            self.assertFalse(visualize._bounded_staging_volume(0, self.snapshot_dir))
            filesystem.f_blocks -= 1
            filesystem.f_files += 1
            self.assertFalse(visualize._bounded_staging_volume(0, self.snapshot_dir))
            filesystem.f_files -= 1
            filesystem.f_flag = 0
            self.assertFalse(visualize._bounded_staging_volume(0, self.snapshot_dir))
            filesystem.f_flag = visualize.STAGING_FLAGS
            mounted.return_value.st_dev = parent_device
            self.assertFalse(visualize._bounded_staging_volume(0, self.snapshot_dir))
