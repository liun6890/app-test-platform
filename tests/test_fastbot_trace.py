from __future__ import annotations

import unittest

from core.fastbot_trace import parse_fastbot_log_text


class FastbotTraceTests(unittest.TestCase):
    def test_sending_event_ids_split_gestures_and_keep_resuming_component(self):
        text = """// activityResuming(com.example/.MainActivity)
// Sending event #10
Sending Touch (ACTION_DOWN): (100, 200)
Sending Touch (ACTION_MOVE): (120, 220)
Sending Touch (ACTION_UP): (140, 240)
Sending Touch (ACTION_DOWN): (300, 400)
Sending Touch (ACTION_UP): (300, 400)
// Sending event #11
Sending Touch (ACTION_DOWN): (10, 20)
Sending Touch (ACTION_UP): (10, 20)
"""

        result = parse_fastbot_log_text(text)

        self.assertEqual(3, result["event_count"])
        self.assertEqual(
            [10, 10, 11],
            [event["engine_event_number"] for event in result["events"]],
        )
        self.assertEqual(
            ["com.example/.MainActivity"] * 3,
            [event["activity"] for event in result["events"]],
        )
        self.assertEqual("swipe", result["events"][0]["action"])
        self.assertEqual("click", result["events"][1]["action"])
        self.assertEqual("click", result["events"][2]["action"])


if __name__ == "__main__":
    unittest.main()
