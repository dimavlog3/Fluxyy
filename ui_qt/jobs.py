from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from core.download import Stopped, err_text
from core.job import Job
from ui_qt.anim import SmoothProgressBar


class BatchSkipped(Exception):
    pass


class TaskDelivery(QObject):
    completed = Signal(bool, object)
    pending = set()

    def __init__(self, ready, failed):
        super().__init__()
        self.ready = ready
        self.failed = failed
        self.completed.connect(self.deliver, Qt.ConnectionType.QueuedConnection)

    @Slot(bool, object)
    def deliver(self, succeeded, result):
        try:
            callback = self.ready if succeeded else self.failed
            if callback is not None:
                callback(result)
        finally:
            self.pending.discard(self)


class Task(QRunnable):
    def __init__(self, work, ready, failed=None):
        super().__init__()
        self.work = work
        self.delivery = TaskDelivery(ready, failed)

    def run(self):
        try:
            result = self.work()
        except Exception as exc:
            succeeded, result = False, err_text(exc)
        else:
            succeeded = True
        try:
            if isValid(self.delivery):
                self.delivery.completed.emit(succeeded, result)
        except RuntimeError:
            if isValid(self.delivery):
                raise

    def start(self):
        self.delivery.pending.add(self.delivery)
        QThreadPool.globalInstance().start(self)


class BatchWorker(QRunnable):
    class Signals(QObject):
        row = Signal(int, str)
        progress = Signal(int)
        done = Signal(int, int, int, bool)

    def __init__(self, sources, work, initial_status):
        super().__init__()
        self.s = self.Signals()
        self.job = Job()
        self.sources = tuple(sources)
        self.work = work
        self.initial_status = initial_status

    def run(self):
        succeeded = failed = skipped = 0
        total = len(self.sources)
        for index, source in enumerate(self.sources):
            if self.job.stop:
                for remaining in range(index, total):
                    self.s.row.emit(remaining, "Пропущено")
                break
            self.s.row.emit(index, self.initial_status)

            def progress(fraction):
                self.s.progress.emit(round((index + fraction) / total * 1000))

            def status(message):
                self.s.row.emit(index, message)

            try:
                name = self.work(source, self.job, progress, status)
            except Stopped:
                status("Остановлено")
                for remaining in range(index + 1, total):
                    self.s.row.emit(remaining, "Пропущено")
                break
            except BatchSkipped as exc:
                status(str(exc))
                skipped += 1
            except Exception as exc:
                status(f"Ошибка: {err_text(exc)}")
                failed += 1
            else:
                status(f"Готово · {name}")
                succeeded += 1
            progress(1)
        self.s.done.emit(succeeded, failed, skipped, self.job.stop)


class BatchControls(QWidget):
    finished = Signal()

    def __init__(self, action):
        super().__init__()
        self.worker = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.progress = SmoothProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        layout.addWidget(self.progress)
        row = self.action_row = QHBoxLayout()
        self.start_button = QPushButton(action)
        self.start_button.setProperty("accent", True)
        self.stop_button = QPushButton("Стоп")
        self.stop_button.hide()
        self.stop_button.clicked.connect(self.cancel)
        self.status = QLabel(objectName="imageSecondary")
        row.addWidget(self.start_button)
        row.addWidget(self.stop_button)
        row.addWidget(self.status, 1)
        layout.addLayout(row)

    def start(self, sources, work, initial_status, row_status):
        self.worker = BatchWorker(sources, work, initial_status)
        self.worker.s.row.connect(row_status, Qt.ConnectionType.QueuedConnection)
        self.worker.s.progress.connect(self.progress.setValue, Qt.ConnectionType.QueuedConnection)
        self.worker.s.done.connect(self.done, Qt.ConnectionType.QueuedConnection)
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.progress.setValue(0)
        self.progress.show()
        self.status.setText(initial_status)
        QThreadPool.globalInstance().start(self.worker)

    def cancel(self):
        if self.worker is not None:
            self.worker.job.cancel()
            self.stop_button.setEnabled(False)
            self.status.setText("Останавливаю…")

    def done(self, succeeded, failed, skipped, stopped):
        self.worker = None
        self.stop_button.hide()
        result = "Остановлено" if stopped else "Готово"
        errors = f" · Ошибок: {failed}" if failed else ""
        skips = f" · Пропущено: {skipped}" if skipped else ""
        self.status.setText(f"{result} · Файлов: {succeeded}{skips}{errors}")
        self.finished.emit()
