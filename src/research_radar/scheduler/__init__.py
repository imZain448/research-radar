"""Cross-platform daily scheduler (macOS launchd, Linux cron, Windows Task Scheduler)."""

from research_radar.scheduler.manager import (
    ScheduleConfig,
    ScheduleStatus,
    detect_platform,
    get_schedule_status,
    install_schedule,
    parse_hhmm,
    read_scheduler_logs,
    stop_schedule,
)

__all__ = [
    "ScheduleConfig",
    "ScheduleStatus",
    "detect_platform",
    "get_schedule_status",
    "install_schedule",
    "parse_hhmm",
    "read_scheduler_logs",
    "stop_schedule",
]
