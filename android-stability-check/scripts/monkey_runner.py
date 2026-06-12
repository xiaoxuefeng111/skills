import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path


BATCH_RETRY_LIMIT = 1
RESULT_PASS = "PASS"
RESULT_STOPPED_MONKEY_KILLED = "STOPPED_MONKEY_KILLED"
RESULT_STOPPED_MONKEY_KILLED_AFTER_RETRY = "STOPPED_MONKEY_KILLED_AFTER_RETRY"
RESULT_STOPPED_DEVICE_OFFLINE = "STOPPED_DEVICE_OFFLINE"
RESULT_STOPPED_LOGIN_FAILED = "STOPPED_LOGIN_FAILED"
RESULT_FAILED_WITH_APP_EXCEPTION = "FAILED_WITH_APP_EXCEPTION"
EVENTS_INJECTED_PATTERN = re.compile(r"Events injected:\s*(\d+)", re.IGNORECASE)
STATE_FILENAME = "state.json"
DEFAULT_OUT_DIR = ".workbuddy/monkey_reports"
DEFAULT_PROFILES_ROOT = Path(".workbuddy") / "monkey_profiles"

EXCEPTION_PATTERNS = {
    "crash_count": re.compile(r"\bCRASH\b", re.IGNORECASE),
    "anr_count": re.compile(r"\bANR\b", re.IGNORECASE),
    "fatal_count": re.compile(r"FATAL EXCEPTION|\bFATAL\b", re.IGNORECASE),
    "security_exception_count": re.compile(r"SecurityException", re.IGNORECASE),
    "native_crash_count": re.compile(r"native crash|signal \d+|tombstone", re.IGNORECASE),
    "io_exception_count": re.compile(r"IOException|java\.io\.IOException", re.IGNORECASE),
    "input_event_eacces_count": re.compile(r"/dev/input/event\d+.*EACCES|EACCES.*?/dev/input/event\d+", re.IGNORECASE),
}

PROFILE_ARG_TO_KEY = {
    "device": "device_serial",
    "pkg": "pkg",
    "count": "count",
    "duration_minutes": "duration_minutes",
    "batch_size": "batch_size",
    "throttle": "throttle",
    "login_config": "login_config",
    "out_dir": "out_dir",
    "launch": "launch",
}


def now_text():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def safe_name(value):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("_") or "unknown"


def build_profile_key(device_serial, pkg, run_kind):
    return f"{device_serial}__{pkg}__{run_kind}"


def resolve_profile_path(profile_ref, profiles_root=DEFAULT_PROFILES_ROOT):
    root = Path(profiles_root)
    candidate = Path(profile_ref)
    if candidate.suffix.lower() == ".json" or candidate.is_absolute() or len(candidate.parts) > 1:
        return candidate
    return root / f"{profile_ref}.json"


def save_profile(profile, profiles_root=DEFAULT_PROFILES_ROOT):
    profile_data = dict(profile)
    profile_key = profile_data.get("profile_key")
    if not profile_key:
        profile_key = build_profile_key(profile_data["device_serial"], profile_data["pkg"], profile_data["run_kind"])
        profile_data["profile_key"] = profile_key
    path = resolve_profile_path(profile_key, profiles_root=profiles_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_profile(profile_ref, profiles_root=DEFAULT_PROFILES_ROOT):
    path = resolve_profile_path(profile_ref, profiles_root=profiles_root)
    if not path.exists():
        raise FileNotFoundError(f"profile not found: {path}")
    profile = json.loads(path.read_text(encoding="utf-8"))
    required_keys = {"device_serial", "pkg", "run_kind"}
    missing = sorted(required_keys - set(profile))
    if missing:
        raise ValueError(f"profile is invalid, missing fields: {', '.join(missing)}")
    profile.setdefault("profile_key", path.stem)
    return profile


def derive_run_kind(args, profile=None):
    if profile and profile.get("run_kind"):
        return profile["run_kind"]
    if getattr(args, "run_kind", None):
        return args.run_kind
    if getattr(args, "resume", None):
        return "resume"
    duration_minutes = getattr(args, "duration_minutes", None)
    if duration_minutes is not None:
        return "longrun" if float(duration_minutes) >= 360 else "nightly"
    return "smoke"


def merge_args_with_profile(args, profile, defaults):
    merged = argparse.Namespace(**vars(args))
    if profile:
        for arg_name, profile_key in PROFILE_ARG_TO_KEY.items():
            current_value = getattr(merged, arg_name, None)
            default_value = getattr(defaults, arg_name, None)
            if (current_value == default_value or current_value is None) and profile_key in profile:
                setattr(merged, arg_name, profile[profile_key])
        merged.profile_key = profile.get("profile_key")
    else:
        merged.profile_key = getattr(merged, "profile_key", None)
    merged.run_kind = derive_run_kind(merged, profile)
    return merged


def validate_resume_profile_match(saved_state, profile):
    comparisons = [
        ("package", "pkg"),
        ("device_serial", "device_serial"),
        ("run_kind", "run_kind"),
    ]
    for state_key, profile_key in comparisons:
        state_value = saved_state.get(state_key)
        profile_value = profile.get(profile_key)
        if state_value and profile_value and state_value != profile_value:
            raise ValueError(
                f"resume state mismatch for {state_key}: expected {state_value}, got {profile_value}"
            )


def get_state_path(run_dir):
    return Path(run_dir) / STATE_FILENAME


def save_run_state(run_dir, state):
    state_path = get_state_path(run_dir)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return state_path


def load_run_state(run_dir):
    state_path = get_state_path(run_dir)
    if not state_path.exists():
        raise FileNotFoundError(f"resume state not found: {state_path}")
    return json.loads(state_path.read_text(encoding="utf-8"))


def build_resume_context(args, saved_state):
    package_name = saved_state.get("package")
    if package_name and args.pkg and package_name != args.pkg:
        raise ValueError(f"resume package mismatch: expected {package_name}, got {args.pkg}")

    run_mode = saved_state.get("run_mode") or ("duration" if args.duration_minutes else "count")
    completed_events = int(saved_state.get("completed_events", 0) or 0)
    batch_index = int(saved_state.get("batch_index", 0) or 0)
    context = {
        "resume_used": True,
        "run_mode": run_mode,
        "completed_events": completed_events,
        "batch_index": batch_index,
        "requested_events": int(saved_state.get("requested_events", args.count) or 0),
        "duration_minutes": saved_state.get("duration_minutes", args.duration_minutes),
        "remaining_seconds": saved_state.get("remaining_seconds"),
    }
    context["remaining_events"] = max(context["requested_events"] - completed_events, 0) if run_mode == "count" else None
    return context


def build_adb_command(*args, device_serial=None):
    command = ["adb"]
    if device_serial:
        command.extend(["-s", device_serial])
    command.extend(args)
    return command


def run_cmd(args, timeout=120, check=False):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=check)


