import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import ImageEnhance, ImageFilter

from core.images import Image, ImageOps, flatten_alpha


@dataclass(frozen=True)
class ImageEditState:
    rotation: int = 0  # Clockwise quarter turns.
    flip_horizontal: bool = False
    flip_vertical: bool = False
    crop: tuple[float, float, float, float] | None = None  # Normalized, after orientation.
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.0
    sharpness: float = 1.0
    blur: float = 0.0


def open_image(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        mode = "RGBA" if image.has_transparency_data else "RGB"
        return image.convert(mode)


def apply(img, state):
    mode = "RGBA" if img.has_transparency_data else "RGB"
    image = img.convert(mode)
    rotation = state.rotation % 4
    if rotation:
        image = image.transpose((Image.Transpose.ROTATE_270, Image.Transpose.ROTATE_180,
                                 Image.Transpose.ROTATE_90)[rotation - 1])
    if state.flip_horizontal:
        image = ImageOps.mirror(image)
    if state.flip_vertical:
        image = ImageOps.flip(image)

    alpha = image.getchannel("A") if mode == "RGBA" else None
    if alpha is not None:
        image = image.convert("RGB")
    for enhancer, factor in (
        (ImageEnhance.Brightness, state.brightness), (ImageEnhance.Contrast, state.contrast),
        (ImageEnhance.Color, state.saturation), (ImageEnhance.Sharpness, state.sharpness),
    ):
        if factor != 1.0:
            image = enhancer(image).enhance(factor)
    if state.blur > 0:
        image = image.filter(ImageFilter.GaussianBlur(state.blur))
    if alpha is not None:
        image.putalpha(alpha)
    if state.crop is not None:
        left, top, right, bottom = state.crop
        x1 = min(image.width - 1, max(0, round(left * image.width)))
        y1 = min(image.height - 1, max(0, round(top * image.height)))
        x2 = min(image.width, max(x1 + 1, round(right * image.width)))
        y2 = min(image.height, max(y1 + 1, round(bottom * image.height)))
        image = image.crop((x1, y1, x2, y2))
    return image


def save_image(img, state, path, fmt, quality):
    path = Path(path)
    image = apply(img, state)
    if fmt == "JPEG":
        image = flatten_alpha(image)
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
