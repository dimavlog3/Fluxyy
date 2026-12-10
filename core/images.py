import io
import os
import time

from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass


IMG_FORMATS = {
    "PNG": (".png", "PNG"), "JPG": (".jpg", "JPEG"), "WEBP": (".webp", "WEBP"),
    "BMP": (".bmp", "BMP"), "GIF": (".gif", "GIF"), "TIFF": (".tiff", "TIFF"),
    "ICO": (".ico", "ICO"), "PDF": (".pdf", "PDF"),
}
IMG_IN = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff",
          ".ico", ".heic", ".heif", ".jfif", ".avif", ".ppm", ".tga")


def flatten_alpha(image):
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image.convert("RGB") if image.mode != "RGB" else image


def encode_image(src, dst, fmt, quality, *, ico_sizes=None):
    """dst — путь или файловый объект."""
    with Image.open(src) as im:
        im.load()
        if fmt in ("JPEG", "PDF", "BMP"):
            im = flatten_alpha(im)
        elif fmt == "ICO":
            if ico_sizes is not None:
                sizes = tuple(ico_sizes)
                if not sizes or any(not isinstance(size, int) or not 1 <= size <= 256 for size in sizes):
                    raise ValueError("Размеры ICO должны быть от 1 до 256 пикселей")
                edge = max(sizes)
                scaled = ImageOps.contain(im.convert("RGBA"), (edge, edge), Image.Resampling.LANCZOS)
                im = Image.new("RGBA", (edge, edge))
                im.paste(scaled, ((edge - scaled.width) // 2, (edge - scaled.height) // 2))
                im.save(dst, fmt, sizes=[(size, size) for size in sorted(set(sizes))])
                return
            if max(im.size) > 256:
                im = im.copy()
                im.thumbnail((256, 256))
            im = im.convert("RGBA")
        elif fmt == "GIF" and im.mode not in ("P", "L", "RGB", "RGBA"):
            im = im.convert("RGBA")
        kw = {"quality": quality} if fmt in ("JPEG", "WEBP") else {}
        im.save(dst, fmt, **kw)


def convert_image(src, dst, key, quality, job, progress, *, ico_sizes=None):
    if not job.stop:
        encode_image(src, dst, IMG_FORMATS[key][1], quality, ico_sizes=ico_sizes)


def estimate_images(files, key, quality, ok):
    """Кодируем до 6 файлов в память и экстраполируем по размеру исходников."""
    fmt = IMG_FORMATS[key][1]
    t0, out_sum, in_sum, done = time.time(), 0, 0, 0
    for f in files[:6]:
        if not ok():
            return None
        try:
            buf = io.BytesIO()
            encode_image(f, buf, fmt, quality)
            out_sum += buf.getbuffer().nbytes
            in_sum += os.path.getsize(f)
            done += 1
        except Exception:
            pass
        if time.time() - t0 > 4:
            break
    if not in_sum:
        return None
    if done == len(files):
        return out_sum
    total_in = sum(os.path.getsize(f) for f in files if os.path.exists(f))
    return out_sum / in_sum * total_in
