import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main


class DeviceConcurrencyTests(unittest.TestCase):
    def test_scheduler_uses_requested_concurrency_and_available_devices(self):
        serials = ["serial-%d" % i for i in range(12)]
        for requested, expected in [(12, 12), (3, 3), (100, 12)]:
            with self.subTest(requested=requested), tempfile.TemporaryDirectory() as temporary:
                messages = queue.Queue()
                counts = {"active": 0, "peak": 0}

                class Process:
                    def __init__(self, target, args, name):
                        self.serial = args[0]
                        self.pid = None
                        self.exitcode = 0
                        self.joined = False

                    def start(self):
                        self.pid = 123
                        counts["active"] += 1
                        counts["peak"] = max(counts["peak"], counts["active"])
                        messages.put({"device_serial": self.serial, "status": "completed",
                                      "resume_state": "completed", "coverage_status": "complete"})

                    def is_alive(self):
                        return False

                    def join(self, timeout=None):
                        if not self.joined:
                            counts["active"] -= 1
                            self.joined = True

                    def close(self):
                        pass

                context = SimpleNamespace(Event=threading.Event, Queue=lambda: messages, Process=Process)
                config = {"app": {"package_name": "com.example.sample"},
                          "paths": {"reports_dir": str(Path(temporary) / "reports")},
                          "parallel": {"max_workers": requested}, "resume": {"enabled": False}}
                with patch.object(main.mp, "get_context", return_value=context), patch.object(
                    main.DeviceManager, "is_device_ready", return_value=True
                ):
                    results, interrupted = main.run_devices(
                        serials, config, run_id="concurrency-test",
                        device_states={serial: {"adb_state": "device"} for serial in serials},
                    )
                self.assertFalse(interrupted)
                self.assertEqual(expected, counts["peak"])
                self.assertTrue(all(results[serial]["status"] == "completed" for serial in serials))
