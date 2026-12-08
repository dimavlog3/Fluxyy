import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    with tempfile.TemporaryDirectory(prefix="converter-start-") as directory:
        status = Path(directory, "startup")
        try:
            process = subprocess.Popen([str(pythonw), str(root / "app_qt.py")], cwd=root,
                                       env={**os.environ, "CONVERTER_STARTUP_STATUS": str(status)})
        except OSError as error:
            print(error, file=sys.stderr)
            return 1
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if status.is_file():
                result = status.read_text(encoding="utf-8")
                if result == "ready":
                    return 0
                print(result, file=sys.stderr)
                return 1
            code = process.poll()
            if code is not None:
                # The child may have published a diagnostic just before exiting.
                result = status.read_text(encoding="utf-8") if status.is_file() else ""
                if result == "ready":
                    return 0
                print(result or f"Конвертер завершился с кодом {code} до открытия окна.", file=sys.stderr)
                return 1
            time.sleep(.1)
        print("Конвертер не подтвердил открытие окна за 40 секунд.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