def adb(*args, device_serial=None, timeout=120):
    return run_cmd(build_adb_command(*args, device_serial=device_serial), timeout=timeout)


def require_adb():
    result = run_cmd(["adb", "version"], timeout=15)
    if result.returncode != 0:
        raise RuntimeError("adb 不可用，请确认已安装 Android platform-tools 并配置到 PATH。")


def parse_adb_devices_output(output_text):
    devices = []
    lines = [line.rstrip() for line in (output_text or "").splitlines() if line.strip()]
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if state != "device":
            continue
        model = next((part.split(":", 1)[1] for part in parts[2:] if part.startswith("model:")), serial)
        label = model.replace("_", " ")
        devices.append({
            "serial": serial,
            "state": state,
            "label": label,
            "raw": line,
        })
    return devices


def get_connected_devices():
    result = adb("devices", "-l", timeout=15)
    return parse_adb_devices_output(result.stdout)


def get_connected_device(device_serial=None):
    devices = get_connected_devices()
    if device_serial:
        for device in devices:
            if device["serial"] == device_serial:
                return device_serial
        raise RuntimeError(f"指定设备不可用：{device_serial}")
    if not devices:
        raise RuntimeError("未检测到可用 Android 设备，请确认设备已连接并授权 adb。")
    return devices[0]["serial"]


def get_adb_state(device_serial=None):
    result = adb("get-state", timeout=15, device_serial=device_serial)
    text = (result.stdout or result.stderr or "").strip()
    if result.returncode == 0 and text:
        return text.splitlines()[-1].strip()
    lowered = text.lower()
    if "offline" in lowered:
        return "offline"
    if "device" in lowered:
        return "device"
    return ""


