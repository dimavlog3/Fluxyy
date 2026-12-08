import glob
import html
import io
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from .ffmpeg import find_ffmpeg
from .images import IMG_FORMATS, Image, encode_image
from .media import AUDIO_EXT, AUD_FORMATS, VIDEO_EXT, convert_media
from .tags import HAS_MUTAGEN, TAG_EXT, write_tags
from .util import safe_name, unique_path


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")


class Stopped(Exception):
    pass


def parse_urls(text):
    urls = []
    for token in text.split():
        token = token.strip("\"'<>,;")
        if re.match(r"^www\.", token, re.I):
            token = "https://" + token
        if re.match(r"^https?://", token, re.I) and token not in urls:
            urls.append(token)
    return urls


def norm_url(u):
    """Кириллица и пробелы в ссылке -> корректный URL."""
    p = urllib.parse.urlsplit(u)
    netloc = p.netloc
    host = p.hostname
    if host and not host.isascii():
        try:
            netloc = host.encode("idna").decode() + (f":{p.port}" if p.port else "")
        except Exception:
            pass
    path = urllib.parse.quote(p.path, safe="/%:@!$&'()*+,;=~-._")
    query = urllib.parse.quote(p.query, safe="=&%+:@/?!$'()*,;~-._[]")
    return urllib.parse.urlunsplit((p.scheme, netloc, path, query, ""))


def http_get(url, dest=None, progress=None, stop=None, timeout=30):
    """Скачивает ссылку. dest — путь для записи в файл, иначе байты в памяти.
    Возвращает (данные или None, content-type, итоговый url)."""
    req = urllib.request.Request(norm_url(url), headers={"User-Agent": UA, "Accept": "*/*"})
    buf = bytearray()
    out = open(dest, "wb") if dest else None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            total = int(r.headers.get("Content-Length") or 0)
            ctype = r.headers.get_content_type()
            final, got = r.geturl(), 0
            while True:
                if stop and stop():
                    raise Stopped()
                chunk = r.read(65536)
                if not chunk:
                    break
                got += len(chunk)
                if out:
                    out.write(chunk)
                else:
                    buf += chunk
                if progress and total:
                    progress(min(got / total, 1.0))
    finally:
        if out:
            out.close()
    return (None if dest else bytes(buf)), ctype, final


def image_format(data):
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.format
    except Exception:
        return None


def find_meta_image(text):
    for tag in re.findall(r"<meta\b[^>]*>", text, re.I):
        if re.search(r'(?:property|name)\s*=\s*["\'](?:og:image(?::secure_url|:url)?|twitter:image(?::src)?)["\']',
                     tag, re.I):
            m = re.search(r'content\s*=\s*["\']([^"\']+)["\']', tag, re.I)
            if m:
                return html.unescape(m.group(1))
    return None


def fetch_image_bytes(url, progress=None, stop=None):
    """Картинка по ссылке; если там страница — берём её главную картинку (og:image)."""
    data, ctype, final = http_get(url, progress=progress, stop=stop)
    if image_format(data):
        return data
    if b"<" in data[:4000]:
        img = find_meta_image(data[:300000].decode("utf-8", "replace"))
        if img:
            data2, _, _ = http_get(urllib.parse.urljoin(final, img), stop=stop)
            if image_format(data2):
                return data2
    raise RuntimeError("по ссылке нет картинки (или формат не поддерживается)")


def name_from_url(url, default="file"):
    u = urllib.parse.urlsplit(url)
    stem = os.path.splitext(urllib.parse.unquote(os.path.basename(u.path.rstrip("/"))))[0]
    return safe_name(stem or u.netloc or default)


def err_text(ex):
    if isinstance(ex, urllib.error.HTTPError):
        return f"HTTP {ex.code}"
    if isinstance(ex, urllib.error.URLError):
        return f"нет соединения ({ex.reason})"
    return (str(ex) or ex.__class__.__name__)[:150]


def have_ytdlp():
    try:
        import yt_dlp  # noqa: F401
        return True
    except Exception:
        return False


