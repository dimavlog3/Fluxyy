import hashlib
import io
import os
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ARCHIVE_URL = "https://api.github.com/repos/dimavlog3/converter-redaktor/zipball/main"
MAX_ARCHIVE_SIZE = 16 * 1024 * 1024
ROOT_FILES = {"app_qt.py", "Start-Converter-Qt.cmd", "Start-Converter-Qt.vbs", "Update-Fluxyy.cmd", "README.md"}
SOURCE_DIRECTORIES = {"core", "ui_qt", "legacy_tk"}
SOURCE_SUFFIXES = {".py", ".pyw", ".cmd", ".txt"}
UI_ASSET_SUFFIXES = {".qss", ".svg", ".png", ".ico"}
REQUIRED_FILES = {
    "app_qt.py", "core/source_updates.py", "ui_qt/requirements.txt", "ui_qt/converters.qss",
}


class UpdateError(RuntimeError):
    pass


def download_archive():
    request = Request(ARCHIVE_URL, headers={"User-Agent": "Converter-Qt"})
    token = os.environ.get("CONVERTER_UPDATE_TOKEN")
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urlopen(request, timeout=20) as response:
            data = response.read(MAX_ARCHIVE_SIZE + 1)
    except HTTPError as exc:
        if exc.code in (401, 404):
            raise UpdateError("Архив GitHub недоступен. Для приватного репозитория нужен CONVERTER_UPDATE_TOKEN.") from exc
        raise UpdateError(f"GitHub вернул ошибку HTTP {exc.code}. Повторите проверку позже.") from exc
    except (URLError, OSError) as exc:
        raise UpdateError("Не удалось скачать обновление. Проверьте подключение к интернету.") from exc
    if len(data) > MAX_ARCHIVE_SIZE:
        raise UpdateError("Архив обновления слишком большой.")
    return data


def read_sources(data):
    sources = {}
    seen = set()
    roots = set()
    total_size = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                root, separator, name = entry.filename.partition("/")
                if name in {".gitattributes", ".gitignore"}:
                    continue
                if not separator or any(
                    not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", part)
                    or part.endswith(".") or PureWindowsPath(part).is_reserved()
                    for part in (root, *name.split("/"))
                ):
                    raise UpdateError("В архиве обновления обнаружен недопустимый путь.")
                roots.add(root)
                path = PurePosixPath(name)
                if name not in ROOT_FILES and not (
                    len(path.parts) > 1 and path.parts[0] in SOURCE_DIRECTORIES
                    and (path.suffix in SOURCE_SUFFIXES
                         or (path.parts[0] == "ui_qt" and path.suffix in UI_ASSET_SUFFIXES))
                ):
                    continue
                total_size += entry.file_size
                if (name.casefold() in seen or stat.S_ISLNK(entry.external_attr >> 16)
                        or total_size > MAX_ARCHIVE_SIZE):
                    raise UpdateError("Архив обновления содержит недопустимые файлы.")
                seen.add(name.casefold())
                sources[name] = archive.read(entry)
    except UpdateError:
        raise
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise UpdateError("Не удалось прочитать архив обновления.") from exc
    if len(roots) != 1 or not REQUIRED_FILES.issubset(sources):
        raise UpdateError("В архиве обновления отсутствуют файлы конвертера.")
    return sources


class SourceUpdater:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.pending = None


    def destination(self, name):
        path = self.directory / name
        if path.resolve() != path or path.is_symlink():
            raise UpdateError(f"Путь к файлу обновления перенаправлен: {name}")
        return path

    def check(self):
        self.pending = None
        data = download_archive()
        changes = {}
        for name, contents in read_sources(data).items():
            path = self.destination(name)
            current = path.read_bytes() if path.exists() else None
            if current is None or current.replace(b"\r\n", b"\n") != contents.replace(b"\r\n", b"\n"):
                changes[name] = (current, contents)
        if not changes:
            return None
        revision = hashlib.sha256(data).hexdigest()
        self.pending = (revision, changes)
        return revision

    def apply(self, revision):
        if self.pending is None or self.pending[0] != revision:
            raise UpdateError("Проверьте обновления снова.")
        changes = self.pending[1]
        for name, (original, _) in changes.items():
            path = self.destination(name)
            current = path.read_bytes() if path.exists() else None
            if current != original:
                raise UpdateError(f"Файл изменился после проверки: {name}. Проверьте обновления снова.")

        backup_root = self.destination("update-backups")
        backup_root.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="before-", dir=backup_root))
        installed = []
        with tempfile.TemporaryDirectory(prefix="stage-", dir=backup_root) as staging:
            for name, (original, contents) in changes.items():
                if original is not None:
                    saved = backup / name
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    saved.write_bytes(original)
                staged = Path(staging) / name
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(contents)
            try:
                for name in changes:
                    path = self.destination(name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    (Path(staging) / name).replace(path)
                    installed.append(name)
            except (OSError, UpdateError) as exc:
                failed = []
                for name in reversed(installed):
                    try:
                        path = self.destination(name)
                        if changes[name][0] is None:
                            path.unlink()
                        else:
                            saved = Path(staging) / name
                            shutil.copyfile(backup / name, saved)
                            saved.replace(path)
                    except (OSError, UpdateError):
                        failed.append(name)
                if failed:
                    raise UpdateError(f"Не удалось восстановить: {', '.join(failed)}. Копии файлов: {backup}") from exc
                raise UpdateError(f"Не удалось установить обновление: {exc}") from exc
        self.pending = None


def main():
    print("Проверяю обновления Fluxyy…")
    updater = SourceUpdater(Path(__file__).resolve().parents[1])
    try:
        revision = updater.check()
        if revision is None:
            print("Все файлы актуальны.")
        else:
            updater.apply(revision)
            print("Обновление установлено. Можно запустить Fluxyy.")
    except (OSError, UpdateError) as error:
        print(f"Обновление не удалось. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
