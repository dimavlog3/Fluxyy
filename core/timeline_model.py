import io
import math
import os
import re
import subprocess
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from .images import Image


def preview_size(size):
    width, height = map(int, size.split("x"))
    factor = min(1, 640/max(width, height))
    return max(2, round(width*factor/2)*2), max(2, round(height*factor/2)*2)


def clip_art(ffmpeg, path, kind, source, length):
    args = [ffmpeg, "-v", "error", "-ss", str(source), "-t", str(length), "-i", path]
    if kind == "V":
        args += ["-map", "0:V:0", "-an", "-frames:v", "1", "-vf", "scale=72:24",
                 "-c:v", "png", "-f", "image2pipe", "pipe:1"]
    else:
        args += ["-filter_complex",
                 "[0:a:0]aresample=1000,showwavespic=s=1024x24:colors=0x94dfca:scale=sqrt[wave]",
                 "-map", "[wave]",
                 "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"]
    result = subprocess.run(args, capture_output=True, timeout=20,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return Image.open(io.BytesIO(result.stdout)).convert("RGBA") if not result.returncode else None


@dataclass(frozen=True)
class Clip:
    path: str
    kind: str
    lane: int
    start: float
    source: float
    length: float
    scale: float = 100
    x: int = 0
    y: int = 0
    volume: float = 100
    group_id: str | None = None
    still: bool = False
    media_duration: float = 0
    cover: bool = False
    opacity: float = 1
    fade_in: float = 0
    fade_out: float = 0
    speed: float = 1
    reverse: bool = False
    freeze: bool = False
    title: str = ""
    font: str = ""
    font_size: int = 64
    color: str = "white"
    crop: str = ""
    rotate: int = 0
    flip: str = ""
    gain_db: float = 0
    normalize: bool = False
    muted: bool = False
    effect_offset: float = 0
    effect_duration: float = 0
    keys: tuple = ()
    ken_burns: bool = False
    brightness: float = 0
    contrast: float = 1
    saturation: float = 1
    gamma: float = 1
    blur: float = 0
    sharpen: float = 0
    chroma: str = ""
    blur_background: bool = False
    align: str = "center"
    outline: int = 0
    shadow: int = 0
    text_box: bool = False
    title_motion: bool = False
    duck: bool = False
    vignette: bool = False
    stabilize: bool = False
    lut: str = ""
    transition: str = ""
    transition_duration: float = 0

    @property
    def end(self):
        return self.start + self.length


def preview_tail(clips, cursor):
    return [slice_clip(c, max(cursor, c.start)-c.start, c.end-max(cursor, c.start),
                       max(0, c.start-cursor)) for c in clips if c.end > cursor]


def slice_clip(c, offset, length, start):
    return replace(c, start=start, length=length,
                   source=c.source+(0 if c.freeze else offset*c.speed),
                   effect_offset=c.effect_offset+offset, effect_duration=c.effect_duration or c.length)


def filter_value(value):
    value = "".join("\\"+c if c in "\\':" else c for c in value)
    return "".join("\\"+c if c in "\\'[],;" else c for c in value)


def fades(c, audio=False):
    offset = c.effect_offset
    total = c.effect_duration or c.length
    filters = []
    for mode, start, duration in (("in", 0, c.fade_in),
                                  ("out", max(0, total-c.fade_out), c.fade_out)):
        if duration:
            filters.append(f"{'afade' if audio else 'fade'}=t={mode}:st={start:.6f}:d={duration:.6f}"
                           + ("" if audio else ":alpha=1"))
    if not filters:
        return []
    pts = "asetpts" if audio else "setpts"
    return [f"{pts}=PTS+{offset:.6f}/TB", *filters, f"{pts}=PTS-{offset:.6f}/TB"]


def animated(c, name, clock):
    points = sorted((t, v) for prop, t, v in c.keys if prop == name)
    if not points:
        return str(getattr(c, name))
    if points[0][0] > 0:
        points.insert(0, (0, getattr(c, name)))
    result = str(points[-1][1])
    for (a, v), (b, w) in reversed(list(zip(points, points[1:]))):
        result = f"if(lt({clock},{b}),{v}+({w-v})*clip(({clock}-{a})/{b-a},0,1),{result})"
    return result


def plan_inputs(clips, size, fps):
    sources = {}
    branches = defaultdict(list)
    segments = {}
    for i, clip in enumerate(clips):
        length = clip.length*clip.speed
        seek = max(0, clip.media_duration-clip.source-length) if clip.reverse else clip.source
        if clip.freeze:
            seek = max(0, clip.media_duration-clip.source-.05) if clip.reverse else clip.source
            length = max(.25, 2/int(fps))
        if clip.title or clip.still:
            seek, length = 0, clip.length
        key = ("title", "") if clip.title else ("still" if clip.still else "media", clip.path)
        first, end = sources.get(key, (seek, seek+length))
        sources[key] = min(first, seek), max(end, seek+length)
        branches[key, clip.kind].append(i)
        segments[i] = key, seek, length

    args, graph, filters = [], [], {}
    for index, (key, (first, end)) in enumerate(sources.items()):
        kind, path = key
        if kind == "title":
            args += ["-f", "lavfi", "-i", f"color=black@0:s={size}:r={fps}:d={end:.6f},format=rgba"]
        elif kind == "still":
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{end:.6f}", "-i", path]
        else:
            args += ["-ss", f"{first:.6f}", "-t", f"{end-first:.6f}", "-i", path]
        for track in ("V", "A"):
            members = branches.get((key, track), [])
            if not members:
                continue
            audio = track == "A"
            source = f"{index}:{'a' if audio else 'V'}:0"
            if len(members) > 1:
                outputs = "".join(f"[src{i}]" for i in members)
                graph.append(f"[{source}]{'asplit' if audio else 'split'}={len(members)}{outputs}")
            for i in members:
                _, seek, length = segments[i]
                trim, pts = ("atrim", "asetpts") if audio else ("trim", "setpts")
                label = f"src{i}" if len(members) > 1 else source
                filters[i] = (label, [f"{trim}=start={seek-first:.6f}:duration={length:.6f}",
                                      f"{pts}=PTS-STARTPTS"])
    return args, graph, filters


def render_args(clips, size, fps, preview=False, duration=None, stream=None,
                export_options=None):
    width, height = map(int, size.split("x"))
    if duration is None:
        duration = max(c.end for c in clips)
    gif = export_options and export_options["format"] == "GIF"
    if gif:
        clips = [c for c in clips if c.kind == "V"]
    if stream is not None:
        clips = [c for c in clips if c.kind == ("V" if stream == "video" else "A")]
    # Input numbering is independent of compositing order.
    inputs, branches, clip_filters = plan_inputs(clips, size, fps)
    args = ["-hide_banner", "-loglevel", "error", "-nostdin", "-y", *inputs]
    graph = [] if stream == "audio" else [f"color=black:s={size}:r={fps}:d={duration:.6f}[base]"]
    graph.extend(branches)
    base = "base"
    sounds = []
    voice = []
    for i, c in sorted(enumerate(clips), key=lambda item: item[1].lane):
        source, filters = clip_filters[i]
        if c.kind == "V":
            w = max(2, int(width*c.scale/200)*2)
            h = max(2, int(height*c.scale/200)*2)
            alpha_keys = any(k[0] == "opacity" for k in c.keys)
            opacity = animated(c, "opacity", f"(T+{c.effect_offset})")
            alpha_filter = f"geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='alpha(X,Y)*({opacity})'"
            if c.title:
                font = f":fontfile={filter_value(c.font)}" if c.font else ""
                x = {"left":"w*0.06", "center":"(w-tw)/2", "right":"w-tw-w*0.06"}.get(c.align, "(w-tw)/2")
                y = "(h-th)/2"
                if c.title_motion:
                    y += rf"+h*0.12*max(0\,1-(t+{c.effect_offset})/0.4)"
                filters.append(f"drawtext=text={filter_value(c.title)}:expansion=none:fontsize={c.font_size}:"
                               f"fontcolor={c.color}:x={x}:y={y}:borderw={c.outline}:shadowx={c.shadow}:"
                               f"shadowy={c.shadow}:box={int(c.text_box)}:boxcolor=black@0.65:boxborderw=12{font}")
            else:
                if c.crop:
                    filters.append(f"crop={c.crop}")
                if c.rotate in (90, 270):
                    filters.append(f"transpose={'clock' if c.rotate == 90 else 'cclock'}")
                elif c.rotate == 180:
                    filters.extend(("hflip", "vflip"))
                filters.extend(f"{axis}flip" for axis in c.flip)
                if c.reverse and not (c.freeze or c.still):
                    filters.append("reverse")
                if c.freeze and not c.still:
                    filters.extend(("trim=end_frame=1", f"tpad=stop_mode=clone:stop_duration={c.length:.6f}"))
                if not (c.still or c.freeze):
                    filters.append(f"setpts=(PTS-STARTPTS)/{c.speed}")
                if (c.brightness, c.contrast, c.saturation, c.gamma) != (0, 1, 1, 1):
                    filters.append(f"eq=brightness={c.brightness}:contrast={c.contrast}:"
                                   f"saturation={c.saturation}:gamma={c.gamma}")
                if c.blur:
                    filters.append(f"gblur=sigma={c.blur}")
                if c.sharpen:
                    filters.append(f"unsharp=5:5:{c.sharpen}")
                if c.stabilize and not c.still:
                    filters.append("deshake=edge=mirror")
                if c.lut:
                    filters.append(f"lut3d=file={filter_value(c.lut)}")
                if c.vignette:
                    filters.append("vignette=PI/4")
                if c.blur_background:
                    graph.append(f"[{source}]"+",".join(filters)+f",split=2[fg{i}][bg{i}]")
                    graph.append(f"[bg{i}]scale={width}:{height}:force_original_aspect_ratio=increase:"
                                 f"force_divisible_by=2,crop={width}:{height},gblur=sigma=28,"
                                 f"fps={fps},setsar=1,setpts=PTS-STARTPTS+{c.start:.6f}/TB[blur{i}]")
                    graph.append(f"[{base}][blur{i}]overlay=eof_action=pass:repeatlast=0:"
                                 f"enable='gte(t,{c.start})*lt(t,{c.end})'[bgbase{i}]")
                    base, source, filters = f"bgbase{i}", f"fg{i}", []
                if alpha_keys:
                    filters += ["format=yuva420p", alpha_filter]
                fit = "increase" if c.cover else "decrease"
                scale = animated(c, "scale", f"(t+{c.effect_offset})")
                if c.ken_burns and c.still:
                    scale = f"({scale})*(1+0.18*min(1,(t+{c.effect_offset})/{c.effect_duration or c.length}))"
                if (c.keys or c.ken_burns) and not c.cover:
                    filters.append(f"scale=w='max(2,trunc({width}*({scale})/200)*2)':"
                                   f"h='max(2,trunc({height}*({scale})/200)*2)':eval=frame:"
                                   f"force_original_aspect_ratio={fit}:force_divisible_by=2")
                else:
                    filters.append(f"scale={w}:{h}:force_original_aspect_ratio={fit}:force_divisible_by=2")
                if c.cover:
                    filters.append(f"crop={w}:{h}")
            filters += [f"fps={fps}", "setsar=1", "format=yuva420p"]
            if c.chroma and not c.title:
                filters.append(f"chromakey={c.chroma.replace('#','0x')}:0.20:0.08")
            if alpha_keys and c.title:
                filters.append(alpha_filter)
            elif not alpha_keys:
                filters.append(f"colorchannelmixer=aa={c.opacity}")
            if c.title or c.cover:
                # Scale the already cropped image or rendered title as a single layer.
                base_scale = 100 if c.title else c.scale
                scale = animated(c, "scale", f"(t+{c.effect_offset})")
                if any(k[0] == "scale" for k in c.keys) or c.title and c.scale != 100:
                    filters.append(f"scale=w='max(2,trunc(iw*({scale})/{2*base_scale})*2)':"
                                   f"h='max(2,trunc(ih*({scale})/{2*base_scale})*2)':eval=frame")
            filters += [
                        "setpts=PTS-STARTPTS", *fades(c)]
            if c.transition in ("black", "black_out") and c.transition_duration:
                d = c.transition_duration/2
                at = d if c.transition == "black" else max(0, (c.effect_duration or c.length)-d)
                filters += [f"setpts=PTS+{c.effect_offset}/TB",
                            f"fade=t={'in' if c.transition == 'black' else 'out'}:st={at}:d={d}",
                            f"setpts=PTS-{c.effect_offset}/TB"]
            filters.append(f"setpts=PTS+{c.start:.6f}/TB")
            graph.append(f"[{source}]" + ",".join(filters) + f"[v{i}]")
            clock = f"(t-{c.start}+{c.effect_offset})"
            x, y = animated(c, "x", clock), animated(c, "y", clock)
            if c.transition == "slide" and c.transition_duration:
                x += f"+W*clip(1-{clock}/{c.transition_duration},0,1)"
            graph.append(f"[{base}][v{i}]overlay=x='(W-w)/2+({x})':y='(H-h)/2+({y})':"
                         f"eof_action=pass:repeatlast=0:enable='gte(t,{c.start:.6f})*lt(t,{c.end:.6f})'[b{i}]")
            base = f"b{i}"
        else:
            if c.reverse:
                filters.append("areverse")
            if c.speed != 1:
                filters += [f"atempo={math.sqrt(c.speed)}"]*2
            if c.normalize and not c.muted:
                filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
            gain = "0" if c.muted else f"({animated(c, 'volume', f'(t+{c.effect_offset})')})/100*{10**(c.gain_db/20)}"
            filters += ["aresample=48000", "aformat=channel_layouts=stereo", "asetpts=PTS-STARTPTS",
                        *fades(c, audio=True), f"volume='{gain}':eval=frame", f"adelay={round(c.start*48000)}S:all=1"]
            graph.append(f"[{source}]" + ",".join(filters) + f"[a{i}]")
            (voice if c.duck else sounds).append(f"[a{i}]")
    if voice and sounds:
        graph.append("".join(voice)+f"amix=inputs={len(voice)}:normalize=0,apad=whole_dur={duration},asplit=2[voice][side]")
        graph.append("".join(sounds)+f"amix=inputs={len(sounds)}:normalize=0,apad=whole_dur={duration}[bed]")
        graph.append("[bed][side]sidechaincompress=threshold=0.035:ratio=8:attack=20:release=350[ducked]")
        sounds = ["[ducked]", "[voice]"]
    else:
        sounds += voice
    if sounds:
        pad = f",apad=whole_dur={duration:.6f}" if stream == "audio" or export_options else ""
        graph.append("".join(sounds) + f"amix=inputs={len(sounds)}:normalize=0,alimiter=latency=1{pad}[audio]")
    elif export_options and not gif:
        graph.append(f"anullsrc=r=48000:cl=stereo:d={duration:.6f}[audio]")
    if preview and stream != "audio":
        pw, ph = preview_size(size)
        graph.append(f"[{base}]scale={pw}:{ph},setsar=1[preview]")
        base = "preview"
    if stream == "video":
        return args + ["-filter_complex", ";".join(graph), "-map", f"[{base}]",
                       "-an", "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "pipe:1"]
    if stream == "audio":
        if export_options:
            codec = ["-c:a", "pcm_s16le"] if export_options["format"] == "WAV" else [
                "-c:a", "libmp3lame", "-b:a", f"{export_options['audio_rate']}k"]
            return args + ["-filter_complex", ";".join(graph), "-map", "[audio]", *codec,
                           "-t", f"{duration:.6f}"]
        return args + ["-filter_complex", ";".join(graph), "-map", "[audio]",
                       "-ac", "2", "-ar", "48000", "-f", "s16le", "pipe:1"]
    if gif:
        graph.append(f"[{base}]fps=15,scale=w='min(iw,640)':h=-2:flags=lanczos,split[g1][g2];"
                     "[g1]palettegen[p];[g2][p]paletteuse[gif]")
        return args+["-filter_complex", ";".join(graph), "-map", "[gif]", "-loop", "0", "-t", str(duration)]
    args += ["-filter_complex", ";".join(graph), "-map", f"[{base}]"]
    if export_options:
        return args + ["-map", "[audio]", *video_encoder_args(export_options),
                       "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", f"{export_options['audio_rate']}k",
                       "-t", f"{duration:.6f}", "-movflags", "+faststart"]
    if sounds:
        args += ["-map", "[audio]", "-c:a", "aac"]
    return args + ["-c:v", "libx264", "-preset", "ultrafast" if preview else "veryfast",
                   *(["-crf", "30"] if preview else []), "-pix_fmt", "yuv420p",
                   "-t", f"{duration:.6f}", "-movflags", "+faststart"]


EXPORT_PRESETS = {
    "YouTube 1080p": ("1920x1080", "30", "CRF", "18", "8000", "medium", "192"),
    "TikTok 9:16": ("1080x1920", "30", "CRF", "20", "6000", "fast", "160"),
    "Telegram": ("1280x720", "30", "Битрейт", "23", "2500", "fast", "128"),
}
ENCODERS = {"ПО · H.264": "libx264", "NVIDIA · NVENC": "h264_nvenc",
            "Intel · QSV": "h264_qsv", "AMD · AMF": "h264_amf"}


def video_encoder_args(options):
    codec = ENCODERS[options["encoder"]]
    speed = ("fast", "medium", "slow").index(options["preset"])
    args = ["-c:v", codec]
    if codec == "h264_amf":
        args += ["-quality", ("speed", "balanced", "quality")[speed]]
        if options["mode"] == "CRF":
            q = str(options["quality"])
            return args + ["-rc", "cqp", "-qp_i", q, "-qp_p", q, "-qp_b", q]
    elif codec == "h264_nvenc":
        args += ["-preset", ("p2", "p4", "p6")[speed]]
        if options["mode"] == "CRF":
            return args + ["-rc", "vbr", "-cq", str(options["quality"]), "-b:v", "0"]
    else:
        args += ["-preset", options["preset"]]
        if options["mode"] == "CRF":
            key = "-crf" if codec == "libx264" else "-global_quality"
            return args + [key, str(options["quality"])]
    return args + ["-b:v", f"{options['bitrate']}k"]


def export_range(clips, start, end):
    return [slice_clip(c, max(start, c.start)-c.start, min(end, c.end)-max(start, c.start),
                       max(0, c.start-start)) for c in clips if c.end > start and c.start < end]


def splice_clip(clip, start, end, shift=0, right_group=None):
    """Keep the portions outside the replaced interval."""
    pieces = []
    if clip.start < start:
        pieces.append(slice_clip(clip, 0, min(clip.end, start)-clip.start, clip.start))
    if clip.end > end:
        right = max(clip.start, end)
        pieces.append(replace(slice_clip(clip, right-clip.start, clip.end-right, right+shift),
                              group_id=right_group))
    return pieces


class EditError(ValueError):
    """A timeline operation rejected by the editing rules."""


class Project:
    """Timeline data and editing operations shared by desktop interfaces."""

    def __init__(self):
        self.media = {}
        self.clips = []
        self.markers = []
        self.in_point = self.out_point = None
        self.extra_tracks = set()
        self.collapsed_tracks = set()
        self.track_flags = {}
        self._undo_stack = []
        self._redo_stack = []

    def add_media(self, path, info):
        self.media[path] = info

    def remove_media(self, paths):
        if any(c.path in paths for c in self.clips):
            raise EditError("Сначала убери с таймлайна клипы из выбранных файлов.")
        for path in paths:
            del self.media[path]
        for history in (self._undo_stack, self._redo_stack):
            history[:] = [snapshot for snapshot in history if not any(c.path in paths for c in snapshot)]

    def relink_media(self, old, path, info):
        if path in self.media:
            raise EditError("Этот файл уже добавлен в проект.")
        previous = self.media[old]
        if (info.get("dur", 0)+.001 < previous["dur"] or any(
                previous.get(key) and not info.get(key) for key in ("audio", "video", "still"))):
            raise EditError("У файла должны быть те же дорожки и достаточная длительность.")
        self.media = {path if name == old else name: info if name == old else item
                      for name, item in self.media.items()}
        for clips in [self.clips, *self._undo_stack, *self._redo_stack]:
            clips[:] = [replace(c, path=path, media_duration=info["dur"]) if c.path == old else c for c in clips]

    def track_locked(self, track):
        return "L" in self.track_flags.get(track, ())

    def require_editable(self, indices):
        if any(self.track_locked((self.clips[i].kind, self.clips[i].lane)) for i in indices):
            raise EditError("В выборе есть заблокированная дорожка.")

    def commit(self, before):
        """Record a clip edit. Track options and markers retain their own state."""
        if before == self.clips:
            return False
        self._undo_stack.append(before.copy())
        del self._undo_stack[:-100]
        self._redo_stack.clear()
        return True

    def undo(self):
        return self._restore_history(self._undo_stack, self._redo_stack)

    def redo(self):
        return self._restore_history(self._redo_stack, self._undo_stack)

    def _restore_history(self, source, destination):
        if not source:
            return False
        destination.append(self.clips)
        self.clips = source.pop()
        return True

    def restore_clips(self, snapshot):
        """Discard an uncommitted interactive edit."""
        self.clips = snapshot

    def add_track(self, kind):
        number = max((i for k, i in self.lanes(kind)), default=0)+1
        self.extra_tracks.add((kind, number))
        return kind, number

    def lanes(self, kind):
        used = {c.lane for c in self.clips if c.kind == kind} | {
            lane for k, lane in self.track_flags.keys() | self.extra_tracks if k == kind} | {1}
        return [(kind, lane) for lane in sorted(used, reverse=(kind == "V"))]

    def toggle_collapsed(self, track):
        if track in self.collapsed_tracks:
            self.collapsed_tracks.remove(track)
        else:
            self.collapsed_tracks.add(track)

    def track_members(self, track):
        return {i for i, c in enumerate(self.clips) if (c.kind, c.lane) == track}

    def deletable_track(self, track):
        if self.track_locked(track):
            raise EditError("Дорожка заблокирована.")
        return self.track_members(track)

    def delete_track(self, track):
        members = self.deletable_track(track)
        before = self.clips.copy()
        groups = {before[i].group_id for i in members}
        self.clips = [replace(c, group_id=None) if c.group_id and c.group_id in groups else c
                      for i, c in enumerate(before) if i not in members]
        self.extra_tracks.discard(track)
        self.collapsed_tracks.discard(track)
        self.track_flags.pop(track, None)
        return self.commit(before)

    def toggle_track(self, track, flag, enabled):
        flags = self.track_flags.setdefault(track, set())
        (flags.add if enabled else flags.discard)(flag)
        if not flags:
            del self.track_flags[track]

    def add_title(self, cursor, font=""):
        lane = max((c.lane for c in self.clips if c.kind == "V"), default=0)+1
        before = self.clips.copy()
        self.clips.append(Clip("", "V", lane, cursor, 0, 5, title="Титр", font=font))
        self.commit(before)
        return len(self.clips)-1

    def add_subtitles(self, raw, height, font=""):
        def seconds(text):
            hour, minute, tail = text.replace(",", ".").split(":")
            return int(hour)*3600+int(minute)*60+float(tail)

        lane = max((c.lane for c in self.clips if c.kind == "V"), default=0)+1
        clips = []
        timecode = r"\d+:\d\d:\d\d[,.]\d{3}"
        for block in re.split(r"\n\s*\n", raw.strip()):
            match = re.search(rf"({timecode})\s*-->\s*({timecode})[^\n]*\n([\s\S]+)", block)
            if not match:
                continue
            start, end = map(seconds, match.groups()[:2])
            title = match[3].strip()
            if end > start and title:
                clips.append(Clip("", "V", lane, start, 0, end-start, y=round(height*.36), title=title,
                                  outline=3, font_size=max(20, round(height*.045)), font=font))
        if not clips:
            raise EditError("В SRT не найдено реплик с таймкодами.")
        return self.place_clips(clips)

    def detach_audio(self, index):
        self.require_editable([index])
        clip = self.clips[index]
        if clip.kind != "V" or not self.media.get(clip.path, {}).get("audio"):
            raise EditError("У клипа нет исходной аудиодорожки.")
        if len(self.members(index, self.clips)) > 1:
            self.ungroup(index)
            return None
        return self.place_clips([replace(clip, kind="A", freeze=False, group_id=None)])

    def set_clip(self, index, clip, **changes):
        """Update a drag preview; the caller commits its starting snapshot on release."""
        self.clips[index] = replace(clip, **changes)

    def duplicate_for_drag(self, selected):
        before = self.clips.copy()
        copies = self.copied_at([self.clips[i] for i in selected],
                                min(self.clips[i].start for i in selected))
        self.clips.extend(copies)
        return before

    def members(self, index, clips):
        group = clips[index].group_id
        return [i for i, c in enumerate(clips) if i == index or (group and c.group_id == group)]

    def copied_at(self, clips, start):
        first = min(c.start for c in clips)
        groups = {}
        return [replace(c, start=start+c.start-first,
                        group_id=groups.setdefault(c.group_id, uuid4().hex) if c.group_id else None)
                for c in clips]

    def duration(self):
        return max((c.end for c in self.clips), default=0)

    def edit_range(self):
        duration = self.duration()
        start = min(self.in_point or 0, duration)
        end = min(duration if self.out_point is None else self.out_point, duration)
        return (start, end) if end > start else (0, duration)

    def left_room(self, clip):
        return math.inf if clip.title or clip.still or clip.freeze else clip.source/clip.speed

    def right_room(self, clip):
        if clip.title or clip.still or clip.freeze:
            return math.inf
        duration = clip.media_duration or self.media[clip.path]["dur"]
        return max(0, (duration-clip.source)/clip.speed-clip.length)

    def audible_tracks(self):
        tracks = {(c.kind, c.lane) for c in self.clips}
        solo = {track for track, flags in self.track_flags.items() if "S" in flags}
        return {track for track in tracks if "M" not in self.track_flags.get(track, ())
                and (not any(k == track[0] for k, _ in solo) or track in solo)}

    def output_clips(self, crossfade=False):
        tracks = self.audible_tracks()
        clips = [c for c in self.clips if (c.kind, c.lane) in tracks]
        if not crossfade and not any(c.transition for c in clips):
            return clips
        clips.sort(key=lambda c: (c.kind, c.lane, c.start))
        previous = {}
        for i, current in enumerate(clips):
            track = current.kind, current.lane
            j = previous.get(track)
            if j is not None:
                earlier = clips[j]
                overlap = min(earlier.end, current.end)-current.start
                if current.kind == "V" and current.transition and overlap > 0:
                    offset = current.effect_offset
                    clips[i] = replace(current, transition_duration=overlap+offset,
                                       fade_in=overlap+offset if current.transition == "dissolve" else current.fade_in)
                    if current.transition == "black":
                        cut = current.start+overlap/2
                        clips[i] = slice_clip(clips[i], overlap/2, current.end-cut, cut)
                        clips[j] = replace(slice_clip(earlier, 0, cut-earlier.start, earlier.start),
                                           fade_out=0, transition="black_out",
                                           transition_duration=overlap)
                    if current.end >= earlier.end:
                        previous[track] = i
                    continue
                if crossfade and overlap > 0 and not (current.effect_offset or earlier.effect_offset):
                    clips[i] = replace(current, fade_in=max(current.fade_in, overlap),
                                       fade_out=max(current.fade_out, overlap/2)
                                       if earlier.end > current.end else current.fade_out)
                    if current.kind == "A" and earlier.end <= current.end:
                        clips[j] = replace(earlier, fade_out=max(earlier.fade_out, overlap))
            if j is None or current.end >= clips[j].end:
                previous[track] = i
        return clips

    def source_clips(self, selection, mode, lane, start, source_ranges):
        sources = [(path, info) for path, info in self.media.items() if path in selection]
        kinds_by_path = {path: [k for k in mode if info.get("video" if k == "V" else "audio")]
                         for path, info in sources}
        active_kinds = {kind for kinds in kinds_by_path.values() for kind in kinds}
        if not active_kinds:
            raise EditError("В выбранных файлах нет дорожек этого типа.")
        if any("L" in self.track_flags.get((kind, lane), ()) for kind in active_kinds):
            raise EditError("Дорожка заблокирована.")
        if start is None:
            start = max(
                (c.end for c in self.clips if c.kind in active_kinds and c.lane == lane), default=0)
        additions = []
        for path, info in sources:
            kinds = kinds_by_path[path]
            if not kinds:
                continue
            first, last = source_ranges.get(path, (0, info["dur"]))
            group = uuid4().hex if len(kinds) == 2 else None
            for kind in kinds:
                additions.append(Clip(path, kind, lane, start, first, last-first, group_id=group,
                                      still=info.get("still", False), media_duration=info["dur"]))
            start += last-first
        return additions

    def place_clips(self, additions, mode="overlay", ripple=False):
        if not additions:
            return
        before = self.clips.copy()
        if any("L" in self.track_flags.get((c.kind, c.lane), ()) for c in additions):
            raise EditError("Дорожка заблокирована.")
        start, end = min(c.start for c in additions), max(c.end for c in additions)
        targets = {(c.kind, c.lane) for c in additions}
        affected = {i for i, c in enumerate(before) if c.end > start and
                    (mode == "insert" and (ripple or (c.kind, c.lane) in targets)
                     or mode == "overwrite" and c.start < end and (c.kind, c.lane) in targets)}
        if mode == "overwrite":
            affected = {j for i in affected for j in self.members(i, before)}
            affected = {i for i in affected if before[i].start < end and before[i].end > start}
        elif mode == "insert":
            affected = {j for i in affected for j in self.members(i, before)}
        self.require_editable(affected)
        right_groups = {}
        kept = []
        for i, c in enumerate(before):
            if i not in affected:
                kept.append(c)
            elif mode == "insert" and c.start >= start:
                kept.append(replace(c, start=c.start+end-start,
                                   group_id=right_groups.setdefault(c.group_id, uuid4().hex) if c.group_id else None))
            else:
                group = right_groups.setdefault(c.group_id, uuid4().hex) if c.group_id else None
                kept.extend(splice_clip(c, start, start if mode == "insert" else end,
                                        end-start if mode == "insert" else 0, group))
        self.clips = kept+additions
        self.commit(before)
        return range(len(kept), len(self.clips))

    def trim_at_cursor(self, left, cursor, selection=(), ripple=False):
        selected = selection or {i for i, c in enumerate(self.clips) if c.start < cursor < c.end}
        affected = {i for i in selected if self.clips[i].start < cursor < self.clips[i].end}
        if not affected:
            return False
        self.require_editable(affected)
        before = self.clips.copy()
        discarded = [(before[i].start, cursor) if left else (cursor, before[i].end)
                     for i in affected]
        trimmed = [slice_clip(c, cursor-c.start, c.end-cursor, cursor)
                      if i in affected and left else slice_clip(c, 0, cursor-c.start, c.start)
                      if i in affected else c for i, c in enumerate(before)]
        if ripple:
            start, end = min(a for a, _ in discarded), max(b for _, b in discarded)
            trimmed = self.shifted_clips(trimmed, start, end)
        self.clips = trimmed
        return self.commit(before)

    def shifted_clips(self, clips, left, right, require_empty=False):
        if require_empty and any(c.start < right and c.end > left for c in clips):
            raise EditError("Поставь курсор в общий промежуток между клипами.")
        moving = {i for i, c in enumerate(clips) if c.start >= right-1e-6}
        if any("L" in self.track_flags.get((clips[i].kind, clips[i].lane), ()) for i in moving):
            raise EditError("Сдвиг затрагивает заблокированную дорожку.")
        if any(c.group_id and any(j not in moving for j in self.members(i, clips))
               for i, c in enumerate(clips) if i in moving):
            raise EditError("Сдвиг разделил бы связанные клипы.")
        return [replace(c, start=max(0, c.start-(right-left))) if i in moving else c
                      for i, c in enumerate(clips)]

    def close_gap(self, cursor):
        left = max((c.end for c in self.clips if c.end <= cursor), default=0)
        right = min((c.start for c in self.clips if c.start > cursor), default=left)
        before = self.clips.copy()
        if right > left:
            self.clips = self.shifted_clips(before, left, right, require_empty=True)
            self.commit(before)
            return left

    def remove(self, members, ripple=False):
        if not members:
            return False
        self.require_editable(members)
        before = self.clips.copy()
        kept = [c for i, c in enumerate(before) if i not in members]
        if ripple:
            start = min(before[i].start for i in members)
            end = max(before[i].end for i in members)
            kept = self.shifted_clips(kept, start, end)
        self.clips = kept
        return self.commit(before)

    def split(self, cursor, index=None, all_tracks=False):
        if index is None and not all_tracks:
            return None
        before = self.clips.copy()
        indices = range(len(before)) if all_tracks else self.members(index, before)
        cuts = {i for i in indices if 0.000001 < cursor-before[i].start < before[i].length-0.000001}
        if not cuts:
            raise EditError("Поставь курсор внутри клипа.")
        self.require_editable(cuts)
        right_groups = {}
        self.clips = []
        selected = None
        for i, c in enumerate(before):
            if i not in cuts:
                self.clips.append(c)
                continue
            delta = cursor-c.start
            group = right_groups.setdefault(c.group_id, uuid4().hex) if c.group_id else None
            self.clips.append(slice_clip(c, 0, delta, c.start))
            if i == index:
                selected = len(self.clips)
            self.clips.append(replace(slice_clip(c, delta, c.length-delta, cursor), group_id=group))
        self.commit(before)
        return selected

    def ungroup(self, index):
        if index is None:
            return
        before = self.clips.copy()
        members = self.members(index, before)
        self.require_editable(members)
        for i in members:
            self.clips[i] = replace(before[i], group_id=None)
        return self.commit(before)

    def set_edit_point(self, which, cursor):
        if which not in ("in", "out"):
            raise ValueError("Ожидалась точка In или Out.")
        setattr(self, which+"_point", cursor)
        if self.in_point is not None and self.out_point is not None and self.out_point <= self.in_point:
            setattr(self, ("out" if which == "in" else "in")+"_point", None)

    def clear_edit_points(self):
        self.in_point = self.out_point = None

    def toggle_marker(self, cursor, fps):
        near = next((m for m in self.markers if abs(m-cursor) < .5/fps), None)
        if near is None:
            self.markers.append(cursor)
        else:
            self.markers.remove(near)

    def drag_clips(self, index, mode, before, members, delta, fps, target=None):
        clip = before[index]
        if mode in ("fade_in", "fade_out"):
            for i in members:
                c = before[i]
                value = min(c.length, max(0, getattr(c, mode)+(delta if mode == "fade_in" else -delta)))
                self.clips[i] = replace(c, **{mode: value}, effect_offset=0, effect_duration=0)
            return delta
        minimum = min(1/fps, *(before[i].length for i in members))
        lane_delta = 0
        if mode == "move":
            delta = max(delta, -min(before[i].start for i in members))
            if target and target[0] == clip.kind:
                lane_delta = max(target[1]-clip.lane, 1-min(before[i].lane for i in members))
                if any("L" in self.track_flags.get((before[i].kind, before[i].lane+lane_delta), ())
                       for i in members):
                    lane_delta = 0
        elif mode == "left":
            delta = max(delta, -min(min(self.left_room(before[i]), before[i].start) for i in members))
            delta = min(delta, min(before[i].length-minimum for i in members))
        else:
            delta = max(delta, max(minimum-before[i].length for i in members))
            delta = min(delta, min(self.right_room(before[i]) for i in members))
        for i in members:
            c = before[i]
            if mode == "move":
                self.clips[i] = replace(c, start=c.start+delta, lane=c.lane+lane_delta)
            elif mode == "left":
                self.clips[i] = replace(c, start=c.start+delta,
                                        source=c.source+(0 if c.freeze or c.still or c.title else delta*c.speed),
                                        length=c.length-delta, effect_offset=0, effect_duration=0)
            else:
                self.clips[i] = replace(c, length=c.length+delta, effect_offset=0, effect_duration=0)
        return delta

    def change_effect(self, index, name, value, selection, cursor):
        if index is None:
            return
        if name in ("volume", "gain_db", "normalize", "muted", "duck"):
            index = next((i for i in self.members(index, self.clips) if self.clips[i].kind == "A"), index)
        self.require_editable([index])
        original = self.clips[index]
        try:
            if name in ("x", "y", "font_size", "lane", "outline", "shadow"):
                value = int(value)
            if name in ("start", "length"):
                value = float(str(value).replace(",", "."))
                if not math.isfinite(value) or value < 0 or (name == "length" and value == 0):
                    raise ValueError
            if name in ("outline", "shadow") and not 0 <= value <= 40:
                raise ValueError
            if (name == "title" and not value.strip()) or (name == "font_size" and not 1 <= value <= 500):
                raise ValueError
        except ValueError:
            raise EditError("Проверь значение в инспекторе.")
        is_audio = name in ("volume", "gain_db", "normalize", "muted", "duck")
        wanted = "A" if is_audio else original.kind
        selected = selection | {index}
        targets = {i for i in selected if self.clips[i].kind == wanted and
                   (not original.title or self.clips[i].title)}
        if name not in ("start", "length", "speed", "reverse", "freeze"):
            self.require_editable(targets)
            before = self.clips.copy()
            for i in targets:
                c = before[i]
                changes = {name: value}
                if name in ("fade_in", "fade_out"):
                    changes.update(effect_duration=0, effect_offset=0)
                if name in ("x", "y", "scale", "opacity", "volume"):
                    at = round(cursor-c.start+c.effect_offset, 6)
                    if any(p == name and abs(t-at) < 1e-5 for p,t,_ in c.keys):
                        changes["keys"] = tuple((p,t,value if p == name and abs(t-at) < 1e-5 else v)
                                                for p,t,v in c.keys)
                self.clips[i] = replace(c, **changes)
            return self.commit(before)
        if getattr(original, name) == value:
            return
        edited = replace(original, **{name: value})
        before = self.clips.copy()
        if name == "start" and original.group_id:
            members = self.members(index, before)
            delta = edited.start-original.start
            self.require_editable(members) or any(before[i].start+delta < 0 for i in members)
            for i in members:
                self.clips[i] = replace(before[i], start=before[i].start+delta)
        elif (edited.speed, edited.reverse, edited.freeze) != (original.speed, original.reverse, original.freeze):
            members = self.members(index, before)
            self.require_editable(members)
            for i in members:
                c = edited if i == index else before[i]
                initial = before[i]
                duration = c.media_duration or self.media[c.path]["dur"]
                reverse = edited.reverse
                source_length = min(initial.length*initial.speed, duration-initial.source)
                source = initial.source if reverse == initial.reverse else max(0, duration-initial.source-source_length)
                frozen = edited.freeze if c.kind == "V" else False
                length = initial.length if frozen or c.still else source_length/edited.speed
                if c.kind == "A" and edited.freeze:
                    length = min(initial.length, length)
                self.clips[i] = replace(c, speed=edited.speed, reverse=reverse, freeze=frozen,
                                        source=source, length=length, media_duration=duration,
                                        effect_offset=0, effect_duration=0)
        else:
            self.clips[index] = edited
        return self.commit(before)

    def set_key(self, index, cursor, remove=False):
        self.require_editable([index])
        clip = self.clips[index]
        if not clip.start <= cursor < clip.end:
            raise EditError("Поставь курсор на выбранный клип.")
        props = ("volume",) if clip.kind == "A" else ("x", "y", "scale", "opacity")
        at = round(cursor-clip.start+clip.effect_offset, 6)
        before = self.clips.copy()
        keys = tuple(k for k in clip.keys if abs(k[1]-at) >= 1e-5)
        if not remove:
            keys += tuple((p, at, getattr(clip, p)) for p in props)
        self.clips[index] = replace(clip, keys=keys)
        return self.commit(before)

    @classmethod
    def from_data(cls, data, base):
        base = Path(base)
        if data["version"] != 1:
            raise ValueError("Неподдерживаемая версия проекта.")
        def absolute(name):
            return str((base / name).resolve()) if name else name
        media = {absolute(name): info for name, info in data["media"].items()}
        montage = data.get("montage", {})
        markers = [float(value) for value in montage.get("markers", [])]
        points = [None if montage.get(key) is None else float(montage[key]) for key in ("in", "out")]
        if any(not math.isfinite(value) or value < 0 for value in markers+[
                point for point in points if point is not None]):
            raise ValueError("Некорректные метки проекта.")
        extra, collapsed = ({(kind, int(lane)) for kind, lane in montage.get(key, [])
                             if kind in ("V", "A") and int(lane) >= 1}
                            for key in ("extra_tracks", "collapsed"))
        tracks = {(kind, int(lane)): set(flags) & set("MSL")
                  for kind, lane, flags in data.get("tracks", [])}
        clips = [replace(c, path=absolute(c.path), font=absolute(c.font), lut=absolute(c.lut))
                 for c in (Clip(**{**item, "keys": tuple(tuple(k) for k in item.get("keys", []))}) for item in data["clips"])]
        for name, info in media.items():
            if not isinstance(info["dur"], (float, int)) or not math.isfinite(info["dur"]) or info["dur"] <= 0:
                raise ValueError(f"Некорректная длительность файла {name}.")
        for c in clips:
            if ((c.path not in media and not c.title) or c.kind not in ("V", "A") or
                    not isinstance(c.lane, int) or c.lane < 1 or
                    not all(map(math.isfinite, (c.start, c.source, c.length, c.scale, c.x, c.y, c.volume))) or
                    min(c.start, c.source) < 0 or c.length <= 0):
                raise ValueError("Некорректный клип в проекте.")
        project = cls()
        project.media, project.clips = media, clips
        project.track_flags = tracks
        project.markers = markers
        project.in_point, project.out_point = points
        project.extra_tracks, project.collapsed_tracks = extra, collapsed
        return project

    def to_data(self):
        return {
            "version": 1,
            "media": {path: info.copy() for path, info in self.media.items()},
            "clips": [asdict(c) for c in self.clips],
            "tracks": [[kind, lane, "".join(sorted(flags))]
                       for (kind, lane), flags in self.track_flags.items()],
            "montage": {
                "markers": self.markers.copy(),
                "in": self.in_point,
                "out": self.out_point,
                "extra_tracks": sorted(self.extra_tracks),
                "collapsed": sorted(self.collapsed_tracks),
            },
        }
