"""Cross-platform scheduler for macOS (launchd), Linux (cron), and Windows (Task Scheduler).

All scheduler metadata and logs are written strictly under the vault's `.data` directory
(`vault_config.resolve_data_dir()`), never inside the codebase.
"""

from __future__ import annotations

import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from research_radar.config import VaultConfig, default_vault_config_path

PlatformName = Literal["mac", "linux", "windows"]
ActionName = Literal["run", "run-and-sync", "sync"]

LAUNCHD_LABEL = "com.research-radar.daily"
CRON_MARKER = "# research-radar-daily"
WINDOWS_TASK_NAME = "ResearchRadarDaily"


@dataclass
class ScheduleConfig:
    platform: PlatformName
    time_hhmm: str
    action: ActionName
    radar_bin: str
    vault_config_path: str
    log_path: str
    installed_at: str = ""
    artifact_path: str = ""


@dataclass
class ScheduleStatus:
    installed: bool
    platform: PlatformName
    active: bool = False
    running_pid: int | None = None
    time_hhmm: str | None = None
    action: str | None = None
    log_path: str | None = None
    artifact_path: str | None = None
    details: str = ""


def detect_platform() -> PlatformName:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "mac"
    if sys_name == "windows":
        return "windows"
    return "linux"


def parse_hhmm(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", value)
    if not match:
        raise ValueError(f"Invalid time '{value}'. Expected 24-hour HH:MM format (e.g. 07:30 or 22:00).")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time '{value}' out of range. Hour must be 00-23, minute 00-59.")
    return hour, minute


def resolve_radar_bin() -> str:
    """Resolve the absolute path to the `radar` CLI executable."""
    candidate = Path(sys.executable).parent / "radar"
    if candidate.exists():
        return str(candidate)
    win_candidate = Path(sys.executable).parent / "radar.exe"
    if win_candidate.exists():
        return str(win_candidate)
    found = shutil.which("radar")
    return found or str(candidate)


def _scheduler_meta_path(vault_config: VaultConfig) -> Path:
    return vault_config.resolve_data_dir() / "scheduler.json"


def _scheduler_log_path(vault_config: VaultConfig) -> Path:
    log_dir = vault_config.resolve_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "scheduler.log"


def _build_shell_command(radar_bin: str, vault_config_path: str, action: ActionName) -> str:
    cfg_flag = f'--vault-config "{vault_config_path}"'
    if action == "run-and-sync":
        return f'"{radar_bin}" sync {cfg_flag} && "{radar_bin}" run {cfg_flag}'
    if action == "sync":
        return f'"{radar_bin}" sync {cfg_flag}'
    return f'"{radar_bin}" run {cfg_flag}'


# ---------------------------------------------------------------------------
# Pure platform spec builders (easy to inspect, dry-run, and unit-test)
# ---------------------------------------------------------------------------


def launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def build_launchd_plist(
    *,
    hour: int,
    minute: int,
    radar_bin: str,
    vault_config_path: str,
    action: ActionName,
    log_path: Path,
) -> bytes:
    shell_cmd = _build_shell_command(radar_bin, vault_config_path, action)
    path_env = os.environ.get("PATH") or "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    local_bin = str(Path.home() / ".local" / "bin")
    if local_bin not in path_env.split(":"):
        path_env = f"{local_bin}:{path_env}"

    payload = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": ["/bin/zsh", "-lc", shell_cmd],
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "EnvironmentVariables": {"PATH": path_env},
        "RunAtLoad": False,
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def build_cron_entry(
    *,
    hour: int,
    minute: int,
    radar_bin: str,
    vault_config_path: str,
    action: ActionName,
    log_path: Path,
) -> str:
    shell_cmd = _build_shell_command(radar_bin, vault_config_path, action)
    return f'{minute} {hour} * * * {shell_cmd} >> "{log_path}" 2>&1 {CRON_MARKER}'


def build_windows_schtasks_args(
    *,
    hour: int,
    minute: int,
    radar_bin: str,
    vault_config_path: str,
    action: ActionName,
    log_path: Path,
) -> list[str]:
    shell_cmd = _build_shell_command(radar_bin, vault_config_path, action)
    tr_cmd = f'cmd /c "{shell_cmd} >> \\"{log_path}\\" 2>&1"'
    return [
        "schtasks",
        "/Create",
        "/SC",
        "DAILY",
        "/TN",
        WINDOWS_TASK_NAME,
        "/ST",
        f"{hour:02d}:{minute:02d}",
        "/TR",
        tr_cmd,
        "/F",
    ]


# ---------------------------------------------------------------------------
# Install / Status / Stop implementations
# ---------------------------------------------------------------------------


def install_schedule(
    vault_config: VaultConfig,
    *,
    target_platform: PlatformName | None = None,
    time_hhmm: str = "07:00",
    action: ActionName = "run-and-sync",
    vault_config_path: Path | None = None,
    dry_run: bool = False,
) -> tuple[ScheduleConfig, str]:
    """Install a daily scheduled job on macOS, Linux, or Windows."""
    hour, minute = parse_hhmm(time_hhmm)
    normalized_time = f"{hour:02d}:{minute:02d}"
    plat = target_platform or detect_platform()
    radar_bin = resolve_radar_bin()
    vcfg_path = str((vault_config_path or default_vault_config_path()).expanduser().resolve())
    log_path = _scheduler_log_path(vault_config)

    cfg = ScheduleConfig(
        platform=plat,
        time_hhmm=normalized_time,
        action=action,
        radar_bin=radar_bin,
        vault_config_path=vcfg_path,
        log_path=str(log_path),
    )

    if plat == "mac":
        plist_bytes = build_launchd_plist(
            hour=hour,
            minute=minute,
            radar_bin=radar_bin,
            vault_config_path=vcfg_path,
            action=action,
            log_path=log_path,
        )
        plist_file = launchd_plist_path()
        cfg.artifact_path = str(plist_file)
        if dry_run:
            return cfg, plist_bytes.decode("utf-8")

        plist_file.parent.mkdir(parents=True, exist_ok=True)
        plist_file.write_bytes(plist_bytes)
        uid = os.getuid()
        domain = f"gui/{uid}"
        # Unload existing job if present, then bootstrap cleanly
        subprocess.run(
            ["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"],
            capture_output=True,
            text=True,
            check=False,
        )
        res = subprocess.run(
            ["launchctl", "bootstrap", domain, str(plist_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"launchctl bootstrap failed: {res.stderr.strip() or res.stdout.strip()}")
        msg = f"Installed macOS launchd agent '{LAUNCHD_LABEL}' at {normalized_time} daily."

    elif plat == "linux":
        cron_line = build_cron_entry(
            hour=hour,
            minute=minute,
            radar_bin=radar_bin,
            vault_config_path=vcfg_path,
            action=action,
            log_path=log_path,
        )
        cfg.artifact_path = "user crontab"
        if dry_run:
            return cfg, cron_line

        existing = subprocess.run(
            ["crontab", "-l"], capture_output=True, text=True, check=False
        )
        lines = [
            ln for ln in (existing.stdout.splitlines() if existing.returncode == 0 else [])
            if CRON_MARKER not in ln
        ]
        lines.append(cron_line)
        updated = "\n".join(lines).rstrip() + "\n"
        write_proc = subprocess.run(
            ["crontab", "-"], input=updated, capture_output=True, text=True, check=False
        )
        if write_proc.returncode != 0:
            raise RuntimeError(f"Failed to update crontab: {write_proc.stderr.strip()}")
        msg = f"Installed Linux cron job at {normalized_time} daily."

    else:  # windows
        cmd_args = build_windows_schtasks_args(
            hour=hour,
            minute=minute,
            radar_bin=radar_bin,
            vault_config_path=vcfg_path,
            action=action,
            log_path=log_path,
        )
        cfg.artifact_path = WINDOWS_TASK_NAME
        if dry_run:
            return cfg, " ".join(cmd_args)

        res = subprocess.run(cmd_args, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"schtasks /Create failed: {res.stderr.strip() or res.stdout.strip()}")
        msg = f"Installed Windows Task Scheduler job '{WINDOWS_TASK_NAME}' at {normalized_time} daily."

    meta_path = _scheduler_meta_path(vault_config)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(asdict(cfg), indent=2) + "\n", encoding="utf-8")
    return cfg, msg


def _load_saved_meta(vault_config: VaultConfig) -> dict | None:
    meta_path = _scheduler_meta_path(vault_config)
    if not meta_path.exists():
        return None
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def get_schedule_status(
    vault_config: VaultConfig,
    *,
    target_platform: PlatformName | None = None,
) -> ScheduleStatus:
    """Inspect whether the scheduled job is installed, active, or currently running."""
    meta = _load_saved_meta(vault_config) or {}
    plat: PlatformName = target_platform or meta.get("platform") or detect_platform()
    status = ScheduleStatus(
        installed=False,
        platform=plat,
        time_hhmm=meta.get("time_hhmm"),
        action=meta.get("action"),
        log_path=meta.get("log_path") or str(_scheduler_log_path(vault_config)),
        artifact_path=meta.get("artifact_path"),
    )

    if plat == "mac":
        plist_file = launchd_plist_path()
        status.artifact_path = str(plist_file)
        status.installed = plist_file.exists()
        uid = os.getuid()
        proc = subprocess.run(
            ["launchctl", "print", f"gui/{uid}/{LAUNCHD_LABEL}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            status.active = True
            pid_match = re.search(r"pid\s*=\s*(\d+)", proc.stdout)
            if pid_match:
                status.running_pid = int(pid_match.group(1))
            exit_match = re.search(r"last exit code\s*=\s*([^\n]+)", proc.stdout)
            state_match = re.search(r"state\s*=\s*([^\n]+)", proc.stdout)
            parts = []
            if state_match:
                parts.append(f"state={state_match.group(1).strip()}")
            if exit_match:
                parts.append(f"last_exit={exit_match.group(1).strip()}")
            status.details = ", ".join(parts) or "loaded in launchd"
        else:
            status.details = "not loaded in launchd"

    elif plat == "linux":
        proc = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=False)
        matching = [
            ln for ln in (proc.stdout.splitlines() if proc.returncode == 0 else [])
            if CRON_MARKER in ln
        ]
        status.installed = bool(matching)
        status.active = bool(matching)
        status.details = matching[0] if matching else "not found in crontab"
        pg = subprocess.run(
            ["pgrep", "-f", "radar (run|sync)"], capture_output=True, text=True, check=False
        )
        if pg.returncode == 0 and pg.stdout.strip():
            first_pid = pg.stdout.strip().splitlines()[0]
            if first_pid.isdigit():
                status.running_pid = int(first_pid)

    else:  # windows
        proc = subprocess.run(
            ["schtasks", "/Query", "/TN", WINDOWS_TASK_NAME, "/FO", "LIST", "/V"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            status.installed = True
            status.active = "Disabled" not in proc.stdout
            lines = [ln.strip() for ln in proc.stdout.splitlines() if ":" in ln]
            interesting = [
                ln for ln in lines
                if ln.startswith(("Status:", "Next Run Time:", "Last Run Time:", "Last Result:"))
            ]
            status.details = " | ".join(interesting) or "registered in Task Scheduler"
        else:
            status.details = "not found in Task Scheduler"

    return status


def stop_schedule(
    vault_config: VaultConfig,
    *,
    target_platform: PlatformName | None = None,
    remove: bool = True,
) -> str:
    """Stop/kill any running scheduled job and unload/remove the schedule."""
    meta = _load_saved_meta(vault_config) or {}
    plat: PlatformName = target_platform or meta.get("platform") or detect_platform()

    if plat == "mac":
        uid = os.getuid()
        target = f"gui/{uid}/{LAUNCHD_LABEL}"
        subprocess.run(["launchctl", "kill", "SIGTERM", target], capture_output=True, check=False)
        subprocess.run(["launchctl", "bootout", target], capture_output=True, check=False)
        plist_file = launchd_plist_path()
        if remove and plist_file.exists():
            plist_file.unlink()
        msg = f"Stopped and {'removed' if remove else 'unloaded'} macOS launchd job '{LAUNCHD_LABEL}'."

    elif plat == "linux":
        subprocess.run(["pkill", "-f", "radar (run|sync)"], capture_output=True, check=False)
        if remove:
            existing = subprocess.run(["crontab", "-l"], capture_output=True, text=True, check=False)
            if existing.returncode == 0:
                kept = [ln for ln in existing.stdout.splitlines() if CRON_MARKER not in ln]
                updated = ("\n".join(kept).rstrip() + "\n") if kept else ""
                subprocess.run(["crontab", "-"], input=updated, capture_output=True, text=True, check=False)
        msg = "Stopped running radar jobs and removed Linux cron entry."

    else:  # windows
        subprocess.run(["schtasks", "/End", "/TN", WINDOWS_TASK_NAME], capture_output=True, check=False)
        if remove:
            subprocess.run(
                ["schtasks", "/Delete", "/TN", WINDOWS_TASK_NAME, "/F"],
                capture_output=True,
                check=False,
            )
        msg = f"Stopped and {'deleted' if remove else 'ended'} Windows scheduled task '{WINDOWS_TASK_NAME}'."

    meta_path = _scheduler_meta_path(vault_config)
    if remove and meta_path.exists():
        meta_path.unlink()
    return msg


def read_scheduler_logs(vault_config: VaultConfig, *, lines: int = 40) -> str:
    log_path = _scheduler_log_path(vault_config)
    if not log_path.exists():
        return "(No scheduler logs yet.)"
    content = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    return "\n".join(content[-lines:]) if content else "(Log file is empty.)"
