import unittest
from pathlib import Path
from unittest.mock import Mock

from work_catalog_yaml.common import native_dialogs


class NativeDirectoryPickerTest(unittest.TestCase):
    def setUp(self):
        self.original = native_dialogs._picker
        self.addCleanup(native_dialogs.set_directory_picker, self.original)
        native_dialogs.set_directory_picker(None)

    def test_missing_picker_is_not_a_fake_success(self):
        with self.assertRaisesRegex(ValueError, "桌面应用"):
            native_dialogs.choose_directory()

    def test_picker_receives_initial_path_and_returns_selection_or_cancellation(self):
        picker = Mock(side_effect=[Path("fixture-selected"), None])
        native_dialogs.set_directory_picker(picker)
        self.assertEqual(native_dialogs.choose_directory("fixture-initial"), "fixture-selected")
        self.assertEqual(native_dialogs.choose_directory(), "")
        self.assertEqual(picker.call_args_list[0].args, ("fixture-initial",))

    def test_busy_picker_is_rejected_and_lock_is_released_after_completion(self):
        def nested(_initial):
            with self.assertRaisesRegex(ValueError, "已有目录选择窗口"):
                native_dialogs.choose_directory("second")
            return "first-selection"
        native_dialogs.set_directory_picker(nested)
        self.assertEqual(native_dialogs.choose_directory(), "first-selection")
        native_dialogs.set_directory_picker(lambda _initial: "next-selection")
        self.assertEqual(native_dialogs.choose_directory(), "next-selection")

    def test_picker_failure_does_not_leave_a_permanent_busy_lock(self):
        native_dialogs.set_directory_picker(Mock(side_effect=OSError("fixture chooser unavailable")))
        with self.assertRaisesRegex(OSError, "fixture chooser"):
            native_dialogs.choose_directory()
        native_dialogs.set_directory_picker(lambda _initial: "recovered")
        self.assertEqual(native_dialogs.choose_directory(), "recovered")


if __name__ == "__main__":
    unittest.main()
