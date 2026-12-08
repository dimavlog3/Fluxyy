import json
import os
import tempfile


SETTINGS = {}


def settings_file():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Converter", "settings.json")


def load_settings():
    try:
        with open(settings_file(), encoding="utf-8") as f:
            SETTINGS.update(json.load(f))
    except Exception:
        pass


def save_settings():
    pending = None
    try:
        p = settings_file()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(p),
                                         prefix="settings-", suffix=".tmp", delete=False) as f:
            pending = f.name
            json.dump(SETTINGS, f, ensure_ascii=False, indent=1)
        os.replace(pending, p)
        pending = None
        return True
    except (OSError, TypeError, ValueError):
        return False
    finally:
        if pending:
            try:
                os.unlink(pending)
            except OSError:
                pass
