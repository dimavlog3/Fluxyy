import base64
import io
import os
import re

from .images import Image
from .util import fmt_time, human, safe_name

try:
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.easymp4 import EasyMP4Tags
    from mutagen.flac import FLAC, Picture
    from mutagen.id3 import ID3, APIC, COMM, ID3NoHeaderError
    from mutagen.mp4 import MP4, MP4Cover
    HAS_MUTAGEN = True
except Exception:
    HAS_MUTAGEN = False


TAG_FIELDS = [("title", "Название"), ("artist", "Исполнитель"), ("album", "Альбом"),
              ("albumartist", "Исп. альбома"), ("tracknumber", "№ трека"), ("discnumber", "№ диска"),
              ("date", "Год"), ("genre", "Жанр"), ("composer", "Композитор"), ("comment", "Комментарий")]
TAG_KEYS = [k for k, _ in TAG_FIELDS]
TAG_EXT = (".mp3", ".flac", ".ogg", ".opus", ".m4a")
KEEP = "<не менять>"
PH_ALIAS = {"track": "tracknumber", "disc": "discnumber", "year": "date"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _init_mutagen():
    def cg(id3, key):
        return [t for f in id3.getall("COMM") for t in f.text]

    def cs(id3, key, value):
        id3.delall("COMM")
        id3.add(COMM(encoding=3, lang="eng", desc="", text=list(value)))

    def cd(id3, key):
        id3.delall("COMM")

    EasyID3.RegisterKey("comment", cg, cs, cd)
    try:
        EasyMP4Tags.RegisterTextKey("composer", "\xa9wrt")
    except Exception:
        pass


if HAS_MUTAGEN:
    try:
        _init_mutagen()
    except Exception:
        pass


def img_mime(data):
    return "image/png" if data[:8] == PNG_MAGIC else "image/jpeg"


def cover_bytes(data):
    """Приводит картинку к JPEG/PNG, пригодному для тегов."""
    if data[:3] == b"\xff\xd8\xff" or data[:8] == PNG_MAGIC:
        return data
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        out = io.BytesIO()
        im.save(out, "JPEG", quality=92)
    return out.getvalue()


def make_picture(data):
    p = Picture()
    p.data, p.type, p.desc, p.mime = data, 3, "", img_mime(data)
    try:
        with Image.open(io.BytesIO(data)) as im:
            p.width, p.height = im.size
            p.depth = 8 * len(im.getbands())
    except Exception:
        pass
    return p


def open_tags(path):
    if not HAS_MUTAGEN:
        raise RuntimeError("Установите mutagen для работы с тегами")
    mf = mutagen.File(path, easy=True)
    if mf is None:
        raise ValueError("формат не поддерживается")
    return mf


def read_tags(path):
    mf = open_tags(path)
    t = mf.tags
    tags = {}
    for k in TAG_KEYS:
        v = ""
        if t is not None:
            try:
                vals = t.get(k)
                if vals:
                    v = "; ".join(str(x) for x in (vals if isinstance(vals, (list, tuple)) else [vals]))
            except Exception:
                pass
        tags[k] = v
    inf = mf.info
    length = getattr(inf, "length", 0) or 0
    br = getattr(inf, "bitrate", 0) or 0
    info = " · ".join(x for x in (os.path.splitext(path)[1][1:].upper(),
                                  fmt_time(length) if length else "",
                                  f"{int(br) // 1000} кбит/с" if br else "",
                                  human(os.path.getsize(path))) if x)
    return {"tags": tags, "info": info}


def read_cover(path):
    if not HAS_MUTAGEN:
        raise RuntimeError("Установите mutagen для работы с обложками")
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".mp3":
            pics = ID3(path).getall("APIC")
            if not pics:
                return None
            return ([p for p in pics if p.type == 3] or pics)[0].data
        if ext == ".flac":
            pics = FLAC(path).pictures
            return pics[0].data if pics else None
        if ext == ".m4a":
            t = MP4(path).tags
            covr = t.get("covr") if t else None
            return bytes(covr[0]) if covr else None
        if ext in (".ogg", ".opus"):
            f = mutagen.File(path)
            for b64 in (f.tags.get("metadata_block_picture") or []) if f and f.tags else []:
                return Picture(base64.b64decode(b64)).data
    except ID3NoHeaderError:
        return None
    return None


def write_cover(path, op):
    """op: ('set', bytes) или ('del',)."""
    if not HAS_MUTAGEN:
        raise RuntimeError("Установите mutagen для работы с обложками")
    ext = os.path.splitext(path)[1].lower()
    data = op[1] if op[0] == "set" else None
    if ext == ".mp3":
        try:
            id3 = ID3(path)
        except ID3NoHeaderError:
            id3 = ID3()
        id3.delall("APIC")
        if data:
            id3.add(APIC(encoding=3, mime=img_mime(data), type=3, desc="Cover", data=data))
        id3.save(path, v2_version=3)
    elif ext == ".flac":
        f = FLAC(path)
        f.clear_pictures()
        if data:
            f.add_picture(make_picture(data))
        f.save()
    elif ext == ".m4a":
        f = MP4(path)
        if f.tags is None:
            f.add_tags()
        if data:
            fmt = MP4Cover.FORMAT_PNG if img_mime(data) == "image/png" else MP4Cover.FORMAT_JPEG
            f.tags["covr"] = [MP4Cover(data, imageformat=fmt)]
        else:
            f.tags.pop("covr", None)
        f.save()
    elif ext in (".ogg", ".opus"):
        f = mutagen.File(path)
        if f.tags is None:
            f.add_tags()
        for k in ("metadata_block_picture", "coverart", "coverartmime"):
            if k in f.tags:
                del f.tags[k]
        if data:
            f.tags["metadata_block_picture"] = [base64.b64encode(make_picture(data).write()).decode("ascii")]
        f.save()


def write_tags(path, changes, cover_op=None):
    """Пишет только изменённые поля. Возвращает список полей, которые формат не принял."""
    ext = os.path.splitext(path)[1].lower()
    bad = []
    if changes:
        mf = open_tags(path)
        if mf.tags is None:
            mf.add_tags()
        for k, v in changes.items():
            try:
                if v:
                    mf.tags[k] = [v]
                else:
                    try:
                        del mf.tags[k]
                    except Exception:
                        pass
            except Exception:
                bad.append(k)
        if ext == ".mp3":
            try:
                mf.save(v2_version=3)
            except TypeError:
                mf.save()
        else:
            mf.save()
    if cover_op:
        write_cover(path, cover_op)
    return bad


def pattern_to_regex(pat):
    """'%artist% - %title%' -> регулярка с именованными группами."""
    seen, out, pos = set(), [], 0
    for m in re.finditer(r"%(\w+)%", pat):
        out.append(re.escape(pat[pos:m.start()]))
        name = PH_ALIAS.get(m.group(1).lower(), m.group(1).lower())
        if name not in TAG_KEYS:
            out.append(".*?")
        elif name in seen:
            out.append(f"(?P={name})")
        else:
            seen.add(name)
            out.append(f"(?P<{name}>.+?)")
        pos = m.end()
    out.append(re.escape(pat[pos:]))
    return re.compile("^" + "".join(out) + "$")


def name_from_tags(pattern, tags):
    """Return a filename stem, or None when a required tag is missing."""
    missing = False

    def replace_tag(match):
        nonlocal missing
        key = match.group(1).lower()
        key = PH_ALIAS.get(key, key)
        if key not in TAG_KEYS:
            return match.group(0)
        value = tags.get(key, "").strip()
        if not value:
            missing = True
        if key in ("tracknumber", "discnumber"):
            number = value.split("/")[0].strip()
            if number.isdigit():
                return number.zfill(2)
        return value

    stem = safe_name(re.sub(r"%(\w+)%", replace_tag, pattern))
    return None if missing else stem
