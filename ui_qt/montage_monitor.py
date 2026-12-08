import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Event, Lock

from PySide6.QtCore import QObject, QRectF, QRunnable, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

from core.ffmpeg import NOWIN, find_ffmpeg
from core.job import Job, terminate_process
from core.timeline_io import renderable_clips
from core.timeline_model import export_range, preview_size, preview_tail, render_args
from ui_qt.jobs import Task
from ui_qt.theme import COLORS


def render_frame(clips, cursor, size, fps, job=None):
    if job is not None and job.stop:
        return QImage()
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден")
    duration = 1 / fps
    active = export_range(renderable_clips(clip for clip in clips if clip.kind == "V"), cursor, cursor + duration)
    if not active:
        return QImage()
    args = render_args(active, size, fps, preview=True, duration=duration, stream="video")
    with subprocess.Popen([ffmpeg, *args[:-1], "-frames:v", "1", args[-1]], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=NOWIN) as proc:
        if job is not None:
            job.proc = proc
            if job.stop:
                job.cancel()
        try:
            data, error = proc.communicate(timeout=12)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise RuntimeError("FFmpeg не успел подготовить кадр.")
        finally:
            if job is not None:
                job.proc = None
    if job is not None and job.stop:
        return QImage()
    width, height = preview_size(size)
    stride = width * 3
    if proc.returncode or len(data) < stride * height:
        raise RuntimeError(error.decode("utf-8", "replace").strip() or "Нет кадра")
    return QImage(data, width, height, stride, QImage.Format.Format_RGB888).copy()


class FrameSource(QObject):
    frame_ready = Signal(QImage)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.pending = None
        self.running = False
        self.generation = 0
        self.closed = False
        self.job = None

    def request(self, clips, cursor, size, fps):
        if self.closed:
            return
        self.generation += 1
        self.pending = (self.generation, tuple(clips), cursor, size, fps)
        if not self.running:
            self.start_next()

    def start_next(self):
        if self.pending is None:
            return
        token, *args = self.pending
        self.pending = None
        self.running = True
        job = self.job = Job()
        Task(lambda: render_frame(*args, job), lambda image: self.finished(token, image, ""),
             lambda error: self.finished(token, QImage(), error)).start()

    def finished(self, token, image, error):
        self.running = False
        self.job = None
        if self.closed:
            return
        if token == self.generation or not image.isNull():
            self.frame_ready.emit(image)
        if error and token == self.generation:
            self.failed.emit(error)
        self.start_next()

    def close(self):
        self.closed = True
        self.pending = None
        if self.job is not None:
            self.job.cancel()


class PlaybackWorker(QRunnable):
    class Signals(QObject):
        frame = Signal(int, float, QImage)
        finished = Signal(int, str)
        warning = Signal(str)

    def __init__(self, token, clips, cursor, end, size, fps):
        super().__init__()
        self.token, self.cursor, self.size, self.fps = token, cursor, size, fps
        self.clips = preview_tail(renderable_clips(clips), cursor)
        self.remaining = end - cursor
        self.s = self.Signals()
        self.stopped = Event()
        self.lock = Lock()
        self.processes = []

    def launch(self, args, **kwargs):
        with self.lock:
            if self.stopped.is_set():
                return None
            proc = subprocess.Popen(args, creationflags=NOWIN, **kwargs)
            self.processes.append(proc)
            return proc

    def stop(self):
        self.stopped.set()
        with self.lock:
            for proc in reversed(self.processes):
                try:
                    terminate_process(proc)
                except OSError:
                    pass

    def start_audio(self, ffmpeg):
        if not any(clip.kind == "A" for clip in self.clips):
            return
        sibling = Path(ffmpeg).with_name("ffplay.exe" if os.name == "nt" else "ffplay")
        player = str(sibling) if sibling.is_file() else shutil.which("ffplay")
        if not player:
            self.s.warning.emit("Для звука в предпросмотре нужен ffplay.")
            return
        args = render_args(self.clips, self.size, self.fps, duration=self.remaining, stream="audio")
        audio = self.launch([ffmpeg, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if audio is not None:
            try:
                self.launch([player, "-loglevel", "error", "-nodisp", "-autoexit", "-f", "s16le",
                             "-ar", "48000", "-ch_layout", "stereo", "-i", "pipe:0"], stdin=audio.stdout,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            finally:
                audio.stdout.close()

    def run(self):
        error = ""
        try:
            ffmpeg = find_ffmpeg()
            if not ffmpeg:
                raise RuntimeError("FFmpeg не найден")
            args = render_args(self.clips, self.size, self.fps, preview=True,
                               duration=self.remaining, stream="video")
            width, height = preview_size(self.size)
            stride = width * 3
            with tempfile.TemporaryFile() as log:
                video = self.launch([ffmpeg, *args], stdout=subprocess.PIPE, stderr=log)
                if video is not None:
                    started = None
                    for index in range(max(1, round(self.remaining * self.fps))):
                        if self.stopped.is_set():
                            break
                        data = video.stdout.read(stride * height)
                        if len(data) != stride * height:
                            if not self.stopped.is_set() and video.wait():
                                log.seek(0)
                                raise RuntimeError(log.read().decode("utf-8", "replace").strip() or "Нет кадров")
                            break
                        if started is None:
                            try:
                                self.start_audio(ffmpeg)
                            except OSError as exc:
                                self.s.warning.emit(str(exc))
                            started = time.monotonic()
                        if self.stopped.wait(max(0, started + index/self.fps - time.monotonic())):
                            break
                        image = QImage(data, width, height, stride, QImage.Format.Format_RGB888).copy()
                        self.s.frame.emit(self.token, self.cursor + index/self.fps, image)
        except (OSError, ValueError, RuntimeError) as exc:
            if not self.stopped.is_set():
                error = str(exc)
        finally:
            self.stop()
            for proc in self.processes:
                if proc.stdout is not None and not proc.stdout.closed:
                    proc.stdout.close()
                proc.wait()
            self.s.finished.emit(self.token, error)


class MonitorWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 150)
        self.setAccessibleName("Монитор видеомонтажа")
        self.image = QImage()

    @Slot(QImage)
    def set_frame(self, image):
        self.image = image
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(COLORS["monitor"]))
        if self.image.isNull():
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                        size.width(), size.height())
        painter.drawImage(target, self.image)
