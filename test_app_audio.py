import re
import unittest
from unittest import mock

import live_interpreter as live


class AppAudioTests(unittest.TestCase):
    def test_device_pattern(self):
        match = live._app_audio_target("应用音频 [123:456] foo.exe")
        self.assertIsNotNone(match)
        self.assertEqual(match.groups(), ("123", "456"))
        self.assertIsNone(live._app_audio_target("默认电脑声音 (WASAPI Loopback)"))

    def test_helper_command_contains_pid_creation_parent_and_budget(self):
        match = live._app_audio_target("应用音频 [123:456] foo.exe")
        with mock.patch.object(live.subprocess, "Popen") as popen:
            popen.return_value = mock.Mock()
            with mock.patch.object(live, "_process_audio_helper",
                                   return_value=live.Path(__file__)):
                live._start_process_audio(match, 3.5)
        args = popen.call_args.args[0]
        self.assertIn("123", args)
        self.assertIn("456", args)
        self.assertIn("3500", args)


if __name__ == "__main__":
    unittest.main()
