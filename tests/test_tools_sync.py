"""Tests for scripts/tools/sync.py: cancellation and progress/ETA tracking."""

import asyncio
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import tools.sync as sync_tools


def _fake_proc(returncode=None):
    p = MagicMock()
    p.returncode = returncode
    return p


class TestCancelSync:
    def setup_method(self):
        sync_tools._active_processes.clear()

    def teardown_method(self):
        sync_tools._active_processes.clear()

    def test_cancels_own_sync(self):
        proc = _fake_proc()
        sync_tools._active_processes[("alice", "groups")] = proc
        assert sync_tools.cancel_sync("groups", "alice") is True
        proc.terminate.assert_called_once()

    def test_only_cancels_the_requesting_users_sync(self):
        alice, bob = _fake_proc(), _fake_proc()
        sync_tools._active_processes[("alice", "groups")] = alice
        assert sync_tools.cancel_sync("groups", "bob") is False
        sync_tools._active_processes[("bob", "groups")] = bob
        assert sync_tools.cancel_sync("groups", "bob") is True
        bob.terminate.assert_called_once()
        alice.terminate.assert_not_called()

    def test_other_sync_type_returns_false(self):
        sync_tools._active_processes[("alice", "photos")] = _fake_proc()
        assert sync_tools.cancel_sync("groups", "alice") is False

    def test_already_exited_process_is_not_terminated(self):
        proc = _fake_proc(returncode=0)
        sync_tools._active_processes[("alice", "groups")] = proc
        assert sync_tools.cancel_sync("groups", "alice") is False
        proc.terminate.assert_not_called()


class TestProgressRegex:
    """The regex _run_sync_script uses to parse the "Summary i/n: name" lines
    that flickr_sync._sync_group_summaries_async prints to stdout."""

    def test_matches_expected_format(self):
        m = sync_tools._PROGRESS_RE.match("  Summary 3/12: Some Group")
        assert m is not None
        assert m.group(1) == "3"
        assert m.group(2) == "12"

    def test_ignores_unrelated_lines(self):
        assert sync_tools._PROGRESS_RE.match("Generating AI group summaries...") is None
        assert sync_tools._PROGRESS_RE.match("  Warning: summary generation failed") is None


class TestRunSyncScriptProgress:
    """_run_sync_script parses the "Summary i/n: name" lines that
    flickr_sync._sync_group_summaries_async prints, driving the Sync page's
    progress/ETA display. Exercised against a real short-lived subprocess
    rather than mocked pipes, since the parsing lives in the stdout loop."""

    def setup_method(self):
        sync_tools._active_syncs.clear()
        sync_tools._sync_phase.clear()
        sync_tools._sync_progress.clear()
        sync_tools._active_processes.clear()

    @pytest.mark.asyncio
    async def test_progress_and_phase_tracked_then_cleared(self, tmp_path):
        script_path = tmp_path / "fake_sync.py"
        script_path.write_text(
            "print('Generating AI group summaries...')\n"
            "print('  Summary 1/2: Group One')\n"
            "print('  Summary 2/2: Group Two')\n"
        )
        rc = await sync_tools._run_sync_script(str(script_path), "groups", username=None)

        assert rc == 0
        # Cleaned up once the subprocess exits — a poller that checked
        # _sync_progress after this point would correctly see "not running".
        assert not sync_tools._active_syncs
        assert not sync_tools._sync_phase
        assert not sync_tools._sync_progress
        assert not sync_tools._active_processes

    @pytest.mark.asyncio
    async def test_two_users_syncing_same_type_are_tracked_separately(self, tmp_path):
        script = tmp_path / "fake_sync.py"
        script.write_text("import time; time.sleep(30)")
        with patch.object(sync_tools, "get_db_for_user", side_effect=RuntimeError("no db")):
            tasks = {
                u: asyncio.create_task(sync_tools._run_sync_script(str(script), "groups", username=u))
                for u in ("alice", "bob")
            }
            try:
                for _ in range(500):
                    if len(sync_tools._active_processes) == 2:
                        break
                    await asyncio.sleep(0.01)
                assert set(sync_tools._active_syncs) == {("alice", "groups"), ("bob", "groups")}

                assert sync_tools.cancel_sync("groups", "alice") is True
                assert await tasks["alice"] != 0
                assert set(sync_tools._active_syncs) == {("bob", "groups")}
                assert not tasks["bob"].done()
            finally:
                for u in tasks:
                    sync_tools.cancel_sync("groups", u)
                await asyncio.gather(*tasks.values())