def wait_for_device_state(expected_state="device", timeout=180, interval=3, device_serial=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if get_adb_state(device_serial=device_serial) == expected_state:
            return True
        time.sleep(interval)
    return get_adb_state(device_serial=device_serial) == expected_state


def try_adb_reconnect(timeout=60, device_serial=None):
    adb("reconnect", timeout=timeout, device_serial=device_serial)
    return wait_for_device_state("device", timeout=timeout, interval=3, device_serial=device_serial)


def reboot_device_and_wait(timeout=240, device_serial=None):
    adb("reboot", timeout=30, device_serial=device_serial)
    time.sleep(10)
    return wait_for_device_state("device", timeout=timeout, interval=5, device_serial=device_serial)


def get_device_info(device_serial=None):
    model = adb("shell", "getprop", "ro.product.model", timeout=15, device_serial=device_serial).stdout.strip()
    version = adb("shell", "getprop", "ro.build.version.release", timeout=15, device_serial=device_serial).stdout.strip()
    sdk = adb("shell", "getprop", "ro.build.version.sdk", timeout=15, device_serial=device_serial).stdout.strip()
    prefix = model or "Unknown"
    if device_serial:
        prefix = f"{prefix} [{device_serial}]"
    return f"{prefix} Android {version or '?'} (SDK {sdk or '?'})"


def ensure_package_installed(package_name, device_serial=None):
    result = adb("shell", "pm", "path", package_name, timeout=30, device_serial=device_serial)
    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError(f"目标包名未安装或不可访问：{package_name}")


def wake_device(device_serial=None):
    adb("shell", "input", "keyevent", "224", timeout=15, device_serial=device_serial)
    time.sleep(0.5)
    adb("shell", "input", "keyevent", "82", timeout=15, device_serial=device_serial)


def launch_package(package_name, device_serial=None):
    adb(
        "shell", "monkey", "-p", package_name, "-c", "android.intent.category.LAUNCHER", "1",
        timeout=30,
        device_serial=device_serial,
    )
    time.sleep(2)


def parse_foreground_package(dumpsys_text):
    patterns = [
        r"mResumedActivity:.*?\s([A-Za-z0-9_.]+)/",
        r"topResumedActivity=.*?\s([A-Za-z0-9_.]+)/",
        r"mCurrentFocus=Window\{.*?\s([A-Za-z0-9_.]+)/",
        r"mFocusedApp=.*?\s([A-Za-z0-9_.]+)/",
    ]
    for pattern in patterns:
        match = re.search(pattern, dumpsys_text)
        if match:
            return match.group(1)
    return ""


def get_foreground_package(device_serial=None):
    result = adb("shell", "dumpsys", "activity", "activities", timeout=30, device_serial=device_serial)
    return parse_foreground_package(result.stdout or "")


def ensure_target_foreground(package_name, counters, log_file, device_serial=None):
    foreground = get_foreground_package(device_serial=device_serial)
    if foreground == package_name:
        return True
    counters["foreground_recovery_count"] += 1
    log_file.write(f"[{now_text()}] 前台应用偏离目标：{foreground or 'unknown'}，拉回 {package_name}。\n")
    log_file.flush()
    launch_package(package_name, device_serial=device_serial)
    return get_foreground_package(device_serial=device_serial) == package_name


def load_login_config(path):
    if not path:
        return None
    with open(path, "r", encoding="utf-8") as f:
        config = json.load(f)
    config.setdefault("login_keywords", ["登录", "账号", "密码", "手机号"])
    config.setdefault("success_keywords", [])
    config.setdefault("steps", [])
    return config


def expand_login_steps(config):
    username = str(config.get("username", ""))
    password = str(config.get("password", ""))
    expanded = []
    for step in config.get("steps", []):
        item = dict(step)
        if "text" in item:
            item["text"] = str(item["text"]).replace("${username}", username).replace("${password}", password)
        expanded.append(item)
    return expanded


def dump_ui_text(device_serial=None):
    remote_path = "/sdcard/window.xml"
    adb("shell", "uiautomator", "dump", remote_path, timeout=30, device_serial=device_serial)
    result = adb("exec-out", "cat", remote_path, timeout=30, device_serial=device_serial)
    return result.stdout or ""


def contains_any_keyword(text, keywords):
    return any(keyword and keyword in text for keyword in keywords)


def is_login_page(config, device_serial=None):
    if not config:
        return False
    ui_text = dump_ui_text(device_serial=device_serial)
    return contains_any_keyword(ui_text, config.get("login_keywords", []))


def is_login_success(config, device_serial=None):
    if not config:
        return True
    success_keywords = config.get("success_keywords", [])
    if not success_keywords:
        return not is_login_page(config, device_serial=device_serial)
    ui_text = dump_ui_text(device_serial=device_serial)
    if contains_any_keyword(ui_text, success_keywords):
        return True
    return not contains_any_keyword(ui_text, config.get("login_keywords", []))


def adb_input_text(text, device_serial=None):
    escaped = shlex.quote(text).replace(" ", "%s")
    adb("shell", "input", "text", escaped, timeout=30, device_serial=device_serial)


def execute_login_steps(config, log_file, device_serial=None):
    for step in expand_login_steps(config):
        action = step.get("action")
        log_file.write(f"[login] action={action}, step={step}\n")
        log_file.flush()
        if action == "wait":
            time.sleep(float(step.get("seconds", 1)))
        elif action == "tap":
            adb("shell", "input", "tap", str(step["x"]), str(step["y"]), timeout=30, device_serial=device_serial)
        elif action == "input":
            adb_input_text(str(step.get("text", "")), device_serial=device_serial)
        elif action == "keyevent":
            adb("shell", "input", "keyevent", str(step["keycode"]), timeout=30, device_serial=device_serial)
        else:
            raise ValueError(f"不支持的登录动作：{action}")
        time.sleep(float(step.get("after", 0.5)))


def recover_login_if_needed(config, counters, log_file, device_serial=None):
    if not config:
        return True
    if not is_login_page(config, device_serial=device_serial):
        return True

    counters["login_detected_count"] += 1
    counters["login_attempt_count"] += 1
    log_file.write(f"[{now_text()}] 检测到登录页，开始执行登录恢复。\n")
    log_file.flush()

    execute_login_steps(config, log_file, device_serial=device_serial)
    time.sleep(float(config.get("post_login_wait", 3)))

    if is_login_success(config, device_serial=device_serial):
        counters["login_success_count"] += 1
        log_file.write(f"[{now_text()}] 登录恢复成功。\n")
        return True

    counters["login_failure_count"] += 1
    log_file.write(f"[{now_text()}] 登录恢复失败。\n")
    return False


def attempt_failure_recovery(package_name, login_config, counters, log_file, failure_code, device_serial=None):
    adb_state = "offline" if failure_code == RESULT_STOPPED_DEVICE_OFFLINE else get_adb_state(device_serial=device_serial)
    needs_transport_recovery = failure_code == RESULT_STOPPED_DEVICE_OFFLINE or adb_state != "device"

    if needs_transport_recovery:
        counters["adb_reconnect_count"] += 1
        log_file.write(f"[{now_text()}] adb 传输异常，先尝试 reconnect。\n")
        log_file.flush()
        if not try_adb_reconnect(timeout=60, device_serial=device_serial):
            counters["device_reboot_count"] += 1
            log_file.write(f"[{now_text()}] adb reconnect 失败，尝试重启设备恢复。\n")
            log_file.flush()
            if not reboot_device_and_wait(timeout=240, device_serial=device_serial):
                return False

    wake_device(device_serial=device_serial)
    launch_package(package_name, device_serial=device_serial)
    if not ensure_target_foreground(package_name, counters, log_file, device_serial=device_serial):
        return False
    return recover_login_if_needed(login_config, counters, log_file, device_serial=device_serial)


def parse_completed_events(output_text, requested_events, return_code):
    matches = EVENTS_INJECTED_PATTERN.findall(output_text or "")
    if matches:
        return min(requested_events, int(matches[-1]))
    return requested_events if return_code == 0 else 0


def classify_batch_failure(return_code, combined_output, adb_state):
    if return_code == 0:
        return RESULT_PASS
    lowered = (combined_output or "").lower()
    if adb_state != "device" or "device offline" in lowered or "no devices/emulators found" in lowered:
        return RESULT_STOPPED_DEVICE_OFFLINE
    return RESULT_STOPPED_MONKEY_KILLED


def should_retry_batch(result_code, attempt_number, retry_limit=BATCH_RETRY_LIMIT):
    return result_code == RESULT_STOPPED_MONKEY_KILLED and attempt_number <= retry_limit


def should_attempt_recovery(result_code, attempt_number, retry_limit=BATCH_RETRY_LIMIT):
    return result_code in (RESULT_STOPPED_MONKEY_KILLED, RESULT_STOPPED_DEVICE_OFFLINE) and attempt_number <= retry_limit


def tail_text(text, max_lines=120):
    lines = (text or "").splitlines()
    return "\n".join(lines[-max_lines:])


def capture_failure_snapshot(run_dir, batch_index, attempt_number, package_name, combined_output, failure_code, device_serial=None):
    snapshot_dir = Path(run_dir) / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = snapshot_dir / f"batch-{batch_index:03d}-attempt-{attempt_number}.txt"

    sections = [
        f"# Failure Snapshot - {now_text()}",
        f"- package: {package_name}",
        f"- batch_index: {batch_index}",
        f"- attempt_number: {attempt_number}",
        f"- failure_code: {failure_code}",
        f"- device_serial: {device_serial or 'auto'}",
        f"- adb_state: {get_adb_state(device_serial=device_serial) or 'unknown'}",
        f"- foreground_package: {get_foreground_package(device_serial=device_serial) or 'unknown'}",
    ]

    command_specs = [
        ("adb get-state", ["get-state"], 15),
        ("dumpsys activity activities", ["shell", "dumpsys", "activity", "activities"], 30),
        ("dumpsys battery", ["shell", "dumpsys", "battery"], 30),
        ("dumpsys thermalservice", ["shell", "dumpsys", "thermalservice"], 30),
    ]

    for title, cmd, timeout in command_specs:
        try:
            result = adb(*cmd, timeout=timeout, device_serial=device_serial)
            text = result.stdout or ""
            if result.stderr:
                text += "\n[stderr]\n" + result.stderr
            sections.extend(["", f"## {title}", "```text", text.strip() or "<empty>", "```"])
        except Exception as exc:  # pragma: no cover
            sections.extend(["", f"## {title}", "```text", f"<failed: {exc}>", "```"])

    sections.extend(["", "## Monkey combined output tail", "```text", tail_text(combined_output, 200) or "<empty>", "```"])
    snapshot_path.write_text("\n".join(sections) + "\n", encoding="utf-8")
    return str(snapshot_path)


def run_monkey_batch(package_name, event_count, throttle, log_file, device_serial=None):
    cmd = build_adb_command(
        "shell", "monkey", "-p", package_name,
        "--throttle", str(throttle),
        "--ignore-crashes", "--ignore-timeouts", "--ignore-security-exceptions",
        "-v", str(event_count),
        device_serial=device_serial,
    )
    started = time.time()
    result = run_cmd(cmd, timeout=max(300, int(event_count * max(throttle, 1) / 1000) + 300))
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    combined_output = "\n".join(part for part in [stdout, stderr] if part)
    completed_events = parse_completed_events(combined_output, requested_events=event_count, return_code=result.returncode)

    log_file.write(stdout)
    if stderr:
        log_file.write("\n--- STDERR ---\n" + stderr + "\n")
    log_file.write(
        f"\n--- batch done: requested={event_count}, actual={completed_events}, rc={result.returncode}, seconds={time.time() - started:.1f} ---\n"
    )
    log_file.flush()
    return {
        "return_code": result.returncode,
        "requested_events": event_count,
        "completed_events": completed_events,
        "stdout": stdout,
        "stderr": stderr,
        "combined_output": combined_output,
    }


def analyze_log_text(log_text):
    result = {name: len(pattern.findall(log_text)) for name, pattern in EXCEPTION_PATTERNS.items()}
    lines = log_text.splitlines()
    snippets = []
    for index, line in enumerate(lines):
        if any(pattern.search(line) for pattern in EXCEPTION_PATTERNS.values()):
            start = max(0, index - 2)
            end = min(len(lines), index + 3)
            snippets.append("\n".join(lines[start:end]))
            if len(snippets) >= 10:
                break
    result["snippets"] = snippets
    result["has_exception"] = any(result[name] > 0 for name in EXCEPTION_PATTERNS)
    return result


def analyze_log_file(log_path):
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        return analyze_log_text(f.read())


def has_app_stability_exception(analysis):
    blocking_keys = [
        "crash_count",
        "anr_count",
        "fatal_count",
        "security_exception_count",
        "native_crash_count",
    ]
    return any(analysis.get(key, 0) > 0 for key in blocking_keys)


def safe_print(text):
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((str(text) + "\n").encode("utf-8", errors="replace"))
        sys.stdout.flush()


def build_ai_analysis(summary):
    analysis = summary["analysis"]
    findings = []
    suggestions = []
    result_code = summary.get("result", RESULT_PASS)

    completed = summary.get("completed_events", 0)
    requested = summary.get("requested_events", 0)
    is_count_mode = summary.get("run_mode") != "duration"
    if is_count_mode and completed < requested:
        findings.append(f"本次仅完成 {completed:,} / {requested:,} 个事件，属于部分完成，需要结合 Monkey 返回码和原始日志确认中断原因。")
        suggestions.append("优先查看 monkey.log 末尾，确认是脚本主动停止、设备断连、登录恢复失败，还是 Monkey 命令异常退出。")

    if result_code == RESULT_STOPPED_MONKEY_KILLED_AFTER_RETRY:
        findings.append("压测执行器在自动恢复 1 次后仍被系统中断，本次属于工具链失败，不代表 App 已发生 Crash/ANR。")
        suggestions.append("优先排查工具链与设备环境：关闭省电/后台清理，检查温控、USB 链路和 adb 稳定性，必要时更换专用测试机后重跑。")
    elif result_code == RESULT_STOPPED_DEVICE_OFFLINE:
        findings.append("执行过程中 adb/设备连接中断，本次属于工具链失败，不代表 App 已发生 Crash/ANR。")
        suggestions.append("检查 USB 连接、设备供电、adb server 与休眠策略，修复链路稳定性后重新执行压测。")
    elif result_code == RESULT_PASS and summary.get("batch_retry_count", 0) > 0:
        findings.append(f"本次发生 {summary.get('batch_retry_count', 0)} 次 Monkey 中断并已自动恢复，最终仍完成了目标批次。")
        suggestions.append("建议继续观察是否总在固定时长或固定事件量附近触发恢复，若有固定规律，优先排查 ROM 后台策略或温控。")

    if analysis["crash_count"] > 0 or analysis["fatal_count"] > 0:
        findings.append(f"检测到 Crash/Fatal 异常：Crash {analysis['crash_count']} 次，Fatal Exception {analysis['fatal_count']} 次，属于应用级稳定性问题。")
        suggestions.append("提取异常摘要中的 Java/Kotlin 堆栈，定位崩溃线程、异常类型和首个业务代码栈帧，优先修复可复现崩溃。")

    if analysis["anr_count"] > 0:
        findings.append(f"检测到 ANR {analysis['anr_count']} 次，可能存在主线程阻塞、锁等待、IO 或复杂计算问题。")
        suggestions.append("结合 ANR trace、logcat 和发生时间点，排查主线程耗时操作、同步锁竞争、数据库/网络/文件 IO。")

    if analysis["input_event_eacces_count"] > 0:
        findings.append(f"检测到 {analysis['input_event_eacces_count']} 次 /dev/input/event* EACCES，属于常见设备权限噪声，通常不代表 App 崩溃。")
        suggestions.append("对 /dev/input/event* EACCES 可按设备权限噪声归档；若 Crash/ANR 为 0，一般无需修改 App。")
    elif analysis["io_exception_count"] > 0:
        findings.append(f"检测到 IOException {analysis['io_exception_count']} 次，需要结合异常摘要判断是设备/Monkey 噪声还是 App 文件、网络、资源访问异常。")
        suggestions.append("如果 IOException 堆栈包含业务包名或资源路径，建议定位对应读写逻辑并补充异常处理；否则可先归为测试环境噪声观察。")

    foreground_recovery = summary.get("foreground_recovery_count", 0)
    if foreground_recovery > 0:
        findings.append(f"测试中发生 {foreground_recovery} 次前台拉回，说明随机事件曾跳出目标 App 或进入系统/外部页面。")
        suggestions.append("若前台拉回次数持续偏高，建议排查外部 Intent、系统弹窗、权限弹窗、广告页或 WebView 跳转，并考虑缩小 Monkey 可触达入口。")

    if summary.get("login_failure_count", 0) > 0:
        findings.append("检测到登录恢复失败，后续事件可能没有持续覆盖登录后页面。")
        suggestions.append("优化 login_config.json 的登录关键词、输入框坐标、等待时间或成功关键词，必要时降低 batch-size 更快恢复登录态。")

    if not findings:
        findings.append("本次未发现 Crash、ANR、Fatal Exception 或明显设备异常；从 Monkey 日志规则扫描看，稳定性表现正常。")
        suggestions.append("可按当前参数纳入夜间定时任务；后续重点观察 Crash/ANR、前台拉回次数、登录恢复失败次数的趋势变化。")

    completed_target = True if not is_count_mode else completed == requested
    if has_app_stability_exception(analysis):
        status = "❌ 异常"
    elif result_code in (RESULT_STOPPED_MONKEY_KILLED_AFTER_RETRY, RESULT_STOPPED_DEVICE_OFFLINE):
        status = "⚠️ 工具链中断"
    elif completed_target:
        status = "✅ 通过"
    else:
        status = "⚠️ 部分完成或需关注"

    return {"status": status, "findings": findings, "suggestions": suggestions}


def build_markdown_report(summary):
    analysis = summary["analysis"]
    ai = build_ai_analysis(summary)
    snapshot_paths = summary.get("failure_snapshot_paths", [])
    run_mode_text = "按时长" if summary.get("run_mode") == "duration" else "按事件数"
    duration_text = f"{summary.get('duration_minutes')} 分钟" if summary.get("duration_minutes") else "未设置"
    requested_text = summary["requested_events"] if summary.get("run_mode") != "duration" else "按时长模式不固定"

    lines = [
        f"# Android 稳定性巡检报告 - {summary['start_time']}",
        "",
        f"总体状态：**{ai['status']}**",
        "",
        "## 基本信息",
        f"- 包名：`{summary['package']}`",
        f"- 开始时间：{summary['start_time']}",
        f"- 结束时间：{summary['end_time']}",
        f"- 执行时长：{summary['duration_seconds']} 秒",
        f"- 运行模式：{run_mode_text}",
        f"- 目标测试时长：{duration_text}",
        f"- 设备信息：{summary['device']}",
        f"- 请求事件数：{requested_text}",
        f"- 完成事件数：{summary['completed_events']}",
        f"- 批次大小：{summary['batch_size']}",
        f"- 事件间隔：{summary['throttle']} ms",
        f"- Monkey 返回码：{summary['return_code']}",
        f"- 最终结果：**{summary['result']}**",
        "",
        "## 登录恢复情况",
        f"- 是否启用自动登录：{'是' if summary['login_enabled'] else '否'}",
        f"- 检测到登录页次数：{summary['login_detected_count']}",
        f"- 自动登录尝试次数：{summary['login_attempt_count']}",
        f"- 自动登录成功次数：{summary['login_success_count']}",
        f"- 自动登录失败次数：{summary['login_failure_count']}",
        "",
        "## 前台守护情况",
        f"- 前台拉回次数：{summary.get('foreground_recovery_count', 0)}",
        "",
        "## 恢复与快照",
        f"- 是否使用断点续跑：{'是' if summary.get('resume_used') else '否'}",
        f"- 状态文件：{summary.get('state_path', 'N/A')}",
        f"- 批次重试次数：{summary.get('batch_retry_count', 0)}",
        f"- adb reconnect 次数：{summary.get('adb_reconnect_count', 0)}",
        f"- 设备 reboot 次数：{summary.get('device_reboot_count', 0)}",
        f"- 失败快照数量：{len(snapshot_paths)}",
    ]
    if snapshot_paths:
        lines.append("- 失败快照：")
        for path in snapshot_paths:
            lines.append(f"  - `{path}`")
    else:
        lines.append("- 失败快照：无")

    lines.extend([
        "",
        "## 异常统计",
        f"- Crash：{analysis['crash_count']}",
        f"- ANR：{analysis['anr_count']}",
        f"- Fatal Exception：{analysis['fatal_count']}",
        f"- SecurityException：{analysis['security_exception_count']}",
        f"- Native crash：{analysis['native_crash_count']}",
        f"- IOException：{analysis['io_exception_count']}",
        f"- /dev/input/event* EACCES：{analysis['input_event_eacces_count']}",
        f"- 是否发现异常：{'是' if analysis['has_exception'] else '否'}",
        "",
        "## 异常摘要",
    ])
    if analysis["snippets"]:
        for i, snippet in enumerate(analysis["snippets"], 1):
            lines.extend([f"### 片段 {i}", "```text", snippet, "```", ""])
    else:
        lines.append("未发现异常关键词。")

    lines.extend(["", "## AI 异常分析"])
    for finding in ai["findings"]:
        lines.append(f"- {finding}")
    lines.extend(["", "## 修改建议"])
    for suggestion in ai["suggestions"]:
        lines.append(f"- {suggestion}")
    lines.extend(["", "## 日志文件", f"- `{summary['log_path']}`", ""])
    return "\n".join(lines)


def write_index(out_dir, run_dir, summary):
    index_path = Path(out_dir) / "index.md"
    if not index_path.exists():
        index_path.write_text(
            "# Android Monkey 稳定性测试历史索引\n\n"
            "| 时间 | 包名 | 请求事件数 | 完成事件数 | 结果 | Crash | ANR | 登录恢复 | 前台拉回 | 报告 |\n"
            "|---|---|---:|---:|---|---:|---:|---:|---:|---|\n",
            encoding="utf-8",
        )
    rel_report = Path(run_dir).relative_to(Path(out_dir)) / "report.md"
    analysis = summary["analysis"]
    row = (
        f"| {summary['start_time']} | `{summary['package']}` | {summary['requested_events']} | "
        f"{summary['completed_events']} | {summary['result']} | {analysis['crash_count']} | "
        f"{analysis['anr_count']} | {summary['login_success_count']} | "
        f"{summary.get('foreground_recovery_count', 0)} | [{rel_report}]({rel_report.as_posix()}) |\n"
    )
    with open(index_path, "a", encoding="utf-8") as f:
        f.write(row)


def prepare_runtime_args(args):
    defaults = build_parser().parse_args([])
    profile = load_profile(args.profile) if getattr(args, "profile", None) else None
    merged = merge_args_with_profile(args, profile, defaults)
    if not merged.pkg:
        raise RuntimeError("必须提供 --pkg，或通过 --profile 载入包含 pkg 的配置。")
    return merged, profile


def run_stability_test(args):
    args, profile = prepare_runtime_args(args)

    saved_state = None
    resume_context = None
    if args.resume:
        run_dir = Path(args.resume)
        run_dir.mkdir(parents=True, exist_ok=True)
        saved_state = load_run_state(run_dir)
        if profile:
            validate_resume_profile_match(saved_state, profile)
        if not args.device and saved_state.get("device_serial"):
            args.device = saved_state["device_serial"]
        resume_context = build_resume_context(args, saved_state)

    require_adb()
    selected_device = get_connected_device(args.device)
    args.device = selected_device
    ensure_package_installed(args.pkg, device_serial=selected_device)
    device = get_device_info(device_serial=selected_device)
    login_config = load_login_config(args.login_config)

    start = time.time()
    start_text = now_text()
    out_dir = Path(args.out_dir)

    if args.resume:
        run_dir = Path(args.resume)
        out_dir = run_dir.parent
        log_mode = "a"
        completed_events = resume_context["completed_events"]
        result_text = saved_state.get("last_result", RESULT_PASS)
        run_mode = resume_context["run_mode"]
        deadline = time.time() + resume_context["remaining_seconds"] if run_mode == "duration" and resume_context.get("remaining_seconds") is not None else None
        batch_index = resume_context["batch_index"]
        requested_events = resume_context["requested_events"]
        duration_minutes = resume_context.get("duration_minutes")
    else:
        run_name = f"{time.strftime('%Y-%m-%d_%H%M%S')}_{safe_name(args.pkg)}"
        run_dir = out_dir / run_name
        run_dir.mkdir(parents=True, exist_ok=True)
        log_mode = "w"
        completed_events = 0
        result_text = RESULT_PASS
        run_mode = "duration" if args.duration_minutes is not None else "count"
        deadline = start + args.duration_minutes * 60 if args.duration_minutes is not None else None
        batch_index = 0
        requested_events = args.count
        duration_minutes = args.duration_minutes

    log_path = run_dir / "monkey.log"
    state_path = get_state_path(run_dir)

    counters = {
        "login_detected_count": 0,
        "login_attempt_count": 0,
        "login_success_count": 0,
        "login_failure_count": 0,
        "foreground_recovery_count": 0,
        "batch_retry_count": 0,
        "adb_reconnect_count": 0,
        "device_reboot_count": 0,
    }
    if saved_state and isinstance(saved_state.get("counters"), dict):
        counters.update(saved_state["counters"])

    failure_snapshot_paths = list(saved_state.get("failure_snapshot_paths", [])) if saved_state else []
    final_rc = 0

    def persist_state(last_result):
        state = {
            "package": args.pkg,
            "device_serial": selected_device,
            "run_kind": args.run_kind,
            "profile_key": getattr(args, "profile_key", None),
            "run_mode": run_mode,
            "requested_events": requested_events,
            "completed_events": completed_events,
            "batch_index": batch_index,
            "last_result": last_result,
            "start_time": start_text,
            "duration_minutes": duration_minutes,
            "remaining_seconds": max(deadline - time.time(), 0) if deadline else None,
            "counters": counters,
            "failure_snapshot_paths": failure_snapshot_paths,
            "updated_at": now_text(),
        }
        save_run_state(run_dir, state)

    with open(log_path, log_mode, encoding="utf-8") as log_file:
        if resume_context:
            log_file.write(f"\n=== Monkey Test Resume: {start_text} ===\n")
            log_file.write(f"Resume from: completed={completed_events}, batch_index={batch_index}\n")
        else:
            log_file.write(f"=== Monkey Test Start: {start_text} ===\n")
        log_file.write(f"Target: {args.pkg}\n")
        log_file.write(f"Device Serial: {selected_device}\n")
        log_file.write(f"Events: {requested_events}, Batch: {args.batch_size}, Throttle: {args.throttle}ms\n")
        log_file.write(f"Device: {device}\n\n")
        persist_state(result_text)
        wake_device(device_serial=selected_device)
        if args.launch:
            launch_package(args.pkg, device_serial=selected_device)
        ensure_target_foreground(args.pkg, counters, log_file, device_serial=selected_device)

        if not recover_login_if_needed(login_config, counters, log_file, device_serial=selected_device):
            result_text = RESULT_STOPPED_LOGIN_FAILED
            persist_state(result_text)
        else:
            stop_requested = False
            while (time.time() < deadline) if deadline else (completed_events < requested_events):
                batch_index += 1
                batch_target = args.batch_size if deadline else min(args.batch_size, requested_events - completed_events)
                batch_completed = 0
                attempt_number = 1

                while batch_completed < batch_target:
                    remaining_events = batch_target - batch_completed
                    log_file.write(
                        f"\n=== Batch Start: index={batch_index}, attempt={attempt_number}, completed={completed_events}, next={remaining_events} ===\n"
                    )
                    batch_result = run_monkey_batch(args.pkg, remaining_events, args.throttle, log_file, device_serial=selected_device)
                    final_rc = batch_result["return_code"]
                    batch_completed += batch_result["completed_events"]
                    completed_events += batch_result["completed_events"]

                    if batch_result["return_code"] == 0:
                        persist_state(RESULT_PASS)
                        break

                    failure_code = classify_batch_failure(
                        batch_result["return_code"],
                        batch_result["combined_output"],
                        get_adb_state(device_serial=selected_device),
                    )
                    snapshot_path = capture_failure_snapshot(
                        run_dir,
                        batch_index,
                        attempt_number,
                        args.pkg,
                        batch_result["combined_output"],
                        failure_code,
                        device_serial=selected_device,
                    )
                    failure_snapshot_paths.append(snapshot_path)
                    persist_state(failure_code)

                    if should_attempt_recovery(failure_code, attempt_number, BATCH_RETRY_LIMIT):
                        counters["batch_retry_count"] += 1
                        log_file.write(
                            f"[{now_text()}] batch={batch_index} attempt={attempt_number} failed ({failure_code}), completed={batch_completed}/{batch_target}, trying recovery before continuing remaining {max(batch_target - batch_completed, 0)} events.\n"
                        )
                        log_file.flush()
                        login_failures_before = counters["login_failure_count"]
                        if not attempt_failure_recovery(
                            args.pkg,
                            login_config,
                            counters,
                            log_file,
                            failure_code,
                            device_serial=selected_device,
                        ):
                            result_text = (
                                RESULT_STOPPED_LOGIN_FAILED
                                if counters["login_failure_count"] > login_failures_before
                                else RESULT_STOPPED_MONKEY_KILLED_AFTER_RETRY
                                if failure_code == RESULT_STOPPED_MONKEY_KILLED
                                else failure_code
                            )
                            persist_state(result_text)
                            stop_requested = True
                            break
                        attempt_number += 1
                        persist_state(RESULT_PASS)
                        if batch_completed >= batch_target:
                            break
                        continue

                    result_text = (
                        RESULT_STOPPED_MONKEY_KILLED_AFTER_RETRY
                        if failure_code == RESULT_STOPPED_MONKEY_KILLED
                        else failure_code
                    )
                    persist_state(result_text)
                    stop_requested = True
                    break

                if stop_requested:
                    break

                ensure_target_foreground(args.pkg, counters, log_file, device_serial=selected_device)
                if not recover_login_if_needed(login_config, counters, log_file, device_serial=selected_device):
                    result_text = RESULT_STOPPED_LOGIN_FAILED
                    persist_state(result_text)
                    break

        end_text = now_text()
        persist_state(result_text)
        log_file.write(f"\n=== Monkey Test End: {end_text} (result={result_text}, rc={final_rc}) ===\n")

    analysis = analyze_log_file(log_path)
    if has_app_stability_exception(analysis):
        result_text = RESULT_FAILED_WITH_APP_EXCEPTION
    persist_state(result_text)

    summary = {
        "package": args.pkg,
        "start_time": start_text,
        "end_time": now_text(),
        "duration_seconds": int(time.time() - start),
        "run_mode": run_mode,
        "duration_minutes": duration_minutes,
        "requested_events": requested_events,
        "completed_events": completed_events,
        "batch_size": args.batch_size,
        "throttle": args.throttle,
        "device": device,
        "return_code": final_rc,
        "result": result_text,
        "login_enabled": login_config is not None,
        "resume_used": bool(resume_context),
        "state_path": str(state_path),
        **counters,
        "failure_snapshot_paths": failure_snapshot_paths,
        "analysis": analysis,
        "log_path": str(log_path),
    }
    report = build_markdown_report(summary)
    report_path = run_dir / "report.md"
    report_path.write_text(report, encoding="utf-8")
    write_index(out_dir, run_dir, summary)
    safe_print(report)
    safe_print(f"\nReport: {report_path}")
    return 0 if result_text == RESULT_PASS else 2


def build_parser():
    parser = argparse.ArgumentParser(description="Android 夜间 Monkey 稳定性压测工具")
    parser.add_argument("--pkg", help="目标 App 包名")
    parser.add_argument("--device", help="目标设备 serial；未指定时沿用 profile 或退回首个在线设备")
    parser.add_argument("--profile", help="配置 key 或 JSON 路径，例如 ABC123__com.demo.app__nightly")
    parser.add_argument("--count", type=int, default=50000, help="Monkey 总事件数；未设置 --duration-minutes 时生效")
    parser.add_argument("--duration-minutes", type=float, help="按时长运行，单位分钟；设置后优先于 --count")
    parser.add_argument("--batch-size", type=int, default=1000, help="每批 Monkey 事件数")
    parser.add_argument("--throttle", type=int, default=300, help="事件间隔，单位 ms")
    parser.add_argument("--login-config", help="登录恢复配置 JSON 路径")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="报告输出目录")
    parser.add_argument("--resume", help="从已有运行目录恢复，例如 .workbuddy/monkey_reports/<run_name>")
    parser.add_argument("--launch", action=argparse.BooleanOptionalAction, default=True, help="测试前是否启动目标 App")
    return parser


if __name__ == "__main__":
    raise SystemExit(run_stability_test(build_parser().parse_args()))
