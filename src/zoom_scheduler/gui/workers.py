"""Run one slow task off the window thread."""

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


class TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    """One call. The window disables the button that started it.

    ``owner`` keeps the signals alive after the pool deletes this runnable.
    """

    def __init__(self, work, owner: QObject) -> None:
        super().__init__()
        self._work = work
        self.signals = TaskSignals(owner)

    @Slot()
    def run(self) -> None:
        try:
            result = self._work()
        except Exception as exc:
            self.signals.failed.emit(str(exc))
            return
        self.signals.finished.emit(result)
