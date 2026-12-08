from base64 import b64decode, b64encode
from binascii import Error

from PySide6.QtCore import QByteArray

from core.settings import SETTINGS, save_settings


def restore_geometry(window, key):
    value = SETTINGS.get(key)
    if not isinstance(value, str):
        return
    try:
        geometry = b64decode(value, validate=True)
    except (Error, ValueError):
        return
    # Qt moves a restored window into the available area if its monitor is gone.
    window.restoreGeometry(QByteArray(geometry))


def save_geometry(window, key):
    value = b64encode(bytes(window.saveGeometry())).decode("ascii")
    if SETTINGS.get(key) != value:
        SETTINGS[key] = value
        save_settings()
