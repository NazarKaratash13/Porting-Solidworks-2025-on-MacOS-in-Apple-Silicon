"""Independently pin each visible symptom of the provided negative control."""

import os
from pathlib import Path
import unittest

import recording_checks


@unittest.skipUnless(os.environ.get("CADNATIVEUI_RECORDING"), "requires the original private MOV")
class RecordingRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.metrics = recording_checks.run(Path(os.environ["CADNATIVEUI_RECORDING"]).resolve(strict=True))

    def test_heads_up_menu_action_changes_scene(self):
        self.assertGreater(self.metrics["heads_up_scene_changes"]["menu_and_scene_roi_delta"], 100000)

    def test_property_labels_leave_before_the_title_changes(self):
        panel = self.metrics["property_first"]
        self.assertGreater(panel["direction_1_ink_21_32"],panel["direction_1_ink_21_50"])
        self.assertGreater(panel["direction_1_ink_21_50"],panel["direction_1_ink_21_72"])
        self.assertEqual(len(set(panel["main_title_ink"])),1)

    def test_task_pane_changes_only_at_edge_on_open(self):
        panel = self.metrics["pane_open"]
        self.assertEqual(panel["inner_delta_56_75_to_57_40"],0)
        self.assertGreater(panel["edge_delta_56_75_to_57_40"],500)
        self.assertEqual(panel["inner_delta_57_40_to_63_40"],0)

    def test_collapsed_pane_leaves_a_patch_across_viewport_change(self):
        panel = self.metrics["pane_collapse"]
        self.assertGreater(panel["tabs_delta_63_40_to_64_10"],1000)
        self.assertEqual(panel["small_upper_patch_delta_64_10_to_69_80"],0)
        self.assertGreater(panel["viewport_delta_64_10_to_69_80"],50000)

    def test_circle_section_disappears_while_circle_title_remains(self):
        panel = self.metrics["property_repeat"]
        self.assertGreater(panel["circle_section_ink"][0],panel["circle_section_ink"][-1])
        self.assertEqual(len(set(panel["circle_main_title_ink"])),1)

    def test_second_boss_section_disappears_while_boss_title_remains(self):
        panel = self.metrics["property_repeat"]
        self.assertGreater(panel["second_boss_section_ink"][0],5*panel["second_boss_section_ink"][1])
        self.assertLessEqual(abs(panel["second_boss_main_title_ink"][0]-panel["second_boss_main_title_ink"][1]),5)

    def test_confirmation_display_transition_is_not_click_latency(self):
        transition = self.metrics["confirmation_transition"]
        self.assertGreater(transition["left_panel_delta"],10000)
        self.assertLess(transition["page_still_painted_at_s"],transition["feature_tree_painted_by_s"])
        self.assertFalse(transition["event_or_command_latency_measured"])


if __name__ == "__main__":
    unittest.main()
