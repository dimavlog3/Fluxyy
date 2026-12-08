import os
import tempfile

from .ffmpeg import find_ffmpeg, probe, run_ffmpeg
from .images import Image


EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
H264 = lambda crf, q: ["-vf", EVEN, "-c:v", "libx264", "-crf", str(crf), "-preset", "medium",
                       "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
VID_FORMATS = {
    "MP4": (".mp4", lambda crf, q: H264(crf, q) + ["-movflags", "+faststart"]),
    "MKV": (".mkv", H264),
    "MOV": (".mov", H264),
    "WEBM": (".webm", lambda crf, q: ["-c:v", "libvpx-vp9", "-crf", str(crf), "-b:v", "0",
                                      "-row-mt", "1", "-c:a", "libopus"]),
    "AVI": (".avi", lambda crf, q: ["-c:v", "mpeg4", "-q:v", str(max(2, int(31 - q * 0.29))),
                                    "-c:a", "libmp3lame"]),
    "GIF": (".gif", lambda crf, q: ["-vf", "fps=15,scale=480:-2:flags=lanczos,split[a][b];"
                                    "[a]palettegen[p];[b][p]paletteuse", "-an", "-loop", "0"]),
}
MP3_KBPS = [245, 225, 190, 175, 165, 130, 115, 100, 85, 65]
OGG_KBPS = [64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 500]


def mp3_q(q):
    return max(0, min(9, round(9 - q * 0.09)))


def ogg_q(q):
    return max(0, min(10, round(q / 10)))


AUD_FORMATS = {
    "MP3": (".mp3", lambda crf, q: ["-vn", "-c:a", "libmp3lame", "-q:a", str(mp3_q(q))]),
    "OGG": (".ogg", lambda crf, q: ["-vn", "-c:a", "libvorbis", "-q:a", str(ogg_q(q))]),
    "WAV": (".wav", lambda crf, q: ["-vn", "-c:a", "pcm_s16le"]),
    "FLAC": (".flac", lambda crf, q: ["-vn", "-c:a", "flac"]),
    "M4A": (".m4a", lambda crf, q: ["-vn", "-c:a", "aac", "-b:a", "192k"]),
}
VIDEO_EXT = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg", ".3gp", ".ts")
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".oga", ".aac", ".opus", ".wma", ".aiff")
VID_IN = VIDEO_EXT + (".gif",)
AUD_IN = AUDIO_EXT


def ab(q):
    """Битрейт звука (кбит/с) для режима Аудио → Видео."""
    return int(64 + q * 1.6)


STILL = ["-c:v", "libx264", "-tune", "stillimage", "-crf", "30", "-preset", "medium", "-g", "20"]
A2V_FORMATS = {
    "MP4": (".mp4", lambda crf, q: STILL + ["-c:a", "aac", "-b:a", f"{ab(q)}k", "-movflags", "+faststart"]),
    "MKV": (".mkv", lambda crf, q: STILL + ["-c:a", "aac", "-b:a", f"{ab(q)}k"]),
    "MOV": (".mov", lambda crf, q: STILL + ["-c:a", "aac", "-b:a", f"{ab(q)}k"]),
    "WEBM": (".webm", lambda crf, q: ["-c:v", "libvpx-vp9", "-crf", "34", "-b:v", "0", "-g", "20",
                                      "-c:a", "libopus", "-b:a", f"{ab(q)}k"]),
    "AVI": (".avi", lambda crf, q: ["-c:v", "mpeg4", "-q:v", "4", "-g", "20",
                                    "-c:a", "libmp3lame", "-b:a", f"{ab(q)}k"]),
}
SIZES = {"1280×720": (1280, 720), "1920×1080": (1920, 1080),
         "1080×1080": (1080, 1080), "1080×1920": (1080, 1920)}


def media_bytes(kind, key, info, q):
    dur = info.get("dur") or 0
    if not dur:
        return 0
    if kind == "a2v":
        return dur * (ab(q) + 30) * 125
    if kind == "aud":
        kbps = {"MP3": MP3_KBPS[mp3_q(q)], "OGG": OGG_KBPS[ogg_q(q)], "M4A": 192,
                "WAV": 1411, "FLAC": 850}[key]
        return dur * kbps * 125
    w, h, fps = info.get("w"), info.get("h"), info.get("fps") or 30
    if not w:
        return 0
    if key == "GIF":
        return dur * min(fps, 15) * 480 * (480 * h / w) * 0.25
    crf = int(40 - q * 0.22)
    vbr = w * h * fps * 0.075 * 2 ** ((23 - crf) / 6)
    bits = {"WEBM": vbr * 0.75 + 96000, "AVI": vbr * 2.2 + 128000}.get(key, vbr + 160000)
    return dur * bits / 8


def make_media_estimator(kind):
    def est(files, key, q, ok):
        if not find_ffmpeg():
            return None
        total = 0
        for f in files:
            if not ok():
                return None
            total += media_bytes(kind, key, probe(f), q)
        return total or None
    return est


def convert_media(src, dst, key, quality, job, progress, *, formats):
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("ffmpeg не найден")
    crf = int(40 - quality * 0.22)
    args = [ff, "-y", "-nostdin", "-hide_banner", "-i", src] + formats[key][1](crf, quality) + [dst]
    run_ffmpeg(args, dst, job, progress)


def prepare_cover(path, dst):
    """Картинка -> PNG без прозрачности (ffmpeg не любит alpha/HEIC/WEBP)."""
    with Image.open(path) as im:
        im.load()
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (0, 0, 0))
        bg.paste(im, mask=im.split()[-1])
    bg.save(dst, "PNG")


def convert_a2v(src, dst, key, quality, job, progress, *, size=(1280, 720), cover=None):
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("ffmpeg не найден")
    width, height = size
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
          f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,format=yuv420p")
    with tempfile.TemporaryDirectory(prefix="converter_cover_") as folder:
        if cover and os.path.isfile(cover):
            image = os.path.join(folder, "cover.png")
            prepare_cover(cover, image)
            inp = ["-loop", "1", "-framerate", "2", "-i", image]
        else:
            inp = ["-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r=2"]
        args = ([ff, "-y", "-nostdin", "-hide_banner"] + inp + ["-i", src, "-map", "0:v:0", "-map", "1:a:0",
                "-vf", vf] + A2V_FORMATS[key][1](0, quality) + ["-shortest", dst])
        run_ffmpeg(args, dst, job, progress, dur=probe(src).get("dur") or None)
