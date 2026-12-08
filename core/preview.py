import io
import os
import subprocess

from .ffmpeg import NOWIN, find_ffmpeg, probe
from .images import IMG_IN, Image
from .media import AUDIO_EXT, SIZES, VIDEO_EXT
from .util import fmt_time, human


PW, PH = 200, 150


def build_cover_preview(path, size_key):
    """Миниатюра будущего кадра: картинка по центру на чёрном фоне нужного формата."""
    W, H = SIZES.get(size_key, (1280, 720))
    sc = min(PW / W, PH / H)
    cw, ch = max(1, int(W * sc)), max(1, int(H * sc))
    canvas = Image.new("RGB", (cw, ch), (0, 0, 0))
    cap = f"{W}×{H} · чёрный фон"
    if path and os.path.isfile(path):
        try:
            with Image.open(path) as im:
                try:
                    im.draft("RGB", (cw * 2, ch * 2))
                except Exception:
                    pass
                im.load()
                im = im.convert("RGBA")
                im.thumbnail((cw, ch))
            canvas.paste(im, ((cw - im.width) // 2, (ch - im.height) // 2), im)
            cap = f"{W}×{H} · {os.path.basename(path)}"
        except Exception:
            cap = f"{W}×{H} · не удалось открыть картинку"
    return canvas, cap


def load_preview(path):
    """(PIL-картинка или None, подпись, это_аудио)"""
    ext = os.path.splitext(path)[1].lower()
    size = human(os.path.getsize(path))
    if ext in IMG_IN:
        with Image.open(path) as im:
            w, h = im.size
            try:
                im.draft("RGB", (PW * 2, PH * 2))
            except Exception:
                pass
            im.load()
            im = im.convert("RGBA")
            im.thumbnail((PW, PH))
        return im, f"{w}×{h} · {size}", False
    info = probe(path)
    parts = []
    if info.get("w"):
        parts.append(f"{info['w']}×{info['h']}")
    if info.get("dur"):
        parts.append(fmt_time(info["dur"]))
    parts.append(size)
    cap = " · ".join(parts)
    ff = find_ffmpeg()
    if ext in VIDEO_EXT and ff:
        r = subprocess.run([ff, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", path,
                            "-frames:v", "1", "-vf", f"scale='min({PW},iw)':-2",
                            "-f", "image2pipe", "-vcodec", "png", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           creationflags=NOWIN, timeout=30)
        if r.stdout:
            im = Image.open(io.BytesIO(r.stdout))
            im.load()
            return im, cap, False
        return None, cap, False
    return None, cap, ext in AUDIO_EXT
