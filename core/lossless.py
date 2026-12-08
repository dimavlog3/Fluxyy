import json
import shutil
import subprocess
from pathlib import Path

from .download import Stopped
from .ffmpeg import NOWIN, find_ffmpeg, run_ffmpeg


def inspect_output(args, job):
    if job.stop:
        raise Stopped()
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, creationflags=NOWIN) as proc:
        job.proc = proc
        try:
            if job.stop:
                job.cancel()
            data, error = proc.communicate()
        finally:
            job.proc = None
    if job.stop:
        raise Stopped()
    if proc.returncode:
        raise RuntimeError(error.decode("utf-8", "replace").strip() or "Не удалось проверить файл")
    return data


def stream_info(path, ffmpeg, job):
    sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
    ffprobe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("Для проверки без потерь нужен ffprobe из комплекта FFmpeg")
    return json.loads(inspect_output([ffprobe, "-v", "error", "-show_streams", "-of", "json", path], job))["streams"]


def compress_video(src, dst, key, quality, job, progress):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден")
    streams = stream_info(src, ffmpeg, job)
    if not any(s["codec_type"] == "video" and not s["disposition"]["attached_pic"] for s in streams):
        raise RuntimeError("В файле нет видеодорожки")
    args = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-xerror", "-noautorotate", "-i", src, "-map", "0",
            "-c", "copy", "-c:V", "ffv1", "-level:V", "3", "-pix_fmt:V", "+",
            "-fps_mode:V", "passthrough", dst]
    run_ffmpeg(args, dst, job, progress)


def compress_audio(src, dst, key, quality, job, progress):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден")
    streams = stream_info(src, ffmpeg, job)
    if len(streams) != 1 or streams[0]["codec_type"] != "audio":
        raise RuntimeError("WavPack требует одну аудиодорожку без обложки и дополнительных потоков")
    formats = {"u8", "u8p", "s16", "s16p", "s32", "s32p", "flt", "fltp"}
    if streams[0].get("sample_fmt") not in formats:
        raise RuntimeError("Точность исходных аудиоотсчётов не поддерживается WavPack")
    args = [ffmpeg, "-y", "-nostdin", "-hide_banner", "-xerror", "-i", src, "-map", "0:a",
            "-c:a", "wavpack", "-compression_level", "4", dst]
    run_ffmpeg(args, dst, job, lambda fraction: progress(.85 * fraction))
    if job.stop:
        raise Stopped()
    progress(.88)

    def fingerprint(path):
        return inspect_output([ffmpeg, "-v", "error", "-xerror", "-i", path, "-map", "0:a",
                               "-c:a", "pcm_f64le", "-f", "streamhash", "-"], job)

    target = stream_info(dst, ffmpeg, job)[0]
    properties = ("sample_rate", "channels", "channel_layout")
    if any(streams[0].get(k) and streams[0][k] != target.get(k) for k in properties) or fingerprint(src) != fingerprint(dst):
        raise RuntimeError("Аудио не прошло проверку на точное совпадение")
    progress(1)
