import io
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Signal
from PySide6.QtGui import QImage

from core.images import IMG_FORMATS, Image, ImageOps, convert_image
from core.job import Job
from core.util import unique_path


class Worker(QRunnable):
    class Signals(QObject):
        progress = Signal(int, str)
        done = Signal(list, object)

    def __init__(self, files, fmt, quality, out, *, ico_sizes=None):
        super().__init__()
        self.s = self.Signals()
        self.job = Job()
        self.files = tuple(files)
        self.fmt = fmt
        self.quality = quality
        self.out = Path(out) if out else None
        self.ico_sizes = ico_sizes

    def convert_file(self, source):
        source = Path(source)
        folder = self.out or source.parent
        folder.mkdir(parents=True, exist_ok=True)
        extension = IMG_FORMATS[self.fmt][0]
        candidate = folder / (source.stem + extension)
        while not self.job.stop:
            target = Path(unique_path(candidate))
            try:
                stream = target.open("xb")
            except FileExistsError:
                continue
            try:
                with stream:
                    convert_image(source, stream, self.fmt, self.quality, self.job, None,
                                  ico_sizes=self.ico_sizes)
                written = target.stat().st_size
            except Exception:
                target.unlink(missing_ok=True)
                raise
            if not written:
                target.unlink(missing_ok=True)
                return None
            return target
        return None

    def run(self):
        errors = []
        last_output_path = None
        for index, source in enumerate(self.files, start=1):
            if self.job.stop:
                break
            try:
                path = self.convert_file(source)
                if path is None:
                    break
                last_output_path = path
            except Exception as exc:
                errors.append((source, str(exc)))
            self.s.progress.emit(index, Path(source).name)
        self.s.done.emit(errors, last_output_path)


class ThumbnailWorker(QRunnable):
    class Signals(QObject):
        ready = Signal(int, QImage)

    def __init__(self, files, size):
        super().__init__()
        self.s = self.Signals()
        self.files = files
        self.size = size

    def run(self):
        for identifier, source in self.files:
            try:
                with Image.open(source) as source_image:
                    source_image.draft("RGB", (self.size * 2, self.size * 2))
                    image = ImageOps.exif_transpose(source_image)
                    image.thumbnail((self.size, self.size))
                    buffer = io.BytesIO()
                    image.convert("RGBA").save(buffer, "PNG")
                thumbnail = QImage.fromData(buffer.getvalue(), "PNG")
                if not thumbnail.isNull():
                    self.s.ready.emit(identifier, thumbnail)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
