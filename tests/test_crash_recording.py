import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.executor import TestExecutor as Executor
import main


class _RecordingProcess:
    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return self.returncode

    def terminate(self):
        self.returncode = 0


class CrashRecordingTests(unittest.TestCase):
    def _executor(self, temporary):
        return Executor(
            "offline-device",
            "com.example.app",
            {"_report_dir": str(Path(temporary) / "report")},
        )

    def test_screen_record_command_converts_mbps_to_bits_per_second(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            executor.supports_screen_record = Mock(return_value=True)
            executor._run_adb = Mock(
                return_value=SimpleNamespace(
                    returncode=0, stdout="1234\n", stderr=""
                )
            )
            with patch("core.executor.subprocess.Popen", return_value=process) as popen:
                executor.start_screen_record(
                    str(Path(temporary) / "segment.mp4"), 15, bitrate=4
                )

        command = popen.call_args.args[0]
        bitrate_index = command.index("--bit-rate")
        self.assertEqual("4000000", command[bitrate_index + 1])

    def test_stop_finalizes_recording_before_pulling_remote_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            local_path = Path(temporary) / "segment.mp4"
            sequence = []
            executor._screen_records[id(process)] = (
                "/sdcard/segment.mp4",
                local_path,
                "1234",
            )
            executor._screen_processes[id(process)] = process

            def run_adb(args, **_kwargs):
                if args[0] == "shell" and "kill -INT" in args[-1]:
                    self.assertNotIn("while", args[-1])
                    sequence.append("remote_interrupt")
                    process.returncode = 0
                elif args[0] == "pull":
                    sequence.append("pull")
                    Path(args[-1]).write_bytes(b"finalized recording")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            executor._run_adb = run_adb
            self.assertTrue(executor.stop_screen_record(process))
            self.assertEqual(b"finalized recording", local_path.read_bytes())

        self.assertEqual(["remote_interrupt", "pull"], sequence)

    def test_failed_remote_finalization_preserves_recording_for_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            metadata = ("/sdcard/segment.mp4", Path(temporary) / "segment.mp4", "1234")
            executor._screen_records[id(process)] = metadata
            executor._stop_remote_screen_record = Mock(return_value=False)
            executor._run_adb = Mock()

            self.assertFalse(executor.stop_screen_record(process))

        self.assertEqual(metadata, executor._screen_records[id(process)])
        self.assertFalse(
            any(call.args[0][0] == "pull" for call in executor._run_adb.call_args_list)
        )

    def test_unknown_remote_pid_never_pulls_an_unfinalized_recording(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            metadata = (
                "/sdcard/segment.mp4",
                Path(temporary) / "segment.mp4",
                None,
            )
            executor._screen_records[id(process)] = metadata
            executor._find_remote_screen_record_pid = Mock(return_value=None)
            executor._wait_screen_record_exit = Mock(return_value=False)
            commands = []

            def run_adb(args, **_kwargs):
                commands.append(args)
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            executor._run_adb = run_adb

            self.assertFalse(executor.stop_screen_record(process))

        self.assertEqual(metadata, executor._screen_records[id(process)])
        self.assertEqual(2, len(commands))
        self.assertIn("pkill -INT -f", commands[0][-1])
        self.assertIn("pkill -TERM -f", commands[1][-1])
        self.assertFalse(any(command[0] == "pull" for command in commands))

    def test_exited_adb_client_does_not_pull_without_a_finalized_recording(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            process.returncode = 1
            executor._screen_records[id(process)] = (
                "/sdcard/segment.mp4", Path(temporary) / "segment.mp4", None,
            )
            executor._find_remote_screen_record_pid = Mock(return_value="")
            executor._run_adb = Mock()
            self.assertFalse(executor.stop_screen_record(process))
            executor._run_adb.assert_not_called()

    def test_missing_binary_is_cached_and_warned_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            executor._run_adb = Mock(
                return_value=SimpleNamespace(returncode=0, stdout="UNSUPPORTED\n")
            )
            with self.assertLogs("core.executor", "WARNING") as logs:
                for _ in range(3):
                    self.assertFalse(executor.start_screen_recording_ring(
                        str(Path(temporary) / "ring"), {"enabled": True}
                    ))
            executor._run_adb.assert_called_once()
            self.assertEqual(1, len(logs.output))

    def test_huawei_tny_al00_uses_bundled_screenrecord_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            executor._run_adb = Mock(side_effect=[
                SimpleNamespace(returncode=0, stdout="HUAWEI_FALLBACK\n", stderr=""),
                SimpleNamespace(returncode=0, stdout="MISSING\n", stderr=""),
                SimpleNamespace(returncode=0, stdout="1 file pushed\n", stderr=""),
                SimpleNamespace(returncode=0, stdout="", stderr=""),
                SimpleNamespace(returncode=0, stdout="READY\n", stderr=""),
            ])
            self.assertTrue(executor.supports_screen_record())
            self.assertTrue(executor._screen_record_fallback_active)
            calls = executor._run_adb.call_args_list
            self.assertEqual(5, len(calls))
            self.assertEqual("push", calls[2].args[0][0])
            self.assertEqual(
                str(executor.HUAWEI_SCREEN_RECORD_FALLBACK_ASSET), calls[2].args[0][1]
            )
            self.assertEqual(
                "/data/local/tmp/screenrecord", calls[2].args[0][2]
            )

            process = _RecordingProcess()
            executor._find_remote_screen_record_pid = Mock(return_value="")
            with patch("core.executor.subprocess.Popen", return_value=process) as popen:
                executor.start_screen_record(
                    str(Path(temporary) / "segment.mp4"), 15, bitrate=4
                )
            command = popen.call_args.args[0]
            self.assertEqual("/data/local/tmp/screenrecord", command[4])

    def test_huawei_fallback_binary_already_present_skips_push(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            executor._run_adb = Mock(side_effect=[
                SimpleNamespace(returncode=0, stdout="HUAWEI_FALLBACK\n", stderr=""),
                SimpleNamespace(returncode=0, stdout="READY\n", stderr=""),
            ])
            self.assertTrue(executor.supports_screen_record())
            self.assertTrue(executor._screen_record_fallback_active)
            self.assertEqual(2, executor._run_adb.call_count)

    def test_huawei_fallback_without_asset_is_unavailable(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            executor._run_adb = Mock(side_effect=[
                SimpleNamespace(returncode=0, stdout="HUAWEI_FALLBACK\n", stderr=""),
                SimpleNamespace(returncode=0, stdout="MISSING\n", stderr=""),
            ])
            with patch.object(
                executor,
                "HUAWEI_SCREEN_RECORD_FALLBACK_ASSET",
                Path(temporary) / "does-not-exist",
            ):
                self.assertFalse(executor.supports_screen_record())
            self.assertFalse(executor._screen_record_fallback_active)

    def test_unreachable_device_is_not_cached_as_unsupported(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            executor._run_adb = Mock(side_effect=[
                SimpleNamespace(returncode=1, stdout="", stderr="device offline"),
                SimpleNamespace(returncode=0, stdout="SUPPORTED\n"),
            ])
            self.assertFalse(executor.supports_screen_record())
            self.assertTrue(executor.supports_screen_record())
            self.assertTrue(executor.supports_screen_record())
            self.assertEqual(2, executor._run_adb.call_count)

    def test_failed_segment_is_retried_on_schedule_without_blocking_next_phase(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            first, second = _RecordingProcess(), _RecordingProcess()
            now = 100.0
            stop = Mock(return_value=False)
            executor.stop_screen_record = stop
            executor._stop_remote_screen_record = Mock(return_value=True)
            ring = Path(temporary) / "ring"

            def start(path, _seconds, bitrate):
                process = first if not executor._screen_records else second
                executor._screen_records[id(process)] = ("remote", Path(path), "123")
                return process

            def retry_due_segments():
                with executor._screen_record_ring_lock:
                    pull = executor._retry_pending_screen_recording_locked(now)
                if pull is not None:
                    pull.join(timeout=3)
                    self.assertFalse(pull.is_alive())

            with patch.object(executor, "start_screen_record", side_effect=start), patch.object(
                executor, "_screen_recording_ring_worker"
            ), patch("core.executor.time.monotonic", side_effect=lambda: now):
                options = {"enabled": True}
                self.assertTrue(executor.start_screen_recording_ring(str(ring), options))
                executor._record_pressure_stop_intent = Mock()
                executor.mark_stall_recovery_stop_requested()
                self.assertTrue(executor._screen_record_ring_stop_event.is_set())
                executor.stop_screen_recording_ring()
                executor.stop_screen_recording_ring()
                stop.assert_called_once_with(first)

                self.assertTrue(executor.start_screen_recording_ring(str(ring), options))
                self.assertIs(second, executor._screen_record_ring_process)
                now += 9
                retry_due_segments()
                stop.assert_called_once_with(first)
                now += 1
                retry_due_segments()
                self.assertEqual(2, stop.call_count)
                now += 29
                retry_due_segments()
                self.assertEqual(2, stop.call_count)
                now += 1
                retry_due_segments()
                self.assertEqual(3, stop.call_count)
                self.assertNotIn(id(first), executor._screen_records)
                self.assertNotIn(id(first), executor._screen_record_pending)
                self.assertIs(second, executor._screen_record_ring_process)

    def test_worker_backs_off_after_early_exit_then_starts_new_segment(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            stop_event = threading.Event()
            first = _RecordingProcess()
            first.returncode = 1
            executor._screen_record_ring_process = first
            executor._screen_record_ring_started_at = 100.0
            executor._screen_records[id(first)] = (
                "remote", Path(temporary) / "segment.mp4", None,
            )
            executor.stop_screen_record = Mock(return_value=False)
            executor._find_remote_screen_record_pid = Mock(return_value="")
            executor._start_screen_recording_segment_locked = Mock()
            now = 101.0
            with patch("core.executor.time.monotonic", side_effect=lambda: now):
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)
                executor._start_screen_recording_segment_locked.assert_not_called()
                self.assertFalse(stop_event.is_set())
                self.assertNotIn(id(first), executor._screen_record_pending)
                executor.stop_screen_record.assert_not_called()
                now = 103.0
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)
                executor._start_screen_recording_segment_locked.assert_called_once()

    def test_ring_rotates_after_natural_exit_without_remote_stop(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            stop_event = threading.Event()
            process = _RecordingProcess()
            process.returncode = 0
            executor._screen_record_ring_process = process
            executor._screen_record_ring_started_at = 100.0
            executor._screen_record_ring_segment_seconds = 15
            executor._screen_records[id(process)] = (
                "/sdcard/segment.mp4", Path(temporary) / "segment.mp4", None,
            )
            executor._stop_remote_screen_record = Mock()
            executor._start_screen_recording_segment_locked = Mock(return_value=True)
            executor._retry_pending_screen_recording_locked = Mock()

            with patch("core.executor.time.monotonic", return_value=115.2):
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)

        executor._stop_remote_screen_record.assert_not_called()
        executor._start_screen_recording_segment_locked.assert_called_once()

    def test_ring_waits_for_rotate_grace_before_forcing_stop(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            stop_event = threading.Event()
            process = _RecordingProcess()
            executor._screen_record_ring_process = process
            executor._screen_record_ring_started_at = 100.0
            executor._screen_record_ring_segment_seconds = 15
            executor._screen_records[id(process)] = (
                "/sdcard/segment.mp4", Path(temporary) / "segment.mp4", "1234",
            )
            executor._stop_remote_screen_record = Mock(return_value=False)
            executor._retry_pending_screen_recording_locked = Mock()

            with patch("core.executor.time.monotonic", return_value=116.0):
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)
            executor._stop_remote_screen_record.assert_not_called()

            with patch("core.executor.time.monotonic", return_value=121.0):
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)

        executor._stop_remote_screen_record.assert_called_once()

    def test_ring_stop_failure_keeps_recorder_without_deferring_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            stop_event = threading.Event()
            process = _RecordingProcess()
            executor._screen_record_ring_process = process
            executor._screen_record_ring_started_at = 100.0
            executor._screen_record_ring_segment_seconds = 15
            executor._screen_records[id(process)] = (
                "/sdcard/segment.mp4", Path(temporary) / "segment.mp4", "1234",
            )
            executor._stop_remote_screen_record = Mock(return_value=False)
            executor._start_screen_recording_segment_locked = Mock(return_value=True)
            executor._retry_pending_screen_recording_locked = Mock()
            executor._screen_record_next_start = 0.0

            with patch("core.executor.time.monotonic", return_value=121.0):
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)
            self.assertIs(process, executor._screen_record_ring_process)
            self.assertEqual(0.0, executor._screen_record_next_start)
            self.assertEqual(0.0, executor._screen_record_start_delay)
            executor._start_screen_recording_segment_locked.assert_not_called()

            process.returncode = 0
            with patch("core.executor.time.monotonic", return_value=122.0):
                with executor._screen_record_ring_lock:
                    executor._screen_recording_ring_step_locked(stop_event)

        executor._start_screen_recording_segment_locked.assert_called_once()

    def test_stop_remote_screen_record_waits_for_host_adb_client_poll(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            commands = []

            def run_adb(args, **_kwargs):
                commands.append(args)
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            def finish_after_poll(_seconds):
                process.returncode = 0

            executor._run_adb = run_adb
            with patch("core.executor.time.sleep", side_effect=finish_after_poll):
                stopped = executor._stop_remote_screen_record(
                    "1234", "/sdcard/segment.mp4", process
                )

        self.assertTrue(stopped)
        self.assertEqual(1, len(commands))
        self.assertIn("kill -INT 1234", commands[0][-1])
        self.assertNotIn("while", commands[0][-1])

    def test_missing_remote_pid_uses_path_scoped_pkill_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            remote_path = "/sdcard/app_press_test_offline-device_unique.mp4"
            local_path = Path(temporary) / "segment.mp4"
            executor._screen_records[id(process)] = (remote_path, local_path, None)
            executor._screen_record_segment_times[local_path] = (100.0, None)
            executor._find_remote_screen_record_pid = Mock(return_value="")
            commands = []

            def run_adb(args, **_kwargs):
                commands.append(args)
                if "pkill -INT -f" in args[-1]:
                    process.returncode = 0
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            executor._run_adb = run_adb
            stopped, ready_to_pull = executor._finalize_screen_record_locked(process)

        self.assertTrue(stopped)
        self.assertTrue(ready_to_pull)
        self.assertIn("pkill -INT -f", commands[0][-1])
        self.assertIn(remote_path, commands[0][-1])

    def test_successful_exit_without_remote_pid_is_already_finalized(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            process.returncode = 0
            local_path = Path(temporary) / "segment.mp4"
            executor._screen_records[id(process)] = ("remote", local_path, None)
            executor._stop_remote_screen_record = Mock()

            stopped, ready_to_pull = executor._finalize_screen_record_locked(process)

        self.assertTrue(stopped)
        self.assertTrue(ready_to_pull)
        executor._stop_remote_screen_record.assert_not_called()

    def test_stall_recovery_starts_a_fresh_recording_in_the_next_pressure_phase(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            state = SimpleNamespace(
                device_serial=executor.device_serial,
                package_name=executor.package_name,
                get_device=object,
            )
            mutex = SimpleNamespace(acquire=Mock(return_value=True), release=Mock(return_value=True))
            history = []
            recordings = []

            def start_recording(path, _seconds, bitrate):
                process = _RecordingProcess()
                recordings.append(process)
                history.append("start recording")
                executor._screen_records[id(process)] = ("remote", Path(path), "123")
                return process

            def stop_recording(process):
                history.append("finalize recording")
                return False

            def recover(trajectory, *_args, **_kwargs):
                history.append("recover target app")
                self.assertIsNone(executor._screen_record_ring_process)
                self.assertIn(id(recordings[0]), executor._screen_record_pending)
                trajectory["stall_recovery"] = {"success": True}

            def wait_for_pressure(*_args, **_kwargs):
                if len(recordings) == 1:
                    executor.mark_stall_recovery_stop_requested()
                    return main._WAIT_STALL_RECOVERY
                return main._WAIT_COMPLETED

            executor.start_screen_record = start_recording
            executor.stop_screen_record = Mock(side_effect=stop_recording)
            executor._stop_remote_screen_record = Mock(return_value=True)
            executor.start_logcat_collection = Mock(return_value=object())
            executor.stop_logcat_collection = Mock(return_value=True)
            executor.start_fastbot = Mock(return_value=_RecordingProcess())
            executor.stop_fastbot = Mock(return_value=True)
            executor.collect_trajectory = Mock(return_value={})
            executor.collect_fastbot_statistics = Mock(return_value={})
            executor._record_pressure_stop_intent = Mock()
            config = {
                "screen_recording": {"enabled": True},
                "test": {"fastbot_duration_minutes": 1, "fastbot_throttle_ms": 1},
            }
            with patch.object(executor, "_screen_recording_ring_worker"), patch.object(
                main, "_wait_for_fastbot", side_effect=wait_for_pressure
            ), patch.object(main, "_invoke_stall_recovery", side_effect=recover):
                main._run_fastbot_phase(state, executor, mutex, config, executor.report_dir, 1)

            self.assertEqual(
                ["start recording", "finalize recording", "recover target app",
                 "start recording", "finalize recording"],
                history,
            )
            self.assertEqual([unittest.mock.call(p) for p in recordings],
                             executor.stop_screen_record.call_args_list)

    def test_failed_pull_is_retried_without_resignaling_the_stopped_process(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            local_path = Path(temporary) / "segment.mp4"
            executor._screen_records[id(process)] = ("remote", local_path, "123")
            executor._stop_remote_screen_record = Mock(return_value=True)

            def run_adb(args, **_kwargs):
                if args[0] == "pull":
                    Path(args[-1]).write_bytes(b"interrupted" if not ready else b"recording")
                return SimpleNamespace(returncode=0 if ready else 1, stderr="device offline")

            executor._run_adb = run_adb
            ready = False
            self.assertFalse(executor.stop_screen_record(process))
            self.assertFalse(local_path.exists())
            self.assertFalse(local_path.with_suffix(".mp4.part").exists())
            ready = True
            self.assertTrue(executor.stop_screen_record(process))
            self.assertEqual(b"recording", local_path.read_bytes())
            executor._stop_remote_screen_record.assert_called_once()

    def test_slow_failed_pull_does_not_block_two_successive_rotations(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            started = []
            finalized = []
            pull_started = threading.Event()
            finish_pull = threading.Event()
            pull_failed = threading.Event()
            rotated_again = threading.Event()

            def start(path, _seconds, bitrate):
                process = _RecordingProcess()
                remote = "/sdcard/" + Path(path).name
                executor._screen_records[id(process)] = (remote, Path(path), "123")
                started.append(process)
                return process

            def stop_remote(_pid, remote, _process):
                finalized.append(remote)
                return True

            def run_adb(args, **_kwargs):
                if args[:2] == ["pull", "/sdcard/segment_000001.mp4"]:
                    pull_started.set()
                    if not finish_pull.wait(3):
                        raise RuntimeError("test did not release the mocked pull")
                    pull_failed.set()
                    return SimpleNamespace(returncode=1, stderr="device offline")
                if args[0] == "pull":
                    Path(args[-1]).write_bytes(b"complete segment")
                return SimpleNamespace(returncode=0)

            executor.start_screen_record = start
            executor._stop_remote_screen_record = stop_remote
            executor._run_adb = Mock(side_effect=run_adb)
            with patch.object(executor, "_screen_recording_ring_worker"):
                self.assertTrue(executor.start_screen_recording_ring(
                    str(Path(temporary) / "ring"), {"enabled": True}
                ))
            first_rotation = threading.Thread(
                target=executor.rotate_screen_recording_ring, daemon=True
            )

            def rotate_again():
                executor.rotate_screen_recording_ring()
                rotated_again.set()

            second_rotation = threading.Thread(target=rotate_again, daemon=True)
            first_rotation.start()
            try:
                self.assertTrue(pull_started.wait(2))
                self.assertEqual(["/sdcard/segment_000001.mp4"], finalized)
                self.assertEqual(2, len(started))
                second_rotation.start()
                self.assertTrue(rotated_again.wait(2))
                self.assertEqual(3, len(started))
                self.assertFalse(pull_failed.is_set())
            finally:
                finish_pull.set()
                first_rotation.join(3)
                if second_rotation.ident is not None:
                    second_rotation.join(3)
                executor.stop_screen_recording_ring()

            self.assertTrue(pull_failed.is_set())
            self.assertIn(id(started[0]), executor._screen_record_pending)
            self.assertNotIn(
                ["shell", "rm", "-f", "/sdcard/segment_000001.mp4"],
                [call.args[0] for call in executor._run_adb.call_args_list],
            )

    def test_unconfirmed_remote_exit_keeps_the_same_recorder(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            process = _RecordingProcess()
            executor._screen_record_ring_process = process
            executor._screen_record_ring_stop_event = threading.Event()
            executor._screen_records[id(process)] = (
                "/sdcard/segment.mp4", Path(temporary) / "segment.mp4", "123",
            )
            executor._stop_remote_screen_record = Mock(return_value=False)
            executor.start_screen_record = Mock()
            executor.stop_screen_record = Mock()
            self.assertFalse(executor.rotate_screen_recording_ring())
            self.assertIs(process, executor._screen_record_ring_process)
            executor.start_screen_record.assert_not_called()
            executor.stop_screen_record.assert_not_called()

    def test_crash_page_stays_visible_until_recording_deadline(self):
        elapsed, probes = self._run_phase_with_recording(
            main._WAIT_CRASH,
            lambda _now: "com.example.app/.AhzyCrashActivity",
        )
        self.assertEqual(6.0, elapsed)
        self.assertEqual([index / 2 for index in range(12)], probes)

    def test_crash_page_return_to_main_stops_recording_early(self):
        elapsed, probes = self._run_phase_with_recording(
            main._WAIT_CRASH,
            lambda now: (
                "com.example.app/.AhzyCrashActivity" if now < 1.0
                else "com.example.app/.MainActivity"
            ),
        )
        self.assertEqual(2.5, elapsed)
        self.assertIn(1.0, probes)

    def test_pressure_log_crash_keeps_recording_after_pressure_stops(self):
        elapsed, _probes = self._run_phase_with_recording(
            main._WAIT_COMPLETED,
            lambda _now: "com.example.app/.MainActivity",
            page_log="// the top activity is com.example.app/.AhzyCrashActivity\n",
        )
        self.assertEqual(1.5, elapsed)

    def test_splash_still_in_foreground_after_logcat_crash_does_not_stop_early(self):
        elapsed, _probes = self._run_phase_with_recording(
            main._WAIT_CRASH,
            lambda now: (
                "com.example.app/.SplashActivity" if now < 3.0
                else "com.bbk.launcher2/.Launcher"
            ),
        )
        self.assertEqual(4.5, elapsed)

    def test_final_logcat_crash_keeps_recording_when_pressure_has_ended(self):
        elapsed, _probes = self._run_phase_with_recording(
            main._WAIT_COMPLETED,
            lambda _now: None,
            crash_log=(
                "12-17 04:43:41.000 E/AndroidRuntime: FATAL EXCEPTION: main\n"
                "E/AndroidRuntime: Process: com.example.app, PID: 42\n"
                "E/AndroidRuntime: java.lang.RuntimeException: simulated crash\n"
                "E/AndroidRuntime:     at com.example.app.MainActivity.onCreate(MainActivity.java:7)\n"
            ),
        )
        self.assertEqual(6.0, elapsed)

    def test_process_exit_still_stops_recording_immediately(self):
        elapsed, probes = self._run_phase_with_recording(
            main._WAIT_PROCESS_EXIT, lambda _now: None
        )
        self.assertEqual(0, elapsed)
        self.assertEqual([], probes)

    def _run_phase_with_recording(self, outcome, component_at, *, page_log="", crash_log=""):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            state = SimpleNamespace(
                device_serial=executor.device_serial,
                package_name=executor.package_name,
                get_device=object,
            )
            mutex = SimpleNamespace(acquire=Mock(return_value=True), release=Mock())
            executor.start_screen_recording_ring = Mock(return_value=True)
            executor.start_logcat_collection = Mock(return_value=object())
            executor.stop_logcat_collection = Mock(return_value=True)
            executor.start_fastbot = Mock(return_value=_RecordingProcess())
            executor.collect_trajectory = Mock(return_value={})
            executor.collect_fastbot_statistics = Mock(return_value={})
            executor._run_adb = Mock(side_effect=AssertionError("unexpected ADB"))
            executor._pressure_stop_verified = True
            elapsed = 0.0
            probes = []
            stopped = []

            def stop_pressure(_process):
                if page_log:
                    (executor.report_dir / "fastbot.log").write_text(page_log, encoding="utf-8")
                if crash_log:
                    (executor.report_dir / "logcat.log").write_text(crash_log, encoding="utf-8")
                return True

            def inspect_foreground(budget):
                self.assertLessEqual(budget, 0.5)
                self.assertEqual([], stopped)
                probes.append(elapsed)
                return component_at(elapsed)

            def sleep(seconds):
                nonlocal elapsed
                elapsed += seconds

            executor.stop_fastbot = Mock(side_effect=stop_pressure)
            executor._foreground_component_probe = inspect_foreground
            executor.stop_screen_recording_ring = Mock(side_effect=lambda: stopped.append(elapsed))
            config = {
                "screen_recording": {"enabled": True},
                "test": {"fastbot_duration_minutes": 1, "fastbot_throttle_ms": 1},
            }
            with patch.object(main, "_wait_for_fastbot", return_value=outcome), patch(
                "main.time.monotonic", side_effect=lambda: elapsed
            ), patch("main.time.sleep", side_effect=sleep):
                main._run_fastbot_phase_once(
                    state, executor, mutex, config, executor.report_dir, 1
                )
            executor.stop_screen_recording_ring.assert_called_once_with()
            return stopped[0], probes

    def test_rotation_retains_only_configured_segments(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            processes = [_RecordingProcess() for _ in range(3)]
            paths = []

            def start_record(path, _seconds, bitrate=None):
                process = processes.pop(0)
                paths.append(Path(path))
                executor._screen_records[id(process)] = (Path(path).name, Path(path), "123")
                return process

            def run_adb(args, **_kwargs):
                if args[0] == "pull":
                    Path(args[-1]).write_bytes(b"complete segment")
                return SimpleNamespace(returncode=0)

            executor.start_screen_record = start_record
            executor._stop_remote_screen_record = Mock(return_value=True)
            executor._run_adb = Mock(side_effect=run_adb)
            with patch.object(executor, "_screen_recording_ring_worker"), patch(
                "core.executor.shutil.which", return_value=None
            ):
                self.assertTrue(
                    executor.start_screen_recording_ring(
                        str(Path(temporary) / "ring"),
                        {
                            "enabled": True,
                            "segment_seconds": 15,
                            "keep_segments": 2,
                            "bitrate": 4,
                        },
                    )
                )
                self.assertTrue(executor.rotate_screen_recording_ring())
                self.assertTrue(executor.rotate_screen_recording_ring())
                evidence = executor.collect_screen_recording_evidence(
                    str(Path(temporary) / "evidence")
                )
            self.assertEqual(3, len(paths))
            self.assertEqual(2, len(evidence))
            self.assertEqual(
                {"screen_record_segment_01", "screen_record_segment_02"},
                set(evidence),
            )
            self.assertTrue(all(Path(path).is_file() for path in evidence.values()))
            self.assertFalse(paths[0].exists())

    def test_capture_keeps_source_segments_when_ffmpeg_is_unavailable(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            source_paths = self._source_segments(temporary, executor)
            with patch("core.executor.shutil.which", return_value=None):
                artifacts = executor.collect_screen_recording_evidence(
                    str(Path(temporary) / "failure")
                )
            self.assertEqual(2, len(source_paths))
            self.assertEqual(
                {"screen_record_segment_01", "screen_record_segment_02"},
                set(artifacts),
            )
            self.assertTrue(all(Path(path).is_file() for path in artifacts.values()))

    def test_capture_merges_segments_when_ffmpeg_is_available(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            self._source_segments(temporary, executor)

            def run_ffmpeg(command, **_kwargs):
                Path(command[-1]).write_bytes(b"merged recording data over 24 bytes")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("core.executor.shutil.which", return_value="ffmpeg"), patch(
                "core.executor.subprocess.run", side_effect=run_ffmpeg
            ) as run:
                artifacts = executor.collect_screen_recording_evidence(
                    str(Path(temporary) / "failure")
                )
            self.assertIn("screen_record", artifacts)
            self.assertIn("screen_record_segment_01", artifacts)
            self.assertEqual("-c", run.call_args.args[0][-3])
            self.assertEqual("copy", run.call_args.args[0][-2])
            self.assertTrue(Path(artifacts["screen_record"]).is_file())

    def test_evidence_warns_when_the_latest_segment_mtime_is_stale(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            segments = self._source_segments(temporary, executor)
            detected = datetime(2026, 12, 17, 4, 43, 41, tzinfo=timezone.utc)
            for age, segment in zip((3615, 3600), segments):
                timestamp = detected.timestamp() - age
                os.utime(segment, (timestamp, timestamp))
            with patch("core.executor.shutil.which", return_value=None):
                artifacts = executor.collect_screen_recording_evidence(
                    str(Path(temporary) / "failure"), detected_at=detected.isoformat()
                )
            manifest = json.loads(
                Path(artifacts["screen_recording_manifest"]).read_text(encoding="utf-8")
            )
            self.assertEqual(3600, manifest["seconds_since_latest_segment"])
            self.assertIn("录屏可能未覆盖崩溃画面", manifest["warning"])
            self.assertEqual(
                "2026-12-17T03:43:41+00:00", manifest["segments"][-1]["ended_at"]
            )

    def test_evidence_freshness_uses_recorded_end_instead_of_download_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            executor = self._executor(temporary)
            segments = self._source_segments(temporary, executor)
            detected = datetime(2026, 12, 17, 4, 43, 41, tzinfo=timezone.utc)
            for age, segment in zip((20, 5), segments):
                end = detected.timestamp() - age
                executor._screen_record_segment_times[segment] = (end - 15, end)
                os.utime(segment, (detected.timestamp(), detected.timestamp()))
            with patch("core.executor.shutil.which", return_value=None):
                artifacts = executor.collect_screen_recording_evidence(
                    str(Path(temporary) / "failure"), detected_at=detected.isoformat()
                )
            manifest = json.loads(
                Path(artifacts["screen_recording_manifest"]).read_text(encoding="utf-8")
            )
            self.assertEqual(5, manifest["seconds_since_latest_segment"])
            self.assertEqual("", manifest["warning"])
            self.assertEqual("2026-12-17T04:43:21+00:00", manifest["segments"][-1]["started_at"])

    def test_runtime_failure_capture_persists_recording_artifacts_without_restarting(self):
        with tempfile.TemporaryDirectory() as temporary:
            report_dir = Path(temporary) / "report"
            segment = report_dir / "screen_record_segment_01.mp4"
            segment.parent.mkdir(parents=True)
            segment.write_bytes(b"complete recording segment")

            class StateManager:
                package_name = "com.example.app"

                @staticmethod
                def get_device():
                    return object()

            class Mutex:
                @staticmethod
                def acquire(_tool, _device):
                    return False

            executor = SimpleNamespace(
                collect_screen_recording_evidence=Mock(
                    return_value={"screen_record_segment_01": str(segment)}
                )
            )
            evidence = main._capture_runtime_failure_evidence(
                StateManager(),
                executor,
                Mutex(),
                report_dir,
                1,
                1,
                {"exception_type": "RuntimeException"},
                {"events": []},
                "FATAL EXCEPTION",
                "Fastbot tail",
            )

        executor.collect_screen_recording_evidence.assert_called_once_with(
            str(report_dir / "runtime_failures" / "cycle_001" / "phase_001" / "screen_recording"),
        )
        self.assertEqual(
            str(segment), evidence["artifacts"]["screen_record_segment_01"]
        )

    @staticmethod
    def _source_segments(temporary, executor):
        ring_dir = Path(temporary) / "ring"
        ring_dir.mkdir()
        paths = []
        for index in range(2):
            path = ring_dir / ("segment_%06d.mp4" % (index + 1))
            path.write_bytes(b"segment %d" % index)
            paths.append(path)
        executor._screen_record_ring_segments = paths
        executor._screen_record_ring_keep_segments = 2
        return paths


if __name__ == "__main__":
    unittest.main()
