#!/usr/bin/env python3
"""Issue #29 回归测试：_notify_sse 释放锁后再打日志，且 log.py 运行期不调 Sublime API。"""
from __future__ import print_function

import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

if "sublime" not in sys.modules:
    _sublime = types.ModuleType("sublime")
    _sublime.load_resource = lambda p: ""
    _sublime.load_binary_resource = lambda p: None
    _sublime.cache_path = lambda: "/tmp/mdpp_cache_stub"
    sys.modules["sublime"] = _sublime

from mpe_core import log  # noqa: E402
from mpe_core import preview_state_core as core  # noqa: E402


class _FakeSettings(object):
    """最小 Sublime Settings 替身，支持 has/get 与 add_on_change/clear_on_change。"""

    def __init__(self, initial=None):
        self._data = dict(initial or {})
        self._listeners = {}

    def has(self, key):
        return key in self._data

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set_data(self, new_data):
        self._data = dict(new_data)
        for cb in list(self._listeners.values()):
            cb()

    def add_on_change(self, key, callback):
        self._listeners[key] = callback

    def clear_on_change(self, key):
        self._listeners.pop(key, None)


class SseLockOrderingTests(unittest.TestCase):
    def setUp(self):
        self._prev_log = core.get_log()
        with core._STATE.lock:
            self._saved_channels = dict(core._STATE.channels)
            self._saved_globals = list(core._STATE.global_sse_queues)
            core._STATE.channels.clear()
            core._STATE.channels[""] = core.DocChannel()
            core._STATE.global_sse_queues[:] = []

    def tearDown(self):
        core.set_log(self._prev_log)
        with core._STATE.lock:
            core._STATE.channels.clear()
            core._STATE.channels.update(self._saved_channels)
            core._STATE.global_sse_queues[:] = self._saved_globals

    def test_notify_sse_never_logs_while_holding_state_lock(self):
        """验证正常推送和满队列丢弃时，所有 _LOG 回调都在未持有 _STATE.lock 时触发。"""
        lock_states = []
        messages = []

        def probe_log(msg):
            lock_states.append(core._STATE.lock.locked())
            messages.append(msg)

        core.set_log(probe_log)

        q_channel = queue.Queue(maxsize=4)
        q_global = queue.Queue(maxsize=4)
        q_full = queue.Queue(maxsize=1)
        q_full.put_nowait(("old", "{}"))

        with core._STATE.lock:
            ch = core._STATE.channel("/tmp/doc.md")
            ch.sse_queues.extend([q_channel, q_full])
            core._STATE.global_sse_queues.append(q_global)

        core.set_editor_line(42, file_path="/tmp/doc.md")

        self.assertTrue(messages, "expected log callbacks during set_editor_line")
        self.assertFalse(
            any(lock_states),
            "_LOG was called while _STATE.lock was held: %r" % list(zip(lock_states, messages)),
        )
        self.assertTrue(any("targets=3 (channel=2 global=1)" in m for m in messages))
        self.assertTrue(any("dropped 1 full queue" in m for m in messages))
        self.assertEqual(q_channel.qsize(), 1)
        self.assertEqual(q_global.qsize(), 1)

    def test_concurrent_set_output_dir_does_not_deadlock_with_notify_sse_log(self):
        """复现 issue #29 并发顺序：_LOG 内同步等待主线程执行 set_output_dir 不死锁。"""
        entered_targets_log = threading.Event()
        main_done = threading.Event()
        worker_done = threading.Event()

        def blocking_log(msg):
            if "targets=" in msg:
                entered_targets_log.set()
                # 模拟后台线程在日志回调中等待 ST 主线程回复
                main_done.wait(timeout=2.0)

        core.set_log(blocking_log)

        q_global = queue.Queue(maxsize=4)
        with core._STATE.lock:
            core._STATE.global_sse_queues.append(q_global)

        def async_worker():
            core.set_editor_line(10, file_path="/tmp/deadlock.md")
            worker_done.set()

        t = threading.Thread(target=async_worker, daemon=True)
        t.start()

        self.assertTrue(
            entered_targets_log.wait(timeout=2.0),
            "worker did not reach targets log",
        )

        # 模拟 ST 主线程此时进入 render.publish -> set_output_dir（需获取 _STATE.lock）
        core.set_output_dir("/tmp/mpe_out")
        main_done.set()

        self.assertTrue(
            worker_done.wait(timeout=2.0),
            "deadlock detected between _notify_sse log and set_output_dir",
        )


class LogSettingsCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.mkdtemp(prefix="mpe_log_test_")
        self._sublime = sys.modules["sublime"]
        self._had_load_settings = hasattr(self._sublime, "load_settings")
        self._orig_load_settings = getattr(self._sublime, "load_settings", None)
        self._orig_debug = log.DEBUG
        self._orig_path = log._PATH
        self._orig_cache = log._SETTINGS_CACHE

    def tearDown(self):
        log.clear_settings_listener()
        log.DEBUG = self._orig_debug
        log._PATH = self._orig_path
        log._SETTINGS_CACHE = self._orig_cache
        if self._had_load_settings:
            self._sublime.load_settings = self._orig_load_settings
        elif hasattr(self._sublime, "load_settings"):
            delattr(self._sublime, "load_settings")
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_logging_never_calls_sublime_api_after_init_settings(self):
        """发版态 (DEBUG=False) 下，init_settings 后打日志绝不再调用 sublime.load_settings。"""
        out_dir = os.path.join(self._tmpdir, "out1")
        fake_settings = _FakeSettings({"output_dir": out_dir})
        self._sublime.load_settings = lambda _name: fake_settings

        log.DEBUG = False
        log.set_path(None)
        log.init_settings()

        def forbid_sublime_api(_name):
            raise AssertionError("log must not call sublime.load_settings on log path")

        self._sublime.load_settings = forbid_sublime_api

        log.clear()
        log.debug("should not be written when debug is off")
        log.info("hello release info")
        log.error("hello release error")

        expected_log = os.path.join(out_dir, "debug.log")
        self.assertTrue(os.path.isfile(expected_log))
        with open(expected_log, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn("should not be written", content)
        self.assertIn("hello release info", content)
        self.assertIn("hello release error", content)

    def test_settings_on_change_refreshes_debug_and_output_dir(self):
        """用户修改 settings 中的 debug / output_dir 时，回调刷新缓存且无需再调 Sublime API。"""
        out_dir1 = os.path.join(self._tmpdir, "out1")
        out_dir2 = os.path.join(self._tmpdir, "out2")
        fake_settings = _FakeSettings({"output_dir": out_dir1})
        self._sublime.load_settings = lambda _name: fake_settings

        log.DEBUG = False
        log.set_path(None)
        log.init_settings()
        self.assertFalse(log._want_debug())
        self.assertEqual(log._file_path(), os.path.join(out_dir1, "debug.log"))

        # 用户打开 "debug": true
        fake_settings.set_data({"output_dir": out_dir1, "debug": True})
        self.assertTrue(log._want_debug())
        self.assertEqual(log._file_path(), os.path.expanduser(log.DEBUG_PATH))

        # 用户关闭 debug 并修改 output_dir
        fake_settings.set_data({"output_dir": out_dir2, "debug": False})
        self.assertFalse(log._want_debug())
        self.assertEqual(log._file_path(), os.path.join(out_dir2, "debug.log"))

        # 注销监听后，后续设置变更不再刷新缓存
        log.clear_settings_listener()
        fake_settings.set_data({"output_dir": out_dir1, "debug": True})
        self.assertFalse(log._want_debug())

    def test_release_script_debug_assignment_format_preserved(self):
        """确保 release.sh 依赖的顶层 DEBUG 赋值格式未被破坏。"""
        log_py = os.path.join(ROOT, "mpe_core", "log.py")
        with open(log_py, "r", encoding="utf-8") as f:
            text = f.read()
        matches = re.findall(r"^DEBUG = (?:True|False)[ \t]*$", text, flags=re.M)
        self.assertEqual(len(matches), 1)


if __name__ == "__main__":
    unittest.main()
