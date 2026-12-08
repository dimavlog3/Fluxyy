from collections.abc import Callable
from functools import partial
from typing import NamedTuple

from .images import IMG_FORMATS, IMG_IN, convert_image, estimate_images
from .lossless import compress_audio, compress_video
from .media import (
    A2V_FORMATS, AUDIO_EXT, AUD_FORMATS, AUD_IN, VIDEO_EXT, VID_FORMATS, VID_IN,
    convert_a2v, convert_media, make_media_estimator,
)


class ConversionConfig(NamedTuple):
    title: str
    formats: dict
    extensions: tuple
    convert: Callable
    estimate: Callable | None
    default_format: str
    default_quality: int
    needs_ffmpeg: bool
    extra: str | None


CONVERSIONS = {
    "img": ConversionConfig("Изображения", IMG_FORMATS, IMG_IN, convert_image, estimate_images,
                            "PNG", 90, False, None),
    "vid": ConversionConfig("Видео", VID_FORMATS, VID_IN, partial(convert_media, formats=VID_FORMATS),
                            make_media_estimator("vid"), "MP4", 90, True, None),
    "aud": ConversionConfig("Аудио", AUD_FORMATS, AUD_IN, partial(convert_media, formats=AUD_FORMATS),
                            make_media_estimator("aud"), "MP3", 70, True, None),
    "v2a": ConversionConfig("Видео → Аудио", AUD_FORMATS, VIDEO_EXT, partial(convert_media, formats=AUD_FORMATS),
                            make_media_estimator("aud"), "MP3", 70, True, None),
    "a2v": ConversionConfig("Аудио → Видео", A2V_FORMATS, AUDIO_EXT, convert_a2v, make_media_estimator("a2v"),
                            "MP4", 80, True, "cover"),
}

LOSSLESS = {
    "lossless_video": ConversionConfig("Видео без потерь", {"FFV1 / MKV": (".mkv", None)}, VIDEO_EXT,
                                       compress_video, None, "FFV1 / MKV", 100, True, None),
    "lossless_audio": ConversionConfig("Аудио без потерь", {"WavPack / WV": (".wv", None)}, AUDIO_EXT + (".wv",),
                                       compress_audio, None, "WavPack / WV", 100, True, None),
}
