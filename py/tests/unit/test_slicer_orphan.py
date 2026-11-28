"""Слайсер не переживает отменённое задание.

Аудит 2026-11-21: слайсер запущен своей сессией, а отмена снимает группу
воркера — слайсер оставался сиротой и резал в уже удалённом каталоге.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PY_ROOT = Path(__file__).resolve().parents[2]

_CHILD = """
import sys
sys.path.insert(0, {root!r})
from pathlib import Path
from datum.io import slicer
slicer._run([sys.executable, "-c",
             "import os, time; open({pidfile!r}, 'w').write(str(os.getpid())); time.sleep(120)"],
            Path({cwd!r}), 100)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_the_slicer_dies_with_the_worker_that_was_killed(tmp_path):
    pidfile = tmp_path / "pid"
    worker = subprocess.Popen(
        [sys.executable, "-c", _CHILD.format(root=str(PY_ROOT), pidfile=str(pidfile),
                                             cwd=str(tmp_path))],
        start_new_session=True)
    try:
        for _ in range(100):
            if pidfile.is_file() and pidfile.read_text().strip():
                break
            time.sleep(0.1)
        slicer_pid = int(pidfile.read_text())
        assert _alive(slicer_pid)
        os.killpg(worker.pid, signal.SIGKILL)          # так отмена снимает воркер
        worker.wait(timeout=10)
        deadline = time.time() + 12
        while _alive(slicer_pid) and time.time() < deadline:
            time.sleep(0.2)
        assert not _alive(slicer_pid), "слайсер остался сиротой"
    finally:
        if worker.poll() is None:
            worker.kill()


def test_a_finished_run_leaves_no_guard_behind(tmp_path, monkeypatch):
    from datum.io import slicer

    start_guard = slicer._orphan_guard
    guards = []

    def capture(group):
        guard = start_guard(group)
        guards.append(guard)
        return guard

    monkeypatch.setattr(slicer, "_orphan_guard", capture)
    done = slicer._run([sys.executable, "-c", "print('ok')"], tmp_path, 30)
    assert done.returncode == 0 and b"ok" in done.stdout
    [guard] = guards
    assert guard is not None and guard.poll() is not None, +        "сторож обязан уйти вместе с отработавшим слайсером"
