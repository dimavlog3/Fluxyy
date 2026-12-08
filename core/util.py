import os
import re


def human(n):
    n = float(n)
    for u in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024:
            return f"{n:.0f} {u}" if (u == "Б" or n >= 100) else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} ТБ"


def plural(n):
    if 11 <= n % 100 <= 14:
        return "файлов"
    return {1: "файл", 2: "файла", 3: "файла", 4: "файла"}.get(n % 10, "файлов")


def fmt_time(s):
    s = int(s)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def unique_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 1
    while os.path.exists(f"{base}_{i}{ext}"):
        i += 1
    return f"{base}_{i}{ext}"


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", s or "").strip(" .")[:150] or "file"
