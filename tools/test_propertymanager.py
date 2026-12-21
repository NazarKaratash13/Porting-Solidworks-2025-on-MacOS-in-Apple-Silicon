"""The offline oracle never treats a live HWND or a hover color as a successful click."""
import unittest

from tools.compat_lab import propertymanager as pm
try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


@unittest.skipIf(Image is None, "Install Pillow for compositor tests")
class TestPanel(unittest.TestCase):
    def setUp(self):
        self.frame = {"guest_hwnd": 1, "guest_dpi": 192, "status": "OBSERVED", "pixels": (400, 200),
                      "window": {"bounds": [10, 39, 210, 139]}}
        self.rows = [dict(kind="window", hwnd=i, parent=i-1, visible=1, label="", **{"class": "Frame"})
                     for i in range(1, 5)]
        self.rows[0].update(rect=[20, 78, 420, 278], dpi=192)
        self.rows[1]["label"] = "dvePage ScrollView"
        self.rows[-1].update({"class": "Button", "style": 3, "id": 3714, "label": "&Geometry pattern",
                              "rect": [45, 98, 320, 125], "clip": [45, 98, 320, 125],
                              "hit": 4, "enabled": 1, "checked": 0})
        self.image = Image.new("RGB", (400, 200), "white")
        self.draw = ImageDraw.Draw(self.image)
        self.draw.rectangle((25, 20, 49, 44), outline="black", width=2)

    def state(self):
        return pm.inspect(self.rows, self.frame, self.image)

    def test_blank_caption_and_hit(self):
        self.assertEqual(self.state()[3714]["status"], "BLANK")
        self.draw.text((60, 25), "Geometry pattern", fill="black")
        self.assertEqual(self.state()[3714]["status"], "DRAWN")
        self.rows[-1]["hit"] = 2
        self.assertEqual(self.state()[3714]["status"], "OBSCURED")
        self.rows[-1]["clip"] = [45, 98, 100, 125]
        self.assertEqual(self.state()[3714]["status"], "CLIPPED")

    def test_click_needs_check_and_pixels(self):
        self.draw.text((60, 25), "Geometry pattern", fill="black")
        old, image = self.state(), self.image.copy()
        verify = lambda: pm.verify_click(old, self.state(), 3714, image, self.image)["passed"]
        self.rows[-1]["checked"] = 1
        self.assertFalse(verify())
        self.draw.rectangle((30, 25, 40, 35), fill="black")
        self.assertTrue(verify())
        self.rows[-1]["checked"] = 0
        self.assertFalse(verify())

    def test_reject_ambiguous_or_scaled(self):
        for dpi in (96, 144):
            self.rows[0]["dpi"] = dpi
            with self.assertRaises(ValueError):
                self.state()
        self.rows[0]["dpi"] = 192
        self.frame["window"]["bounds"][3] = 239
        with self.assertRaises(ValueError):
            self.state()
        self.rows.append(dict(self.rows[-1], hwnd=7))
        with self.assertRaises(ValueError):
            pm.buttons(self.rows)
