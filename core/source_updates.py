import os
import re
import shutil
import subprocess
from pathlib import Path

from .ffmpeg import NOWIN


ORIGIN = "https://github.com/dimavlog3/converter-redaktor"
BRANCH = "main"
REMOTE_REF = f"refs/remotes/origin/{BRANCH}"


class UpdateError(RuntimeError):
    pass


def find_git():
    git = shutil.which("git")
    if git:
        return git
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates = sorted(Path(local, "GitHubDesktop").glob("app-*/resources/app/git/cmd/git.exe"),
                            key=lambda path: path.stat().st_mtime, reverse=True)
        if candidates:
            return str(candidates[0])
    raise UpdateError("Для обновления исходников нужен Git или GitHub Desktop.")


class SourceUpdater:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def git(self, *args, allow_failure=False, error=None):
        executable = find_git()
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
        try:
            process = subprocess.run([executable, "-C", str(self.directory), *args],
                                     capture_output=True, encoding="utf-8", errors="replace",
                                     timeout=35, env=env, creationflags=NOWIN)
        except subprocess.TimeoutExpired as exc:
            raise UpdateError("Git не ответил вовремя. Повторите проверку позже.") from exc
        if process.returncode:
            if allow_failure:
                return None
            raise UpdateError(error or "Операция Git не выполнена. Проверьте локальный репозиторий.")
        return process.stdout.strip()

    def check_repository(self):
        root = self.git("rev-parse", "--show-toplevel", allow_failure=True)
        if not root or Path(root).resolve() != self.directory:
            raise UpdateError("Для обновлений откройте конвертер из клона репозитория GitHub.")
        origin = self.git("remote", "get-url", "origin", allow_failure=True)
        if not origin or origin.rstrip("/").removesuffix(".git").casefold() != ORIGIN.casefold():
            raise UpdateError("У этого клона указан другой репозиторий обновлений.")
        if self.git("branch", "--show-current") != BRANCH:
            raise UpdateError("Для обновления переключитесь на ветку main в GitHub Desktop.")

    def check(self):
        self.check_repository()
        self.git("fetch", "--no-tags", "origin", f"refs/heads/{BRANCH}:{REMOTE_REF}",
                 error="Не удалось проверить GitHub. Проверьте сеть и доступ к приватному репозиторию.")
        current = self.git("rev-parse", "HEAD")
        latest = self.git("rev-parse", REMOTE_REF)
        if current == latest:
            return None
        if self.git("merge-base", "--is-ancestor", current, latest, allow_failure=True) is not None:
            return latest
        if self.git("merge-base", "--is-ancestor", latest, current, allow_failure=True) is not None:
            return None
        raise UpdateError("Локальная ветка разошлась с GitHub. Синхронизируйте её в GitHub Desktop.")

    def apply(self, revision):
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
            raise UpdateError("Не удалось определить версию обновления.")
        self.check_repository()
        if self.git("status", "--porcelain"):
            raise UpdateError("В проекте есть локальные изменения. Сохраните их в GitHub Desktop перед обновлением.")
        if self.git("rev-parse", REMOTE_REF) != revision:
            raise UpdateError("Версия на GitHub изменилась. Проверьте обновления снова.")
        self.git("merge", "--ff-only", revision, error="Не удалось применить версию без слияния веток.")
