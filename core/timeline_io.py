import json
import math
import os
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

from .ffmpeg import find_ffmpeg, run_ffmpeg
from .timeline_model import Project, export_range, render_args


def default_title_font():
    font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf"
    return str(font) if font.is_file() else ""


def renderable_clips(clips):
    font = default_title_font()
    return [replace(clip, font=font) if font and clip.title and not clip.font else clip for clip in clips]


def read_project(path):
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    project = Project.from_data(data, path.resolve().parent)
    size, fps, cursor = data["size"], str(data["fps"]), float(data["cursor"])
    width, height = map(int, size.split("x"))
    if min(width, height, int(fps)) < 1 or not math.isfinite(cursor):
        raise ValueError("Некорректные настройки проекта.")
    return project, size, fps, cursor, data


def write_project(path, project, size, fps, cursor, *, crossfade=False, autosave=False, project_path=None,
                  track_height=None):
    path = Path(path)
    data = project.to_data()
    data.update(size=size, fps=str(fps), cursor=cursor)
    data["montage"].update(crossfade=crossfade)
    if track_height is not None:
        data["montage"]["height"] = track_height
    if autosave:
        data["project_path"] = str(project_path) if project_path else None
    else:
        base = path.resolve().parent

        def relative(name):
            if not name:
                return name
            try:
                return os.path.relpath(name, base)
            except ValueError:
                return os.path.abspath(name)

        data["media"] = {relative(name): info for name, info in data["media"].items()}
        for clip in data["clips"]:
            for key in ("path", "font", "lut"):
                clip[key] = relative(clip[key])
    write_json(path, data)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def collect_project(directory, snapshot):
    assets = list(dict.fromkeys([*snapshot["media"], *(
        name for clip in snapshot["clips"] for name in (clip["font"], clip["lut"]) if name)]))
    for asset in assets:
        if not Path(asset).is_file():
            raise FileNotFoundError(f"Сначала перепривяжите файл: {asset}")
    folder = Path(tempfile.mkdtemp(prefix="Монтаж-", dir=directory))
    media = folder / "Медиа"
    media.mkdir()
    mapping = {}
    for index, asset in enumerate(assets, start=1):
        destination = media / f"{index:03d}-{Path(asset).name}"
        shutil.copy2(asset, destination)
        mapping[asset] = str(destination.relative_to(folder))
    data = {**snapshot, "media": {mapping[name]: info for name, info in snapshot["media"].items()}}
    data["clips"] = [{**clip, **{key: mapping.get(clip[key], clip[key]) for key in ("path", "font", "lut")}}
                     for clip in snapshot["clips"]]
    project = folder / "Проект.json"
    write_json(project, data)
    return project


def export_project(clips, destination, options, job, progress):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg не найден")
    start, end = options["in"], options["out"]
    duration = end - start
    clips = export_range(renderable_clips(clips), start, end)
    stream = "audio" if options["format"] in ("MP3", "WAV") else None
    args = render_args(clips, options["size"], options["fps"], duration=duration,
                       stream=stream, export_options=options)
    destination = Path(destination)
    with tempfile.TemporaryDirectory(prefix=".montage-", dir=destination.parent) as folder:
        temporary = Path(folder, destination.name)
        run_ffmpeg([ffmpeg, "-progress", "pipe:1", "-nostats", *args, temporary],
                   temporary, job, progress, dur=duration)
        if not job.stop:
            temporary.replace(destination)
            progress(1)
    return not job.stop
