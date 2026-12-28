"""Image fidelity and fallback checks, independent of external optimizers."""

import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from horisont_press import images


def encode(im, fmt, **options):
    out = BytesIO()
    im.save(out, fmt, **options)
    return out.getvalue()


def resource(number, data):
    return (
        b"8BIM"
        + number.to_bytes(2, "big")
        + b"\0\0"
        + len(data).to_bytes(4, "big")
        + data
        + b"\0" * (len(data) % 2)
    )


class Images(unittest.TestCase):
    def test_transparent_png(self):
        img = Image.new("RGBA", (250, 120), (25, 85, 12, 90))
        img.putpixel((40, 30), (12, 8, 19, 0))
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Copyright", "Studio")
        raw = encode(img, "PNG", compress_level=0, pnginfo=metadata, icc_profile=b"test profile")
        result = images.asset(raw, 3, "Illustration")
        self.assertLess(len(result.data), len(raw))
        with Image.open(BytesIO(result.data)) as check:
            self.assertEqual(check.size, img.size)
            self.assertEqual(check.tobytes(), img.tobytes())
            self.assertEqual(check.info["icc_profile"], b"test profile")
            self.assertEqual(check.text["Copyright"], "Studio")

    @patch("horisont_press.images._jpegtran", return_value=None)
    def test_embedded_preview_removed_without_external_tools(self, _tool):
        raw = encode(Image.new("RGB", (113, 75), "plum"), "JPEG", icc_profile=b"profile")
        caption = resource(1028, b"credit and caption")
        preview = resource(1036, b"an unused preview")
        segment = b"Photoshop 3.0\0" + preview + caption
        data = raw[:2] + b"\xff\xed" + (len(segment) + 2).to_bytes(2, "big") + segment + raw[2:]
        result = images.asset(data, 2, "Cover")
        self.assertNotIn(preview, result.data)
        self.assertIn(caption, result.data)
        self.assertEqual(images.asset(data, 2, "Cover", optimize=False).data, data)
        with Image.open(BytesIO(data)) as original, Image.open(BytesIO(result.data)) as check:
            self.assertEqual(check.info["icc_profile"], original.info["icc_profile"])
            self.assertEqual(check.quantization, original.quantization)
            self.assertEqual(check.tobytes(), original.tobytes())

    def test_wrong_pixels_or_broken_optimizer_keep_original(self):
        original = encode(Image.new("RGB", (80, 50), "white"), "PNG", compress_level=0)
        smaller = encode(Image.new("RGB", (80, 50), "black"), "PNG", optimize=True)
        for bad in (smaller, b"broken", original + b"larger"):
            with self.subTest(data=len(bad)), patch("horisont_press.images._png", return_value=bad):
                self.assertEqual(images.asset(original, 2, "test").data, original)

    def test_orientation_applied_before_encoding(self):
        exif = Image.Exif()
        exif[274] = 6
        img = Image.new("RGB", (56, 100), "purple")
        data = encode(img, "JPEG", exif=exif)
        result = images.asset(data, 0, "test")
        self.assertEqual((result.width, result.height), (100, 56))
