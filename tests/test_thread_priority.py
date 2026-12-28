"""Высокий приоритет получает только поток, который появился при взводе сторожа, и только если он один."""

from __future__ import annotations

import sys

import pytest

from platforms.windows import thread_priority


class _Windows:
    def __init__(self, threads):
        self.threads, self.opened, self.closed, self.raised = list(threads), [], [], []

    def functions(self):
        def following(_process, handle, _access, _attributes, _flags, after):
            place = 0 if handle is None else self.threads.index(handle.value) + 1
            if place >= len(self.threads):
                return -1
            after._obj.value = self.threads[place]
            self.opened.append(self.threads[place])
            return 0

        return (following, lambda handle: handle.value, lambda handle: self.closed.append(handle.value),
                lambda handle, level: self.raised.append((handle.value, level)) or 1)


@pytest.mark.parametrize(("after", "raised"), [
    ([11, 12, 13], [(13, 15)]),  # сторож
    ([11, 12], []),  # новый поток уже закончился
    ([11, 12, 13, 14], []),  # рядом появился чужой поток: кто из них сторож, неизвестно
])
def test_only_the_single_new_thread_is_hurried(monkeypatch, after, raised):
    windows = _Windows([11, 12])
    monkeypatch.setattr(thread_priority, "_functions", windows.functions)
    before = thread_priority.own_threads()
    assert before == {11, 12}
    windows.threads = after
    assert thread_priority.hurry_new_thread(before) is bool(raised)
    assert windows.raised == raised
    assert sorted(windows.opened) == sorted(windows.closed)  # ни одной незакрытой ручки: взвод идёт раз в две секунды


@pytest.mark.skipif(sys.platform != "win32", reason="настоящие потоки Windows")
def test_real_threads_of_this_program():
    import threading

    before = thread_priority.own_threads()
    assert threading.get_native_id() in before
    stop = threading.Event()
    thread = threading.Thread(target=stop.wait, daemon=True)
    thread.start()
    try:
        assert thread.native_id in thread_priority.own_threads() - before
        assert thread_priority.hurry_new_thread(before)
    finally:
        stop.set()
