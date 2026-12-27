"""Synthetic pages only, stored in an isolated temporary directory."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFile

from image_manager import yande_compare
from image_manager.yande_compare import compare_images


def page():
    image = Image.new("RGB", (480, 640), "ivory")
    pen = ImageDraw.Draw(image)
    for y in range(4):
        for x in range(3):
            a, b = 160 * x, 160 * y
            pen.rectangle((a + 8, b + 8, a + 152, b + 152), (50 * x + 18, 25 * y + 78, 159), "black", 4)
            pen.ellipse((a + 12 + 5 * y, b + 18, a + 95 + 10 * x, b + 92 + 12 * y), "orange")
            pen.line((a + 18, b + 35 * y + 12, a + 128, b + 26 + x * 18), "white", 5)
    return image


class CompareTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.anchor = root / "local.png"
        self.candidate = root / "candidate.png"
        self.page = page()
        self.page.save(self.anchor)

    def test_scale_quality_rotation_and_small_crop(self):
        jpg = self.candidate.with_suffix(".jpg")
        for image in (self.page.resize((180, 240)),
                      self.page.transpose(Image.Transpose.ROTATE_90),
                      self.page.crop((8, 12, 468, 632)).resize((230, 310)),
                      self.page.crop((12, 0, 480, 630)).transpose(Image.Transpose.ROTATE_270)):
            with self.subTest(size=image.size):
                image.save(jpg, quality=72)
                ok, reason = compare_images(self.anchor, jpg)
                self.assertTrue(ok, reason)
                ok, reason = compare_images(jpg, self.anchor)
                self.assertTrue(ok, reason)

    def test_jpeg_quality_and_static_palette_images(self):
        local = self.anchor.with_suffix(".jpeg")
        self.page.save(local, quality=45)
        for ext in ("jpg", "gif", "webp"):
            with self.subTest(ext=ext):
                candidate = self.candidate.with_suffix("." + ext)
                self.page.crop((5, 6, 475, 634)).save(candidate, quality=95)
                ok, reason = compare_images(local, candidate)
                self.assertTrue(ok, reason)

    def test_different_panel_crop_and_color_are_not_accepted(self):
        edited = self.page.copy()
        ImageDraw.Draw(edited).rectangle((168, 168, 235, 248), "purple")
        small = self.page.copy()
        ImageDraw.Draw(small).rectangle((220, 250, 259, 289), "black")
        for image in (edited, small, self.page.crop((70, 90, 410, 550)), self.page.point(lambda v: v * .76),
                      self.page.transpose(Image.Transpose.FLIP_LEFT_RIGHT)):
            with self.subTest(size=image.size):
                image.save(self.candidate)
                ok, reason = compare_images(self.anchor, self.candidate)
                self.assertFalse(ok, reason)
                self.assertIn("置信度低", reason)

    def test_isolated_transparent_dust_is_not_an_alternate_background(self):
        scan = self.page.convert("RGBA")
        scan.putpixel((7, 11), (0, 0, 0, 0))
        scan.save(self.candidate)
        self.assertTrue(compare_images(self.anchor, self.candidate)[0])
        ImageDraw.Draw(scan).rectangle((0, 0, 30, 30), (0, 0, 0, 0))
        scan.save(self.candidate)
        self.assertFalse(compare_images(self.anchor, self.candidate)[0])

    def test_scan_exposure_preserves_structure_but_a_changed_panel_fails(self):
        scan = self.page.point(lambda v: v * .88)
        scan.save(self.candidate)
        self.assertTrue(compare_images(self.anchor, self.candidate)[0])
        ImageDraw.Draw(scan).rectangle((215, 266, 252, 302), "black")
        scan.save(self.candidate)
        self.assertFalse(compare_images(self.anchor, self.candidate)[0])

    def test_exact_pixels_only_for_low_information_or_transparent_images(self):
        for color in ((10, 20, 30, 255), (255, 255, 255, 0)):
            image = Image.new("RGBA", (80, 96), color)
            image.save(self.anchor, compress_level=0)
            image.save(self.candidate)
            self.assertNotEqual(self.anchor.read_bytes(), self.candidate.read_bytes())
            self.assertTrue(compare_images(self.anchor, self.candidate)[0])
            image.resize((160, 192)).save(self.candidate)
            self.assertFalse(compare_images(self.anchor, self.candidate)[0])

    def test_animation_truncation_and_resource_limits_leave_both_inputs_untouched(self):
        animated = self.candidate.with_suffix(".gif")
        self.page.save(animated, save_all=True, append_images=[Image.new("RGB", self.page.size, "black")])
        local = self.anchor.read_bytes()
        self.candidate.write_bytes(local[:-1])
        for path in (animated, self.candidate):
            before = path.read_bytes()
            self.assertFalse(compare_images(self.anchor, path)[0])
            self.assertEqual(path.read_bytes(), before)
        self.candidate.write_bytes(local)
        for setting in (patch.object(yande_compare, "_PIXELS", 32),
                        patch.object(ImageFile, "LOAD_TRUNCATED_IMAGES", True),
                        patch.object(yande_compare, "_signature", side_effect=FileNotFoundError)):
            with setting:
                self.assertFalse(compare_images(self.anchor, self.candidate)[0])
        self.assertEqual(self.anchor.read_bytes(), local)
        self.assertEqual(self.candidate.read_bytes(), local)


if __name__ == "__main__":
    unittest.main()