def ytdlp_fetch(url, tmp, job, progress):
    """Скачивает лучшее аудио со страницы через yt-dlp. Возвращает (путь, info)."""
    import yt_dlp

    def hook(d):
        if job.stop:
            raise Stopped()
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate")
            if tot:
                progress(min(d.get("downloaded_bytes", 0) / tot, 1.0))

    opts = {"format": "bestaudio/best", "outtmpl": os.path.join(tmp, "yt.%(ext)s"), "noplaylist": True,
            "quiet": True, "no_warnings": True, "noprogress": True, "progress_hooks": [hook],
            "socket_timeout": 30, "retries": 3}
    bundled_node = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime", "node.exe")
    if os.path.isfile(bundled_node):
        opts["js_runtimes"] = {"node": {"path": bundled_node}}
    ff = find_ffmpeg()
    if ff:
        opts["ffmpeg_location"] = ff
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception:
        if job.stop:
            raise Stopped()
        raise
    if info.get("entries"):
        raise RuntimeError("это плейлист — вставь ссылку на конкретный трек или видео")
    path = None
    rd = info.get("requested_downloads") or []
    if rd:
        path = rd[0].get("filepath")
    if not path or not os.path.isfile(path):
        files = [f for f in glob.glob(os.path.join(tmp, "yt.*")) if not f.endswith(".part")]
        path = files[0] if files else None
    if not path:
        raise RuntimeError("yt-dlp ничего не скачал")
    return path, info


def ytdlp_tags(info):
    artist = str(info.get("artist") or info.get("creator") or info.get("uploader")
                 or info.get("channel") or "")
    artist = re.sub(r"\s*-\s*Topic$", "", artist)
    title = str(info.get("track") or info.get("title") or "")
    year = str(info.get("release_year") or (info.get("upload_date") or "")[:4] or "")
    pairs = (("title", title), ("artist", artist), ("album", str(info.get("album") or "")), ("date", year))
    return {k: v for k, v in pairs if v}


def dl_image(url, outdir, key, quality, job, progress):
    data = fetch_image_bytes(url, progress=lambda f: progress(f * 0.9), stop=lambda: job.stop)
    ext, pil_fmt = IMG_FORMATS[key]
    dst = unique_path(os.path.join(outdir, name_from_url(url, "image") + ext))
    try:
        if image_format(data) == pil_fmt:  # уже нужный формат — сохраняем как есть, без перекодирования
            with open(dst, "wb") as f:
                f.write(data)
        else:
            encode_image(io.BytesIO(data), dst, pil_fmt, quality)
    except Exception:
        if os.path.exists(dst):
            os.remove(dst)
        raise
    return dst


def dl_audio(url, outdir, key, quality, job, progress, setst):
    if not find_ffmpeg():
        raise RuntimeError("ffmpeg не найден")
    ext = AUD_FORMATS[key][0]
    tmp = tempfile.mkdtemp(prefix="converter_dl_")
    try:
        low = urllib.parse.urlsplit(url).path.lower()
        direct = low.endswith(AUDIO_EXT + VIDEO_EXT)
        meta, title = {}, name_from_url(url, "audio")
        if direct or not have_ytdlp():
            src = os.path.join(tmp, "src" + (os.path.splitext(low)[1] or ".bin"))
            _, ctype, _ = http_get(url, dest=src, progress=lambda f: progress(f * 0.6),
                                   stop=lambda: job.stop)
            if ctype == "text/html":
                raise RuntimeError("это страница, а не файл — для таких ссылок нужен yt-dlp (pip install yt-dlp)")
        else:
            src, info = ytdlp_fetch(url, tmp, job, lambda f: progress(f * 0.6))
            meta = ytdlp_tags(info)
            title = safe_name(f"{meta['artist']} - {meta['title']}" if meta.get("artist") and meta.get("title")
                              else meta.get("title") or title)
        if job.stop:
            raise Stopped()
        dst = unique_path(os.path.join(outdir, title + ext))
        if os.path.splitext(src)[1].lower() == ext:  # формат уже тот — без перекодирования
            shutil.copyfile(src, dst)
        else:
            setst("конвертирую…")
            convert_media(src, dst, key, quality, job, lambda f: progress(0.6 + 0.4 * f), formats=AUD_FORMATS)
            if job.stop:
                raise Stopped()
        if meta and HAS_MUTAGEN and ext in TAG_EXT:
            try:
                write_tags(dst, meta)
            except Exception:
                pass
        return dst
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def default_downloads():
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    return d if os.path.isdir(d) else os.path.expanduser("~")
