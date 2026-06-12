import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import monkey_runner


class MonkeyRunnerPureLogicTests(unittest.TestCase):
    def test_expand_login_steps_replaces_username_and_password_placeholders(self):
        config = {
            "username": "demo_user",
            "password": "demo_pass",
            "steps": [
                {"action": "input", "text": "${username}"},
                {"action": "input", "text": "${password}"},
            ],
        }

        steps = monkey_runner.expand_login_steps(config)

        self.assertEqual(steps, [
            {"action": "input", "text": "demo_user"},
            {"action": "input", "text": "demo_pass"},
        ])

    def test_analyze_log_counts_crash_anr_and_fatal_exception(self):
        log_text = """
        normal line
        // CRASH: com.example.app
        ANR in com.example.app
        FATAL EXCEPTION: main
        java.lang.SecurityException: denied
        """

        result = monkey_runner.analyze_log_text(log_text)

        self.assertEqual(result["crash_count"], 1)
        self.assertEqual(result["anr_count"], 1)
        self.assertEqual(result["fatal_count"], 1)
        self.assertEqual(result["security_exception_count"], 1)
        self.assertIs(result["has_exception"], True)

    def test_parse_foreground_package_from_resumed_activity(self):
        dumpsys = """
        mResumedActivity: ActivityRecord{abc u0 com.other.app/.MainActivity t123}
        """

        package_name = monkey_runner.parse_foreground_package(dumpsys)

        self.assertEqual(package_name, "com.other.app")

    def test_parse_completed_events_reads_monkey_summary(self):
        output = """
        :Monkey: seed=123 count=1000
        Events injected: 423
        """

        completed = monkey_runner.parse_completed_events(output, requested_events=1000, return_code=2)

        self.assertEqual(completed, 423)

    def test_parse_completed_events_uses_requested_count_on_clean_exit(self):
        completed = monkey_runner.parse_completed_events("all good", requested_events=1000, return_code=0)

        self.assertEqual(completed, 1000)

    def test_parse_completed_events_returns_zero_on_failed_exit_without_summary(self):
        completed = monkey_runner.parse_completed_events("killed", requested_events=1000, return_code=2)

        self.assertEqual(completed, 0)

    def test_classify_batch_failure_marks_device_offline(self):
        failure = monkey_runner.classify_batch_failure(return_code=1, combined_output="error: device offline", adb_state="offline")

        self.assertEqual(failure, "STOPPED_DEVICE_OFFLINE")

    def test_classify_batch_failure_marks_online_non_zero_exit_as_monkey_killed(self):
        failure = monkey_runner.classify_batch_failure(return_code=1, combined_output="Killed", adb_state="device")

        self.assertEqual(failure, "STOPPED_MONKEY_KILLED")

    def test_should_retry_batch_only_allows_one_retry_for_monkey_killed(self):
        self.assertTrue(monkey_runner.should_retry_batch("STOPPED_MONKEY_KILLED", attempt_number=1, retry_limit=1))
        self.assertFalse(monkey_runner.should_retry_batch("STOPPED_MONKEY_KILLED", attempt_number=2, retry_limit=1))
        self.assertFalse(monkey_runner.should_retry_batch("STOPPED_DEVICE_OFFLINE", attempt_number=1, retry_limit=1))

    def test_ai_analysis_classifies_input_event_eacces_as_device_noise(self):
        log_text = "java.io.IOException: open failed: EACCES (Permission denied) /dev/input/event0"
        analysis = monkey_runner.analyze_log_text(log_text)
        summary = {
            "requested_events": 50000,
            "completed_events": 50000,
            "result": "PASS",
            "foreground_recovery_count": 0,
            "login_failure_count": 0,
            "analysis": analysis,
        }

        ai = monkey_runner.build_ai_analysis(summary)

        self.assertEqual(analysis["io_exception_count"], 1)
        self.assertEqual(analysis["input_event_eacces_count"], 1)
        self.assertIn("设备权限噪声", "\n".join(ai["findings"]))
        self.assertIn("无需修改 App", "\n".join(ai["suggestions"]))
        self.assertFalse(monkey_runner.has_app_stability_exception(analysis))

    def test_ai_analysis_marks_monkey_interrupted_as_harness_failure(self):
        summary = {
            "requested_events": 50000,
            "completed_events": 42000,
            "result": "STOPPED_MONKEY_KILLED_AFTER_RETRY",
            "run_mode": "count",
            "foreground_recovery_count": 1,
            "login_failure_count": 0,
            "analysis": {
                "crash_count": 0,
                "anr_count": 0,
                "fatal_count": 0,
                "security_exception_count": 0,
                "native_crash_count": 0,
                "io_exception_count": 0,
                "input_event_eacces_count": 0,
                "has_exception": False,
                "snippets": [],
            },
        }

        ai = monkey_runner.build_ai_analysis(summary)

        self.assertIn("压测执行器", "\n".join(ai["findings"]))
        self.assertIn("工具链", "\n".join(ai["suggestions"]))
        self.assertEqual(ai["status"], "⚠️ 工具链中断")

    def test_app_stability_exception_detects_crash_as_blocking_issue(self):
        analysis = monkey_runner.analyze_log_text("// CRASH: com.example.app")

        self.assertTrue(monkey_runner.has_app_stability_exception(analysis))

    def test_parser_defaults_support_smoke_and_nightly_profiles(self):
        args = monkey_runner.build_parser().parse_args(["--pkg", "com.example.app"])

        self.assertEqual(args.throttle, 300)
        self.assertEqual(args.batch_size, 1000)
        self.assertEqual(args.count, 50000)
        self.assertIsNone(args.duration_minutes)

    def test_build_profile_key_joins_device_package_and_run_kind(self):
        profile_key = monkey_runner.build_profile_key("ABC123456", "com.demo.app", "nightly")

        self.assertEqual(profile_key, "ABC123456__com.demo.app__nightly")

    def test_parse_adb_devices_output_returns_only_usable_devices(self):
        adb_output = """List of devices attached
ABC123456 device product:husky model:Pixel_8_Pro device:husky transport_id:1
XYZ000000 offline transport_id:2
emulator-5554 device product:sdk_gphone64_x86_64 model:sdk_gphone64_x86_64 device:emu64xa transport_id:3
"""

        devices = monkey_runner.parse_adb_devices_output(adb_output)

        self.assertEqual(devices, [
            {
                "serial": "ABC123456",
                "state": "device",
                "label": "Pixel 8 Pro",
                "raw": "ABC123456 device product:husky model:Pixel_8_Pro device:husky transport_id:1",
            },
            {
                "serial": "emulator-5554",
                "state": "device",
                "label": "sdk gphone64 x86 64",
                "raw": "emulator-5554 device product:sdk_gphone64_x86_64 model:sdk_gphone64_x86_64 device:emu64xa transport_id:3",
            },
        ])

    def test_adb_includes_selected_device_serial_when_provided(self):
        with mock.patch.object(monkey_runner, "run_cmd", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as run_cmd:
            monkey_runner.adb("shell", "getprop", "ro.product.model", device_serial="ABC123456", timeout=45)

        run_cmd.assert_called_once_with(["adb", "-s", "ABC123456", "shell", "getprop", "ro.product.model"], timeout=45)

    def test_profile_path_from_key_uses_workbuddy_profile_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = monkey_runner.resolve_profile_path(
                "ABC123456__com.demo.app__nightly",
                profiles_root=Path(tmpdir),
            )

        self.assertEqual(path, Path(tmpdir) / "ABC123456__com.demo.app__nightly.json")

    def test_save_and_load_profile_roundtrip(self):
        profile = {
            "profile_key": "ABC123456__com.demo.app__nightly",
            "device_serial": "ABC123456",
            "device_label": "Pixel 8 Pro",
            "pkg": "com.demo.app",
            "run_kind": "nightly",
            "duration_minutes": 120,
            "batch_size": 1000,
            "throttle": 300,
            "out_dir": ".workbuddy/monkey_reports",
            "launch": True,
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            profiles_root = Path(tmpdir) / "profiles"
            saved_path = monkey_runner.save_profile(profile, profiles_root=profiles_root)
            loaded = monkey_runner.load_profile(saved_path, profiles_root=profiles_root)

        self.assertEqual(saved_path, profiles_root / "ABC123456__com.demo.app__nightly.json")
        self.assertEqual(loaded, profile)

    def test_merge_config_prefers_explicit_cli_values_over_profile(self):
        profile = {
            "profile_key": "ABC123456__com.demo.app__nightly",
            "device_serial": "ABC123456",
            "pkg": "com.demo.app",
            "run_kind": "nightly",
            "duration_minutes": 120,
            "batch_size": 1000,
            "throttle": 300,
            "out_dir": ".workbuddy/monkey_reports",
            "launch": True,
        }
        defaults = monkey_runner.build_parser().parse_args(["--pkg", "placeholder.pkg"])
        cli_args = monkey_runner.build_parser().parse_args([
            "--pkg", "placeholder.pkg",
            "--profile", "ABC123456__com.demo.app__nightly",
            "--throttle", "500",
        ])

        merged = monkey_runner.merge_args_with_profile(cli_args, profile, defaults)

        self.assertEqual(merged.pkg, "com.demo.app")
        self.assertEqual(merged.device, "ABC123456")
        self.assertEqual(merged.duration_minutes, 120)
        self.assertEqual(merged.throttle, 500)
        self.assertEqual(merged.batch_size, 1000)
        self.assertEqual(merged.out_dir, ".workbuddy/monkey_reports")

    def test_build_report_contains_core_summary_fields(self):
        summary = {
            "package": "com.example.app",
            "start_time": "2026-05-18 23:00:00",
            "end_time": "2026-05-18 23:30:00",
            "duration_seconds": 1800,
            "run_mode": "duration",
            "duration_minutes": 120,
            "requested_events": 50000,
            "completed_events": 50000,
            "batch_size": 1000,
            "throttle": 80,
            "device": "Pixel_Test Android 15",
            "return_code": 0,
            "result": "PASS",
            "login_enabled": True,
            "login_detected_count": 2,
            "login_attempt_count": 2,
            "login_success_count": 2,
            "login_failure_count": 0,
            "foreground_recovery_count": 1,
            "batch_retry_count": 1,
            "failure_snapshot_paths": ["snapshots/batch-001-attempt-1.txt"],
            "analysis": {
                "crash_count": 0,
                "anr_count": 0,
                "fatal_count": 0,
                "security_exception_count": 0,
                "native_crash_count": 0,
                "io_exception_count": 0,
                "input_event_eacces_count": 0,
                "has_exception": False,
                "snippets": [],
            },
            "log_path": "monkey.log",
        }

        report = monkey_runner.build_markdown_report(summary)

        self.assertIn("# Android 稳定性巡检报告", report)
        self.assertIn("com.example.app", report)
        self.assertIn("运行模式", report)
        self.assertIn("目标测试时长", report)
        self.assertIn("完成事件数", report)
        self.assertIn("自动登录成功次数", report)
        self.assertIn("前台拉回次数", report)
        self.assertIn("批次重试次数", report)
        self.assertIn("失败快照", report)
        self.assertIn("## AI 异常分析", report)
        self.assertIn("## 修改建议", report)
        self.assertIn("PASS", report)


class MonkeyRunnerResumeAndRecoveryTests(unittest.TestCase):
    def test_parser_accepts_resume_argument(self):
        args = monkey_runner.build_parser().parse_args([
            "--pkg", "com.example.app",
            "--resume", "C:/tmp/existing-run",
        ])

        self.assertEqual(args.resume, "C:/tmp/existing-run")

    def test_parser_accepts_device_and_profile_arguments(self):
        args = monkey_runner.build_parser().parse_args([
            "--pkg", "com.example.app",
            "--device", "ABC123456",
            "--profile", "ABC123456__com.example.app__nightly",
        ])

        self.assertEqual(args.device, "ABC123456")
        self.assertEqual(args.profile, "ABC123456__com.example.app__nightly")

    def test_save_and_load_run_state_roundtrip(self):
        state = {
            "package": "com.example.app",
            "run_mode": "count",
            "requested_events": 50000,
            "completed_events": 12000,
            "batch_index": 12,
            "last_result": "PASS",
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            monkey_runner.save_run_state(run_dir, state)

            loaded = monkey_runner.load_run_state(run_dir)

        self.assertEqual(loaded, state)

    def test_build_resume_context_uses_saved_progress_for_count_mode(self):
        saved_state = {
            "package": "com.example.app",
            "run_mode": "count",
            "requested_events": 50000,
            "completed_events": 12000,
            "batch_index": 12,
        }
        args = type("Args", (), {
            "pkg": "com.example.app",
            "count": 50000,
            "duration_minutes": None,
            "resume": "C:/tmp/existing-run",
        })()

        context = monkey_runner.build_resume_context(args, saved_state)

        self.assertTrue(context["resume_used"])
        self.assertEqual(context["requested_events"], 50000)
        self.assertEqual(context["completed_events"], 12000)
        self.assertEqual(context["remaining_events"], 38000)
        self.assertEqual(context["batch_index"], 12)

    def test_validate_resume_profile_match_allows_same_target(self):
        profile = {
            "device_serial": "ABC123456",
            "pkg": "com.example.app",
            "run_kind": "nightly",
        }
        saved_state = {
            "package": "com.example.app",
            "device_serial": "ABC123456",
            "run_kind": "nightly",
        }

        monkey_runner.validate_resume_profile_match(saved_state, profile)

    def test_validate_resume_profile_match_rejects_different_target(self):
        profile = {
            "device_serial": "ABC123456",
            "pkg": "com.example.app",
            "run_kind": "nightly",
        }
        saved_state = {
            "package": "com.other.app",
            "device_serial": "XYZ000000",
            "run_kind": "smoke",
        }

        with self.assertRaises(ValueError):
            monkey_runner.validate_resume_profile_match(saved_state, profile)

    def test_attempt_failure_recovery_prefers_reconnect_before_reboot(self):
        counters = {
            "adb_reconnect_count": 0,
            "device_reboot_count": 0,
            "foreground_recovery_count": 0,
            "login_detected_count": 0,
            "login_attempt_count": 0,
            "login_success_count": 0,
            "login_failure_count": 0,
        }
        log_file = mock.Mock()

        with mock.patch.object(monkey_runner, "try_adb_reconnect", return_value=True) as reconnect, \
             mock.patch.object(monkey_runner, "reboot_device_and_wait", return_value=True) as reboot, \
             mock.patch.object(monkey_runner, "wake_device") as wake_device, \
             mock.patch.object(monkey_runner, "launch_package") as launch_package, \
             mock.patch.object(monkey_runner, "ensure_target_foreground", return_value=True) as ensure_foreground, \
             mock.patch.object(monkey_runner, "recover_login_if_needed", return_value=True) as recover_login:
            recovered = monkey_runner.attempt_failure_recovery(
                "com.example.app",
                None,
                counters,
                log_file,
                monkey_runner.RESULT_STOPPED_DEVICE_OFFLINE,
                device_serial="ABC123456",
            )

        self.assertTrue(recovered)
        reconnect.assert_called_once_with(timeout=60, device_serial="ABC123456")
        reboot.assert_not_called()
        wake_device.assert_called_once_with(device_serial="ABC123456")
        launch_package.assert_called_once_with("com.example.app", device_serial="ABC123456")
        ensure_foreground.assert_called_once_with("com.example.app", counters, log_file, device_serial="ABC123456")
        recover_login.assert_called_once_with(None, counters, log_file, device_serial="ABC123456")
        self.assertEqual(counters["adb_reconnect_count"], 1)
        self.assertEqual(counters["device_reboot_count"], 0)

    def test_attempt_failure_recovery_reboots_when_reconnect_fails(self):
        counters = {
            "adb_reconnect_count": 0,
            "device_reboot_count": 0,
            "foreground_recovery_count": 0,
            "login_detected_count": 0,
            "login_attempt_count": 0,
            "login_success_count": 0,
            "login_failure_count": 0,
        }
        log_file = mock.Mock()

        with mock.patch.object(monkey_runner, "try_adb_reconnect", return_value=False) as reconnect, \
             mock.patch.object(monkey_runner, "reboot_device_and_wait", return_value=True) as reboot, \
             mock.patch.object(monkey_runner, "wake_device") as wake_device, \
             mock.patch.object(monkey_runner, "launch_package") as launch_package, \
             mock.patch.object(monkey_runner, "ensure_target_foreground", return_value=True) as ensure_foreground, \
             mock.patch.object(monkey_runner, "recover_login_if_needed", return_value=True) as recover_login:
            recovered = monkey_runner.attempt_failure_recovery(
                "com.example.app",
                None,
                counters,
                log_file,
                monkey_runner.RESULT_STOPPED_DEVICE_OFFLINE,
                device_serial="ABC123456",
            )

        self.assertTrue(recovered)
        reconnect.assert_called_once_with(timeout=60, device_serial="ABC123456")
        reboot.assert_called_once_with(timeout=240, device_serial="ABC123456")
        wake_device.assert_called_once_with(device_serial="ABC123456")
        launch_package.assert_called_once_with("com.example.app", device_serial="ABC123456")
        ensure_foreground.assert_called_once_with("com.example.app", counters, log_file, device_serial="ABC123456")
        recover_login.assert_called_once_with(None, counters, log_file, device_serial="ABC123456")
        self.assertEqual(counters["adb_reconnect_count"], 1)
        self.assertEqual(counters["device_reboot_count"], 1)


if __name__ == "__main__":
    unittest.main()
