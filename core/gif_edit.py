import os
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import accumulate
from math import ceil, floor, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import ImageSequence

from .download import Stopped
from .ffmpeg import find_ffmpeg, run_ffmpeg
from .images import Image


DITHER_MODES = {
    "sierra2_4a": "Сьерра",
    "bayer": "Байер",
    "floyd_steinberg": "Флойд — Стейнберг",
    "none": "Без дизеринга",
}


@dataclass(frozen=True)
class GifInfo:
    width: int
    height: int
    loop: int
    size: int
    delays: tuple[int, ...]

    @property
    def frames(self):
        return len(self.delays)

    @cached_property
    def duration(self):
        return sum(self.delays) / 1000

    @property
    def fps(self):
        return self.frames / self.duration

    @cached_property
    def frame_starts(self):
        return tuple(value / 1000 for value in accumulate(self.delays[:-1], initial=0))

    def with_delays(self, delays):
        return replace(self, delays=tuple(delays))


@dataclass(frozen=True)
class GifOptions:
    start: float
    end: float
    fps: float | None
    speed: float = 1.0
    reverse: bool = False
    rotation: int = 0
    mirror: bool = False
    crop: tuple[int, int, int, int] | None = None  # x, y, width, height
    size: tuple[int, int] | None = None
    colors: int = 256
    dither: str = "sierra2_4a"
    loop: int = 0

    @property
    def duration(self):
        return (self.end - self.start) / self.speed

    def output_size(self, info):
        width, height = self.crop[2:] if self.crop else (info.width, info.height)
        if self.rotation in (90, 270):
            width, height = height, width
        return self.size or (width, height)

    def validate(self, info):
        if not (0 <= self.start < self.end <= info.duration):
            raise ValueError("Конец отрезка должен быть позже начала и попадать в длительность GIF.")
        if not ((self.fps is None or 0.002 <= self.fps <= 100) and self.speed > 0 and isfinite(self.speed)):
            raise ValueError("Укажите положительную скорость и частоту кадров от 0,002 до 100 FPS.")
        if self.crop:
            x, y, width, height = self.crop
            if not (x >= 0 and y >= 0 and width > 0 and height > 0
                    and x + width <= info.width and y + height <= info.height):
                raise ValueError("Область кадрирования выходит за границы исходного изображения.")
        if not all(1 <= side <= 65535 for side in self.output_size(info)):
            raise ValueError("Ширина и высота результата должны быть от 1 до 65535 пикселей.")
        if self.rotation not in (0, 90, 180, 270):
            raise ValueError("Неподдерживаемый угол поворота.")
        if not (4 <= self.colors <= 256 and self.dither in DITHER_MODES and -1 <= self.loop <= 65535):
            raise ValueError("Проверьте палитру, дизеринг и число повторов.")


def probe_gif(path):
    with Image.open(path) as image:
        if image.format != "GIF":
            raise ValueError("Выберите файл в формате GIF.")
        width, height = image.size
        loop = image.info.get("loop", -1)
        delays = tuple(frame.info.get("duration") or 100 for frame in ImageSequence.Iterator(image))
    return GifInfo(width, height, loop, Path(path).stat().st_size, delays)


def build_gif_args(src, dst, opts, info=None):
    info = info or probe_gif(src)
    opts.validate(info)
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден.")
    filters = []
    timing = ["-fps_mode", "passthrough", "-enc_time_base", "1:100"]
    final_delay = info.delays[-1] // 10
    # With native delays, save_gif has already applied all timing edits to the input.
    if opts.fps is not None:
        first = bisect_right(info.frame_starts, opts.start) - 1
        end = bisect_left(info.frame_starts, opts.end)
        frame_count = max(1, ceil(round(opts.duration * opts.fps, 9)))
        # Include the frame visible at the start and cover cuts inside a long frame.
        filters.extend([
            f"trim=start_frame={first}:end_frame={end}",
            "settb=1/1000000",
            f"setpts='max(0,(PTS-{opts.start:.6f}/TB)/{opts.speed:.8g})'",
            "tpad=stop_mode=clone:stop=-1",
            f"fps={opts.fps:.8g}:round=up",
            f"trim=end_frame={frame_count}",
        ])
        timing = []
        last_start = floor(100 * (frame_count - 1) / opts.fps + 0.5)
        final_delay = max(1, min(65535, round(100 * opts.duration) - last_start))
    if opts.crop:
        x, y, width, height = opts.crop
        filters.append(f"crop={width}:{height}:{x}:{y}:exact=1")
    filters.extend({0: (), 90: ("transpose=clock",), 180: ("hflip", "vflip"),
                    270: ("transpose=cclock",)}[opts.rotation])
    if opts.mirror:
        filters.append("hflip")
    if opts.size:
        width, height = opts.size
        filters.append(f"scale={width}:{height}:flags=lanczos")
    if opts.reverse:
        filters.append("reverse")
    filters.append(f"split[a][b];[a]palettegen=max_colors={opts.colors}[p];"
                   f"[b][p]paletteuse=dither={opts.dither}")
    return [
        ffmpeg, "-y", "-nostdin", "-hide_banner", "-nostats", "-progress", "pipe:1",
        "-filter_threads", "1",
        "-ignore_loop", "1", "-min_delay", "1",
        "-i", os.fspath(src),
        "-vf", ",".join(filters), "-an", *timing, "-loop", str(opts.loop),
        "-final_delay", str(final_delay), "-f", "gif", os.fspath(dst),
    ]


