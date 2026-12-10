import asyncio
import csv
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic, time


APPLICATION_ID = "1580645351990370469"
UPDATE_INTERVAL = 15
ACTIVITY_SENT = "Активность отправлена в Discord"
OWNER_SID_HASH = "3c5d529d5d0f347c16efea3fae8e86030ddea2250faf7b35ef32d64399f8c3c4"


def can_manage_custom_status():
    if sys.platform != "win32":
        return False
    whoami = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")
    try:
        result = subprocess.run(
            [str(whoami), "/user", "/fo", "csv", "/nh"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=1,
        )
        _, sid = next(csv.reader(result.stdout.decode("ascii", errors="replace").splitlines()))
        return sha256(sid.encode("ascii")).hexdigest() == OWNER_SID_HASH
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError):
        return False


class DiscordPresence:
    def __init__(self):
        self.details = None
        self.status = ""
        self.stopped = Event()
        self.thread = None

    def set_activity(self, details):
        self.details = details
        if details and self.thread is None:
            self.status = "Подключение к Discord…"
            self.thread = Thread(target=self.run, name="Discord Rich Presence", daemon=True)
            self.thread.start()

    def close(self):
        self.stopped.set()
        if self.thread is not None:
            self.thread.join(timeout=0.5)

    def run(self):
        try:
            from pypresence import Presence
        except ImportError:
            self.status = "Библиотека Discord отсутствует. Запустите Start-Converter-Qt.cmd."
            return

        class TimedPresence(Presence):
            async def handshake(self):
                await asyncio.wait_for(self.handshake_with_client(), timeout=5)

            async def handshake_with_client(self):
                if sys.platform != "win32":
                    await super().handshake()
                    return
                from pypresence.exceptions import DiscordNotFound, InvalidPipe

                # Connect directly so the Windows pipe probe cannot stall the worker.
                for index in range(10):
                    try:
                        await self.create_reader_writer(rf"\\?\pipe\discord-ipc-{index}")
                        break
                    except InvalidPipe:
                        continue
                else:
                    raise DiscordNotFound
                self.send_data(0, {"v": 1, "client_id": self.client_id})
                if (await self.read_output()).get("evt") != "READY":
                    raise InvalidPipe

        rpc = None
        published = None
        started = int(time())
        next_update = 0
        try:
            while not self.stopped.is_set():
                details = self.details
                if details is None:
                    self.disconnect(rpc, clear=published is not None)
                    rpc = published = None
                    next_update = 0
                elif monotonic() >= next_update:
                    next_update = monotonic() + UPDATE_INTERVAL
                    try:
                        if rpc is None:
                            self.status = "Подключение к Discord…"
                            rpc = TimedPresence(APPLICATION_ID, connection_timeout=3, response_timeout=3)
                            rpc.connect()
                        rpc.update(details=details, start=started)
                        published = details
                        self.status = ACTIVITY_SENT
                    except Exception as error:
                        self.status = f"Discord недоступен ({type(error).__name__}). Повтор через 15 секунд."
                        self.disconnect(rpc)
                        rpc = published = None
                self.stopped.wait(1)
        finally:
            self.disconnect(rpc, clear=published is not None)

    @staticmethod
    def disconnect(rpc, *, clear=False):
        if rpc is not None:
            if clear:
                try:
                    rpc.clear()
                except Exception:
                    pass
            try:
                rpc.close()
            except Exception:
                pass
