"""Lossless image preparation shared by the PDF and EPUB exporters."""

from __future__ import annotations

import shutil
import subprocess
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import ExifTags, Image, ImageOps, PngImagePlugin

from .model import Asset


@lru_cache(maxsize=1)
def _jpegtran():
    # Homebrew's jpeg-turbo is often installed without symlinks on PATH.
    if tool := shutil.which("jpegtran"):
        return tool
    for prefix in ("/opt/homebrew", "/usr/local"):
        path = Path(prefix) / "opt/jpeg-turbo/bin/jpegtran"
        if path.is_file():
            return str(path)
    return None


def _without_exif_preview(payload, image):
    """Remove only a trailing JPEG thumbnail, leaving all other TIFF offsets intact."""
    if payload != image.info.get("exif") or not payload.startswith(b"Exif\0\0"):
        return payload
    thumb = image.getexif().get_ifd(ExifTags.IFD.IFD1)
    if not thumb or 513 not in thumb or 514 not in thumb:
        return payload
    start = 6 + thumb[513]
    if (
        start + thumb[514] != len(payload)
        or payload[start : start + 2] != b"\xff\xd8"
        or not payload.endswith(b"\xff\xd9")
    ):
        return payload
    # The offset following the last IFD0 entry points at IFD1 (the thumbnail).
    order = "big" if payload[6:8] == b"MM" else "little"
    directory = 6 + int.from_bytes(payload[10:14], order)
    entries = int.from_bytes(payload[directory : directory + 2], order)
    link = directory + 2 + entries * 12
    preview_directory = 6 + int.from_bytes(payload[link : link + 4], order)
    if not link + 4 <= preview_directory < start:
        return payload
    return payload[:link] + bytes(4) + payload[link + 4 : start]


def _without_photoshop_preview(payload):
    """Keep the IPTC credit, caption and other Photoshop resources verbatim."""
    header = b"Photoshop 3.0\0"
    if not payload.startswith(header):
        return payload
    result = bytearray(header)
    pos = len(header)
    while pos < len(payload):
        if payload[pos : pos + 4] != b"8BIM" or pos + 7 > len(payload):
            return payload
        resource_id = int.from_bytes(payload[pos + 4 : pos + 6], "big")
        # Pascal name and resource payload are padded to even byte lengths.
        size_offset = pos + 6 + ((payload[pos + 6] + 2) & ~1)
        size = int.from_bytes(payload[size_offset : size_offset + 4], "big")
        end = size_offset + 4 + size + size % 2
        if end > len(payload):
            return payload
        if resource_id not in (1033, 1036):
            result.extend(payload[pos:end])
        pos = end
    return bytes(result)


def _strip_previews(data, image):
    # Only rewrite complete application segments, never scan compressed image data.
    result = bytearray(data[:2])
    pos = 2
    while pos + 4 <= len(data) and data[pos] == 0xFF and 0xE0 <= data[pos + 1] <= 0xEF:
        size = int.from_bytes(data[pos + 2 : pos + 4], "big")
        end = pos + 2 + size
        if size < 2 or end > len(data):
            return data
        marker = data[pos : pos + 2]
        payload = data[pos + 4 : end]
        if marker == b"\xff\xe1":
            payload = _without_exif_preview(payload, image)
        elif marker == b"\xff\xed":
            payload = _without_photoshop_preview(payload)
        result.extend(marker + (len(payload) + 2).to_bytes(2, "big") + payload)
        pos = end
    result.extend(data[pos:])
    return bytes(result)


def _jpeg(data, image):
    best = _strip_previews(data, image)
    tool = _jpegtran()
    if not tool:
        return best
    # jpegtran works on quantized coefficients. Pillow JPEG save would requantize.
    try:
        for flags in ([], ["-progressive"]):
            result = subprocess.run(
                [tool, "-copy", "all", "-optimize", *flags],
                input=best,
                capture_output=True,
                timeout=15,
                check=True,
            )
            if 0 < len(result.stdout) < len(best):
                best = result.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return best


def _png(image):
    # Preserve text and color information when recompressing the scanlines.
    metadata = PngImagePlugin.PngInfo()
    for key, value in image.text.items():
        metadata.add_itxt(key, value, zip=True)
    buf = BytesIO()
    image.save(buf, "PNG", optimize=True, pnginfo=metadata, dpi=image.info.get("dpi"))
    return buf.getvalue()


def optimize_image(image, data):
    """Return a smaller encoding only after an exact pixel and profile check."""
    if getattr(image, "is_animated", False):
        return data
    try:
        encoded = _jpeg(data, image) if image.format == "JPEG" else _png(image)
        if len(encoded) >= len(data):
            return data
        with Image.open(BytesIO(encoded)) as check:
            if (check.format, check.size, check.mode) != (image.format, image.size, image.mode):
                return data
            if any(
                check.info.get(k) != image.info.get(k)
                for k in ("icc_profile", "gamma", "srgb", "chromaticity", "transparency", "dpi")
            ):
                return data
            if image.mode == "P":
                same = check.convert("RGBA").tobytes() == image.convert("RGBA").tobytes()
            else:
                same = check.tobytes() == image.tobytes()
            return encoded if same else data
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        # Optional metadata can be malformed even when the original image is readable.
        return data


def asset(data, n, alt, *, optimize=True):
    with Image.open(BytesIO(data)) as img:
        img.load()
        ext = {"JPEG": "jpg", "PNG": "png"}.get(img.format)
        if not ext or img.getexif().get(274, 1) != 1 or img.mode not in ("RGB", "RGBA", "L", "P"):
            mode = "RGBA" if "A" in img.getbands() or "transparency" in img.info else "RGB"
            img = ImageOps.exif_transpose(img).convert(mode)
            buf = BytesIO()
            img.save(buf, "PNG", optimize=optimize)
            data, ext = buf.getvalue(), "png"
        elif optimize:
            data = optimize_image(img, data)
        return Asset(f"images/{n:03d}.{ext}", data, *img.size, alt)