def output_frame_count(info, opts):
    if opts.fps is not None:
        return max(1, ceil(round(opts.duration * opts.fps, 9)))
    return bisect_left(info.frame_starts, opts.end) - bisect_right(info.frame_starts, opts.start) + 1


def estimate_gif_size(info, opts, *, sample_size=None):
    opts.validate(info)
    width, height = opts.output_size(info)
    frames = output_frame_count(info, opts)
    header, per_frame = 800, 24
    if sample_size is not None:
        sample = preview_options(info, opts)
        if sample == opts:
            return sample_size
        sample_width, sample_height = sample.output_size(info)
        sample_frames = output_frame_count(info, sample)
        payload = max(0, sample_size - header - per_frame * sample_frames)
        scaled_payload = payload * width * height / (sample_width * sample_height) * frames / sample_frames
        return round(header + per_frame * frames + scaled_payload)
    palette_factor = (opts.colors - 1).bit_length() / 8
    payload = max(0, info.size - header - per_frame * info.frames)
    scaled_payload = payload * width * height / (info.width * info.height) * frames / info.frames
    return round(header + per_frame * frames + scaled_payload * palette_factor)


def preview_options(info, opts):
    width, height = opts.output_size(info)
    scale = min(1.0, 360 / max(width, height))
    size = (max(1, round(width * scale)), max(1, round(height * scale))) if scale < 1 else opts.size
    start, end = opts.start, opts.end
    if opts.duration > 3:
        if opts.reverse:
            start = end - 3 * opts.speed
        else:
            end = start + 3 * opts.speed
    fps = None if opts.fps is None else min(opts.fps, 15)
    return replace(opts, start=start, end=end, size=size, fps=fps)


def render_gif_preview(src, info, opts, job, *, frame_order=None):
    """Render a reduced animation of the first few seconds of the result."""
    opts.validate(info)
    preview = preview_options(info, opts)
    with TemporaryDirectory(prefix="gif-preview-") as folder:
        target = Path(folder, "preview.gif")
        save_gif(src, target, info, preview, job, lambda _: None, frame_order=frame_order)
        return target.read_bytes()


def _write_frame_sequence(src, dst, info, opts, order, job, progress):
    """Write visible frames with the edited delays, including partial boundary frames."""
    bounds = (*info.frame_starts, info.duration)
    segments = [
        (index, (min(bounds[position + 1], opts.end) - max(bounds[position], opts.start)) / opts.speed)
        for position, index in enumerate(order)
        if bounds[position] < opts.end and bounds[position + 1] > opts.start
    ]
    if opts.reverse:
        segments.reverse()
    wanted = {index for index, _ in segments}
    frames = {}
    with Image.open(src) as image:
        for index, frame in enumerate(ImageSequence.Iterator(image)):
            if job.stop:
                raise Stopped()
            if index in wanted:
                rgba = frame.convert("RGBA")
                indexed = rgba.convert("RGB").quantize(colors=255)
                indexed.paste(255, mask=rgba.getchannel("A").point([255] * 128 + [0] * 128))
                indexed.info["transparency"] = 255
                frames[index] = indexed
                progress(0.15 * len(frames) / len(wanted))
                if len(frames) == len(wanted):
                    break
    delays = []
    elapsed = written = 0
    for _, seconds in segments:
        elapsed += seconds * 100
        delay = max(1, floor(round(elapsed, 9) + 0.5) - written)
        if delay > 65535:
            raise ValueError("После изменения скорости задержка кадра превышает предел GIF.")
        delays.append(delay * 10)
        written += delay
    ordered = [frames[index] for index, _ in segments]
    if job.stop:
        raise Stopped()
    ordered[0].save(dst, save_all=True, append_images=ordered[1:], duration=delays,
                    loop=0, disposal=2, transparency=255, optimize=False)


def save_gif(src, dst, info, opts, job, progress, *, frame_order=None):
    opts.validate(info)
    source, destination = Path(src), Path(dst)
    if source.resolve() == destination.resolve() or (destination.exists() and source.samefile(destination)):
        raise ValueError("Выберите другое имя для результата, чтобы сохранить исходный GIF.")
    with TemporaryDirectory(prefix=".gif-edit-", dir=destination.parent) as folder:
        pending = Path(folder, "output.gif")
        encode_progress = progress
        if frame_order is not None or opts.fps is None:
            prepared = Path(folder, "frames.gif")
            order = frame_order if frame_order is not None else range(info.frames)
            _write_frame_sequence(source, prepared, info, opts, order, job, progress)
            source, info = prepared, probe_gif(prepared)
            opts = replace(opts, start=0, end=info.duration, speed=1, reverse=False)
            encode_progress = lambda value: progress(0.15 + 0.85 * value)
        run_ffmpeg(build_gif_args(source, pending, opts, info), pending, job, encode_progress, dur=opts.duration)
        if job.stop:
            raise Stopped()
        with Image.open(pending) as result:
            result.load()
        if job.stop:
            raise Stopped()
        os.replace(pending, destination)
