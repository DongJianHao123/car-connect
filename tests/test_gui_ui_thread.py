"""GUI 后台线程的 UI 更新必须调度到 Flet 事件循环线程。

背景：flet 0.86 的 Connection.send_message 只是把消息 put_nowait 进
asyncio.Queue，而 put_nowait 从其他线程调用不会唤醒阻塞在 selector 上的
事件循环（已用独立实验确认：1.5s 后 get() 仍未返回）。因此后台线程直接
page.update() 时，界面要等到下一次与客户端交互才刷新——实测出现过扫描
结果延迟 2~3 分钟才显示的问题。call_soon_threadsafe 会写自唤醒管道，
0ms 内就能执行。

运行: python -m unittest discover -s tests -v
"""
import asyncio
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import gui_flet  # noqa: E402


class _FakeConnection:
    def __init__(self, loop):
        self.loop = loop


class _FakeSession:
    def __init__(self, loop):
        self.connection = _FakeConnection(loop)


class _FakePage:
    def __init__(self, loop=None):
        self.session = _FakeSession(loop) if loop is not None else None
        self.update_calls = []

    def update(self, *controls):
        self.update_calls.append(threading.get_ident())


class _FakeTextField:
    def __init__(self):
        self.value = ""


class UiThreadDispatchTest(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.loop_thread.start()
        self.loop_id = None
        ready = threading.Event()

        def record():
            self.loop_id = threading.get_ident()
            ready.set()

        self.loop.call_soon_threadsafe(record)
        ready.wait(2)
        self.assertIsNotNone(self.loop_id, "事件循环线程未启动")

        self.page = _FakePage(self.loop)
        self.app = object.__new__(gui_flet.CarConnectApp)
        self.app.page = self.page

    def tearDown(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.loop_thread.join(timeout=2)
        self.loop.close()

    def test_background_call_wakes_idle_loop(self):
        """循环空闲（停在 selector 上）时，后台线程的 UI 操作要立刻执行。"""
        executed = threading.Event()
        seen = {}

        def fn():
            seen["thread"] = threading.get_ident()
            executed.set()

        started = threading.Event()
        # 确保调用发生在事件循环完全空闲之后
        threading.Timer(0.1, lambda: (self.app._ui(fn), started.set())).start()
        self.assertTrue(started.wait(1))
        self.assertTrue(executed.wait(1.0),
                        "后台线程的 UI 操作 1s 内未执行（事件循环没有被唤醒）")
        self.assertEqual(seen["thread"], self.loop_id,
                         "UI 操作没有在事件循环线程上执行")

    def test_ui_from_loop_thread_runs_inline(self):
        """已经在事件循环线程上时直接执行，不能自我调度等待（否则死锁）。"""
        result = {}

        async def on_loop():
            def fn():
                result["ran"] = True
                result["thread"] = threading.get_ident()
                return "done"
            result["value"] = self.app._ui(fn)
            result["after"] = result.get("ran", False)

        fut = asyncio.run_coroutine_threadsafe(on_loop(), self.loop)
        fut.result(timeout=2)
        self.assertTrue(result["after"], "_ui 在事件循环线程上应同步执行")
        self.assertEqual(result["thread"], self.loop_id)

    def test_log_from_background_thread_updates_panel_on_loop_thread(self):
        tmp = tempfile.mkdtemp()
        log_path = os.path.join(tmp, "ui_thread.log")
        self.app.log_textfield = _FakeTextField()

        with mock.patch.object(config, "LOG_FILE", log_path):
            self.app._log("后台线程日志")

        import time
        deadline = time.monotonic() + 2
        while "后台线程日志" not in self.app.log_textfield.value and time.monotonic() < deadline:
            time.sleep(0.01)

        self.assertIn("后台线程日志", self.app.log_textfield.value)
        self.assertTrue(self.page.update_calls, "page.update 未被调用")
        self.assertTrue(all(t == self.loop_id for t in self.page.update_calls),
                        "page.update 不在事件循环线程上执行")

    def test_ui_without_loop_runs_inline(self):
        """无 Flet session（单测/冒烟模拟环境）时退化为同步执行。"""
        page = _FakePage(loop=None)
        app = object.__new__(gui_flet.CarConnectApp)
        app.page = page
        flag = {}
        app._ui(lambda: flag.setdefault("ok", True))
        self.assertTrue(flag.get("ok"))

    def test_log_reaches_send_queue_with_idle_loop(self):
        """复刻 Flet 发送链路：send loop 在事件循环上 await 队列，
        后台线程写日志后，更新必须在没有其它客户端事件的情况下也能送达。"""
        import time as _time

        send_queue = asyncio.Queue()
        applied = []

        class _QueuePage(_FakePage):
            def update(self, *controls):
                send_queue.put_nowait(threading.get_ident())

        page = _QueuePage(self.loop)
        app = object.__new__(gui_flet.CarConnectApp)
        app.page = page
        app.log_textfield = _FakeTextField()

        async def send_loop():
            sender = await send_queue.get()
            applied.append(sender)

        # 让 send loop 先进入 await get()，事件循环回到空闲
        waiting = threading.Event()

        async def mark_waiting():
            waiting.set()
            await asyncio.sleep(0)  # 让出后真正阻塞在 send_loop 里

        async def run():
            asyncio.create_task(send_loop())
            await mark_waiting()

        fut = asyncio.run_coroutine_threadsafe(run(), self.loop)
        fut.result(timeout=2)
        self.assertTrue(waiting.wait(1))
        _time.sleep(0.1)

        tmp = tempfile.mkdtemp()
        with mock.patch.object(config, "LOG_FILE", os.path.join(tmp, "q.log")):
            app._log("送到发送队列")

        deadline = _time.monotonic() + 1.0
        while not applied and _time.monotonic() < deadline:
            _time.sleep(0.01)
        self.assertTrue(applied, "后台线程更新没有送达发送队列（事件循环未被唤醒）")
        self.assertEqual(applied[0], self.loop_id)


if __name__ == "__main__":
    unittest.main()
