import unittest

from mouse_route import extract


class MouseRouteTests(unittest.TestCase):
    hit = ("point x=27 y=502 hit=0000000000050F5C class=Button pid=32 thread=36 client=24,24 dpi=192 "
           "nchittest_observed=1 nchittest=1 foreground=0000000000030020 gui=1 capture=0000000000000000")
    replay = {"host_click": [{"phase": "down", "posted_ns": 10_000_000_000},
                              {"phase": "up", "posted_ns": 10_080_000_000}],
              "target": {"guest_screen": [27, 502]}}
    native_down = "10.002:0020:0024:trace:cursor:macdrv_mouse_button win 0x1077e button 0 pressed at (27,502)"
    native_up = "10.081:0020:0024:trace:cursor:macdrv_mouse_button win 0x1077e button 0 released at (27,502)"

    def message(self, when, message, lp, window="50f5c", wp=0):
        return (f"{when}:0020:0024:trace:message:spy_enter_message (0x{window}) L\"{{Button}}\" "
                f"[0000] {message} dispatched wp={wp:08x} lp={lp:08x}")

    def trace(self, before_up=(), after_up=()):
        return "\n".join((self.native_down, self.message("10.003", "WM_LBUTTONDOWN", 0x180018),
                          *before_up, self.native_up, self.message("10.082", "WM_LBUTTONUP", 0x180018),
                          *after_up))

    def test_capture_is_reset_during_button_down_without_emitting_click(self):
        route = extract(self.replay, self.hit, self.trace(
            (self.message("10.004", "WM_CAPTURECHANGED", 0x50F5C),
             self.message("10.004", "WM_CAPTURECHANGED", 0))))
        self.assertTrue(route["coordinates_match"])
        self.assertTrue(route["capture_reset_after_self_notification"])
        self.assertFalse(route["button_command"])

    def test_self_notification_alone_is_not_a_lost_click(self):
        route = extract(self.replay, self.hit, self.trace(
            (self.message("10.004", "WM_CAPTURECHANGED", 0x50F5C),),
            (self.message("10.083", "WM_CAPTURECHANGED", 0),
             self.message("10.083", "WM_COMMAND", 0x50F5C, "1337", 1))))
        self.assertTrue(route["button_command"])
        self.assertFalse(route["capture_reset_after_self_notification"])

    def test_unrelated_command_or_message_cannot_satisfy_replay(self):
        route = extract(self.replay, self.hit, self.trace(after_up=(
            self.message("10.083", "WM_COMMAND", 0x50F5B, "1337", 1),
            self.message("10.083", "WM_COMMAND", 0x50F5C, "1337", 0x30004))))
        self.assertFalse(route["button_command"])
