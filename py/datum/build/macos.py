"""Сведения о резидентной памяти и завершении процесса на macOS."""

from __future__ import annotations

import ctypes
import os
import select
import signal
import threading

# <sys/proc_info.h>: proc_taskinfo содержит шесть uint64_t, затем
# двенадцать int32_t. pti_resident_size — второе поле.
_TASK_INFO_SIZE = 96
_PROC_PIDTASKINFO = 4
_proc_pidinfo = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidinfo
_proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                         ctypes.c_void_p, ctypes.c_int)
_proc_pidinfo.restype = ctypes.c_int


def resident_mb(pid: int) -> float:
    fields = (ctypes.c_uint64 * (_TASK_INFO_SIZE // 8))()
    size = _proc_pidinfo(pid, _PROC_PIDTASKINFO, 0, fields, _TASK_INFO_SIZE)
    return fields[1] / 1024 ** 2 if size == _TASK_INFO_SIZE else 0.0


def die_with_parent(parent: int) -> None:
    if os.getppid() != parent:
        os._exit(1)
    watcher = select.kqueue()
    event = select.kevent(parent, filter=select.KQ_FILTER_PROC,
                         flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                         fflags=select.KQ_NOTE_EXIT)
    try:
        watcher.control([event], 0)
    except ProcessLookupError:
        os._exit(1)

    def wait() -> None:
        try:
            watcher.control(None, 1)
        finally:
            watcher.close()
        os.killpg(os.getpgrp(), signal.SIGKILL)

    threading.Thread(target=wait, name="datum-worker-parent", daemon=True).start()
