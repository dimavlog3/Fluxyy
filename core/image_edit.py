"""Обработка изображений для редактора на PIL: коррекция, эффекты, сохранение.

Модуль не зависит от Qt: редактор конвертирует QImage <-> PIL на своей стороне.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import ImageEnhance, ImageFilter

from core.images import Image, ImageOps, flatten_alpha


@dataclass(frozen=True)
class Adjustments:
    """Ползунки «Коррекция». 1.0 — без изменений, blur — радиус в пикселях."""
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.0
    sharpness: float = 1.0
    blur: float = 0.0

    @property
    def neutral(self):
        return self == Adjustments()


def open_image(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        mode = "RGBA" if image.has_transparency_data else "RGB"
        return image.convert(mode)


def _split_alpha(img):
    """Возвращает (RGB-картинка, альфа-канал или None)."""
    if img.has_transparency_data or img.mode == "RGBA":
        rgba = img.convert("RGBA")
        return rgba.convert("RGB"), rgba.getchannel("A")
    return img.convert("RGB"), None


def _join_alpha(rgb, alpha):
    if alpha is not None:
        rgb = rgb.convert("RGBA")
        rgb.putalpha(alpha)
    return rgb


def adjust(img, adjustments):
    """Яркость / контраст / насыщенность / резкость / размытие. Прозрачность сохраняется."""
    image, alpha = _split_alpha(img)
    for enhancer, factor in (
        (ImageEnhance.Brightness, adjustments.brightness),
        (ImageEnhance.Contrast, adjustments.contrast),
        (ImageEnhance.Color, adjustments.saturation),
        (ImageEnhance.Sharpness, adjustments.sharpness),
    ):
        if factor != 1.0:
            image = enhancer(image).enhance(factor)
    if adjustments.blur > 0:
        image = image.filter(ImageFilter.GaussianBlur(adjustments.blur))
    return _join_alpha(image, alpha)


# ---------------------------------------------------------------- эффекты

def _per_rgb(operation):
    def wrapper(img, *args):
        rgb, alpha = _split_alpha(img)
        return _join_alpha(operation(rgb, *args), alpha)
    return wrapper


@_per_rgb
def negative(rgb):
    return ImageOps.invert(rgb)


@_per_rgb
def grayscale(rgb):
    return ImageOps.grayscale(rgb).convert("RGB")


@_per_rgb
def sepia(rgb):
    return ImageOps.colorize(ImageOps.grayscale(rgb), "#1f1209", "#f6e6c4", mid="#a9803f")


@_per_rgb
def auto_levels(rgb):
    return ImageOps.autocontrast(rgb, cutoff=0.5)


@_per_rgb
def blur(rgb, radius):
    return rgb.filter(ImageFilter.GaussianBlur(radius))


@_per_rgb
def sharpen(rgb):
    return rgb.filter(ImageFilter.UnsharpMask(radius=2, percent=160, threshold=2))


@_per_rgb
def edges(rgb):
    return rgb.filter(ImageFilter.FIND_EDGES)


@_per_rgb
def emboss(rgb):
    return rgb.filter(ImageFilter.EMBOSS)


@_per_rgb
def pixelate(rgb, cell):
    cell = max(1, int(cell))
    small = rgb.resize((max(1, rgb.width // cell), max(1, rgb.height // cell)), Image.Resampling.BOX)
    return small.resize(rgb.size, Image.Resampling.NEAREST)


# ------------------------------------------------------------- сохранение

def save_image(img, path, fmt, quality):
    """Сохраняет PIL-картинку атомарно (через временный файл рядом с целью)."""
    path = Path(path)
    image = img
    if fmt == "JPEG":
        image = flatten_alpha(image)
    elif image.mode == "RGBA" and image.getchannel("A").getextrema() == (255, 255):
        image = image.convert("RGB")  # полностью непрозрачная — альфа не нужна
    options = {"quality": quality} if fmt in ("JPEG", "WEBP") else {}
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".image-edit-", delete=False) as stream:
            pending = Path(stream.name)
            image.save(stream, fmt, **options)
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
