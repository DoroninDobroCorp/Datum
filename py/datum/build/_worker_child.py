"""Свежий интерпретатор для расчётов на macOS."""

from __future__ import annotations

import pickle
import sys
from pathlib import Path

from datum.build.worker import _child


def _run(payload: bytes):
    # Ссылки на операции восстанавливаются после загрузки общего реестра:
    # при прямом импорте отдельных ops_* возможен цикл.
    import datum.tools.ops  # noqa: F401

    fn, args, kwargs = pickle.loads(payload)
    return fn(*args, **kwargs)


if __name__ == "__main__":
    task_path, result_path, parent = sys.argv[1:]
    limits, import_paths, payload = pickle.loads(Path(task_path).read_bytes())
    sys.path[:] = list(dict.fromkeys([*import_paths, *sys.path]))
    _child(_run, (payload,), {}, result_path, limits, parent_pid=int(parent))