class TestBackgroundQueues:
    """Scheduled publishes and group adds must not wait for a running sync."""

    USER = {"nsid": "me@N00", "username": "me"}

    def _db(self, tmp_path):
        import flickr_sync
        path = str(tmp_path / "flickr.db")
        with sqlite3.connect(path) as conn:
            flickr_sync.init_db(conn)
            for pid in ("p1", "p2"):
                conn.execute("INSERT INTO pending_publishes (photo_id, status, publish_after, queued_at) "
                             "VALUES (?, 'waiting', 1, 1)", (pid,))
                conn.execute("INSERT INTO pending_group_adds (photo_id, group_id, status, retry_after, queued_at) "
                             "VALUES (?, 'g@N00', 'waiting', 1, 1)", (pid,))
        return path

    @pytest.mark.asyncio
    async def test_runs_while_user_sync_lock_is_held(self, tmp_path):
        path = self._db(tmp_path)
        calls = []

        def fake_flush(user, flush=None):
            calls.append(flush.__name__ if flush else "group_adds")
            if len(calls) == 1:
                raise RuntimeError("one queue failing must not stop the other")
            return []

        with (
            patch.object(sync_tools, "_all_known_users", return_value=[self.USER]),
            patch.object(sync_tools, "db_file", return_value=path),
            patch.object(sync_tools, "_flush_queue_for_user", fake_flush),
        ):
            async with sync_tools._get_user_lock("me"):
                task = asyncio.create_task(sync_tools._background_queues())
                for _ in range(200):
                    if len(calls) >= 2:
                        break
                    await asyncio.sleep(0.01)
                task.cancel()
        assert calls == ["_flush_publish_queue", "group_adds"]

    @pytest.mark.parametrize("module, func", [
        ("tools.publish_queue", "_flush_publish_queue"),
        ("tools.groups", "_flush_group_queue"),
    ])
    def test_database_is_writable_during_flickr_calls(self, tmp_path, module, func):
        """A sync process must be able to write while a flush waits on Flickr."""
        import importlib
        path = self._db(tmp_path)
        writes = []

        def fake_post(*args, **kwargs):
            other = sqlite3.connect(path, timeout=0)
            try:
                other.execute("INSERT INTO settings (key, value) VALUES (?, 'x')", (f"k{len(writes)}",))
                other.commit()
            finally:
                other.close()
            writes.append(args)
            return {"stat": "ok"}

        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        with patch("flickr_api._api_post", fake_post):
            flushed = getattr(importlib.import_module(module), func)(conn)
        conn.commit()
        conn.close()
        assert [r["result"] for r in flushed] == ["success", "success"]
        assert len(writes) >= 2

    @pytest.mark.parametrize("module, func, method", [
        ("tools.publish_queue", "_flush_publish_queue", "flickr.photos.setPerms"),
        ("tools.groups", "_flush_group_queue", "flickr.groups.pools.add"),
    ])
    def test_simultaneous_flushes_send_each_item_once(self, tmp_path, module, func, method):
        import importlib
        import threading
        import time
        path = self._db(tmp_path)
        flush = getattr(importlib.import_module(module), func)
        sent, errors = [], []
        start = threading.Barrier(2)

        def fake_post(called, params):
            time.sleep(0.05)
            if called == method:
                sent.append(params["photo_id"])
            return {"stat": "ok"}

        def run(uncommitted_write):
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            try:
                start.wait()
                if uncommitted_write:  # as "post now" does before flushing
                    conn.execute("INSERT INTO settings (key, value) VALUES ('k', 'x')")
                flush(conn, force=True)
                conn.commit()
            except Exception as e:
                errors.append(e)
            finally:
                conn.close()

        with patch("flickr_api._api_post", fake_post):
            threads = [threading.Thread(target=run, args=(w,)) for w in (False, True)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        assert errors == []
        assert sorted(sent) == ["p1", "p2"]

    @pytest.mark.asyncio
    async def test_add_to_several_groups_does_not_block_a_sync(self, tmp_path):
        import contextlib
        from tools import groups
        path = self._db(tmp_path)
        writes = []

        @contextlib.contextmanager
        def fake_get_db():
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            yield conn
            conn.commit()
            conn.close()

        def fake_post(*args):
            with contextlib.closing(sqlite3.connect(path, timeout=0)) as other:
                other.execute("INSERT INTO settings (key, value) VALUES (?, 'x')", (f"k{len(writes)}",))
                other.commit()
            writes.append(args)
            return {"stat": "ok"}

        with patch.object(groups, "get_db", fake_get_db), patch("flickr_api._api_post", fake_post):
            await groups._add_to_group({"photo_id": "p9", "group_ids": ["a@N00", "b@N00", "c@N00"]})
        assert len(writes) == 5  # two already queued, then three new
