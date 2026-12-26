"""Real Git repository sync tests; no network service required."""
from pathlib import Path
import subprocess
import tempfile
import unittest

import bridge
from candidate_fixtures import QUIET


class Sync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.remote, self.local, self.peer = (root / n for n in ('remote', 'local', 'peer'))
        self.git(root, 'init', '--bare', '--initial-branch=main', str(self.remote))
        self.git(root, 'clone', str(self.remote), str(self.peer))
        self.git(self.peer, 'config', 'core.autocrlf', 'false')
        self.commit(self.peer, 'base', 'base')
        self.git(self.peer, 'push', '-u', 'origin', 'main')
        self.git(root, 'clone', str(self.remote), str(self.local))
        self.git(self.local, 'config', 'core.autocrlf', 'false')
        self.base = self.head(self.local)

    def git(self, repo, *args):
        return subprocess.check_output(['git', '-C', str(repo), '-c', 'user.name=Test',
                                        '-c', 'user.email=test@example.invalid', *QUIET, *args],
                                       stderr=subprocess.PIPE, text=True).strip()

    def head(self, repo):
        return self.git(repo, 'rev-parse', 'HEAD')

    def commit(self, repo, name, data):
        (repo / name).write_text(data)
        self.git(repo, 'add', name)
        self.git(repo, 'commit', '-m', name)

    def advance(self, name='incoming'):
        self.commit(self.peer, name, 'remote')
        self.git(self.peer, 'push')
        return self.head(self.peer)

    def test_fast_forward_and_capture(self):
        new = self.advance()
        self.assertIn('Synced by fast-forward', bridge.sync_repository(self.local))
        self.assertEqual(self.head(self.local), new)
        self.assertEqual(self.git(self.local, 'branch', '--show-current'), 'main')
        self.assertEqual((self.local / 'incoming').read_text(), 'remote')
        self.assertEqual(self.git(self.local, 'status', '--porcelain'), '')
        meta = bridge.snapshot(self.local, self.local.parent / 'capture.zip')
        self.assertEqual(meta['head'], new)
        self.assertIn('up to date', bridge.sync_repository(self.local))

    def test_ahead_and_diverged(self):
        self.commit(self.local, 'local', 'mine')
        local = self.head(self.local)
        self.assertIn('ahead', bridge.sync_repository(self.local))
        remote = self.advance()
        self.assertIn('diverged', bridge.sync_repository(self.local))
        self.assertEqual(self.head(self.local), local)
        self.assertEqual(self.head(self.remote), remote)
        self.assertEqual((self.local / 'local').read_text(), 'mine')

    def test_dirty_and_ignored_collision(self):
        new = self.advance()
        (self.local / 'base').write_text('dirty')
        self.assertIn('blocked', bridge.sync_repository(self.local))
        self.assertEqual((self.local / 'base').read_text(), 'dirty')
        self.assertEqual(self.head(self.local), self.base)
        self.assertEqual(self.git(self.local, 'rev-parse', 'origin/main'), new)
        (self.local / 'base').write_text('base')
        (self.local / '.git/info/exclude').write_text('incoming\n')
        (self.local / 'incoming').write_text('private')
        self.assertIn('blocked', bridge.sync_repository(self.local))
        self.assertEqual((self.local / 'incoming').read_text(), 'private')
        self.assertEqual(self.head(self.local), self.base)

    def test_missing_upstream_and_fetch_failure(self):
        self.git(self.local, 'branch', '--unset-upstream')
        with self.assertRaisesRegex(bridge.Rejected, 'upstream'):
            bridge.sync_repository(self.local)
        self.git(self.local, 'branch', '--set-upstream-to=origin/main')
        self.git(self.local, 'remote', 'set-url', 'origin', str(self.local.parent / 'missing'))
        with self.assertRaisesRegex(bridge.Rejected, 'network'):
            bridge.sync_repository(self.local)
        self.assertEqual(self.head(self.local), self.base)

    def test_pending_recovery(self):
        self.advance()
        (self.local / '.git/llm-bridge-recovery').mkdir()
        with self.assertRaisesRegex(bridge.Rejected, 'recovery'):
            bridge.sync_repository(self.local)
        self.assertEqual(self.head(self.local), self.base)

    def assert_original(self):
        self.assertEqual(self.head(self.local), self.base)
        self.assertEqual(self.git(self.local, 'write-tree'), self.git(self.local, 'rev-parse', 'HEAD^{tree}'))
        self.assertEqual((self.local / 'base').read_bytes(), b'base')
        self.assertEqual(self.git(self.local, 'status', '--porcelain'), '')

    def test_external_filter_and_unchanged_policy(self):
        self.git(self.local, 'config', 'filter.demo.clean', 'cat')
        self.git(self.local, 'config', 'filter.demo.smudge', 'sed s/remote/LOCAL/')
        self.commit(self.peer, '.gitattributes', 'incoming filter=demo\nbase filter=demo\n')
        self.advance()
        self.assertIn('External content filter', bridge.sync_repository(self.local))
        self.assert_original()
        self.assertFalse((self.local / 'incoming').exists())
        # Snapshot intentionally is not the postcondition oracle here: this fixture
        # installs Owner-local custom clean/smudge filters, which the controlled
        # Runtime correctly rejects at admission. assert_original() independently
        # verifies HEAD, index tree, original bytes, and clean status after Sync.

    def test_builtin_policy_change_on_existing_path(self):
        self.commit(self.peer, '.gitattributes', 'base text eol=crlf\n')
        self.advance()
        self.assertIn('Content conversion policy changes', bridge.sync_repository(self.local))
        self.assert_original()

    def test_crlf_and_encoding(self):
        self.commit(self.peer, '.gitattributes', 'incoming text eol=crlf\nencoded text eol=lf working-tree-encoding=UTF-16LE\n')
        (self.peer / 'encoded').write_bytes('remote\n'.encode('utf-16le'))
        self.git(self.peer, 'add', 'encoded')
        self.assertEqual(subprocess.check_output(['git', '-C', str(self.peer),
                         'cat-file', 'blob', ':encoded']), b'remote\n')
        self.git(self.peer, 'commit', '-m', 'encoded')
        (self.peer / 'incoming').write_bytes(b'remote\n')
        self.git(self.peer, 'add', 'incoming')
        self.git(self.peer, 'commit', '-m', 'incoming')
        self.git(self.peer, 'push')
        self.assertIn('Synced by fast-forward', bridge.sync_repository(self.local))
        self.assertEqual((self.local / 'incoming').read_bytes(), b'remote\r\n')
        self.assertEqual((self.local / 'encoded').read_bytes(), 'remote\n'.encode('utf-16le'))
        self.assertEqual(subprocess.check_output(['git', '-C', str(self.local),
                         'cat-file', 'blob', 'HEAD:encoded']), b'remote\n')
        # Snapshot admission intentionally rejects working-tree-encoding on this
        # fixture; independent blob, HEAD, index-tree and clean-status oracles
        # verify the completed Sync instead.
        self.assertEqual(
            self.git(self.local, 'write-tree'),
            self.git(self.local, 'rev-parse', 'HEAD^{tree}'),
        )
        self.assertEqual(self.git(self.local, 'status', '--porcelain'), '')

    def test_hooks_in_custom_path(self):
        self.advance()
        hooks = self.local.parent / 'hooks'
        hooks.mkdir()
        self.git(self.local, 'config', 'core.hooksPath', str(hooks))
        (self.local / '.git/info/exclude').write_text('private\n')
        (self.local / 'private').write_bytes(b'PRIVATE')
        for name in ('reference-transaction', 'post-merge'):
            with self.subTest(name=name):
                hook = hooks / name
                hook.write_bytes(b'#!/bin/sh\nprintf OVERWRITTEN > private\n')
                hook.chmod(0o700)
                with self.assertRaisesRegex(bridge.Rejected, name):
                    bridge.sync_repository(self.local)
                self.assert_original()
                self.assertEqual((self.local / 'private').read_bytes(), b'PRIVATE')
                hook.unlink()

    def test_signature_policy_unchanged_failure(self):
        self.advance()
        self.git(self.local, 'config', 'merge.verifySignatures', 'true')
        self.assertIn('original checkout verified unchanged', bridge.sync_repository(self.local))
        self.assert_original()

    def test_alternate_upstream(self):
        new = self.advance()
        self.git(self.local, 'remote', 'add', 'other', str(self.remote))
        self.git(self.local, 'fetch', 'other')
        self.git(self.local, 'branch', '--set-upstream-to=other/main')
        unrelated = str(self.local.parent / 'unrelated')
        self.git(self.local, 'remote', 'set-url', 'origin', unrelated)
        self.assertIn('Upstream other:refs/heads/main', bridge.sync_repository(self.local))
        meta = bridge.snapshot(self.local, self.local.parent / 'capture.zip')
        self.assertEqual(meta['head'], new)
        # v0.4.5 Mission J: a local origin is no usable network remote.
        self.assertEqual(meta['origin'], '')

    def test_remote_rewind_preserves_local_commit(self):
        new = self.advance()
        bridge.sync_repository(self.local)
        self.git(self.peer, 'reset', '--hard', self.base)
        self.git(self.peer, 'push', '--force')
        try:
            report = bridge.sync_repository(self.local)
        except bridge.Rejected as error:
            self.assertIn('tracking-ref policy', str(error))
        else:
            self.assertIn('ahead', report)
        self.assertEqual(self.head(self.local), new)
        self.assertEqual((self.local / 'incoming').read_bytes(), b'remote')

    def test_case_only_rename_is_safe_rejection(self):
        self.git(self.peer, 'mv', 'base', 'BASE')
        self.git(self.peer, 'commit', '-m', 'rename')
        self.git(self.peer, 'push')
        self.assertIn('blocked', bridge.sync_repository(self.local))
        self.assert_original()

    def test_file_directory_transitions_are_safe_rejections(self):
        # Both directions share the same target-path safety boundary.
        (self.peer / 'base').unlink()
        (self.peer / 'base').mkdir()
        (self.peer / 'base/child').write_bytes(b'child')
        self.git(self.peer, 'add', '-A')
        self.git(self.peer, 'commit', '-m', 'file to directory')
        self.git(self.peer, 'push')
        self.assertIn('blocked', bridge.sync_repository(self.local))
        self.assert_original()
        self.git(self.local, 'merge', '--ff-only', 'origin/main')
        directory_head = self.head(self.local)
        (self.local / '.git/info/exclude').write_bytes(b'base/private\n')
        (self.local / 'base/private').write_bytes(b'private')
        (self.peer / 'base/child').unlink()
        (self.peer / 'base').rmdir()
        (self.peer / 'base').write_bytes(b'replacement')
        self.git(self.peer, 'add', '-A')
        self.git(self.peer, 'commit', '-m', 'directory to file')
        self.git(self.peer, 'push')
        self.assertIn('blocked', bridge.sync_repository(self.local))
        self.assertEqual(self.head(self.local), directory_head)
        self.assertEqual((self.local / 'base/child').read_bytes(), b'child')
        self.assertEqual((self.local / 'base/private').read_bytes(), b'private')
        self.assertEqual(self.git(self.local, 'status', '--porcelain'), '')
