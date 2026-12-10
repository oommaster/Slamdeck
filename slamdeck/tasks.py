"""Run work on background threads without freezing the UI."""

from __future__ import annotations

from PySide6.QtCore import QObject, QThread, Signal

# Workers have no Qt parent, so keep a Python reference until their thread ends;
# otherwise a closed dialog could let one be garbage-collected mid-run.
_active: set = set()


def run_worker(worker: QObject, parent: QObject) -> QThread:
    """Start `worker.run()` on a new thread. The worker must have finished/failed signals.

    Connect slots that are methods of QObjects living on the UI thread, so Qt delivers the
    results on the UI thread.
    """
    thread = QThread(parent)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    pair = (thread, worker)
    _active.add(pair)
    thread.finished.connect(lambda: _active.discard(pair))
    thread.finished.connect(worker.deleteLater)
    thread.start()
    return thread


class FuncWorker(QObject):
    """Runs fn() and emits its return value, or the error message."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.finished.emit(result)


def run_in_thread(fn, parent: QObject) -> FuncWorker:
    worker = FuncWorker(fn)
    run_worker(worker, parent)
    return worker
