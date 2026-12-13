"""Tests for LLM token & latency telemetry capture and window rollups."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from research_radar.llm.telemetry import parse_agy_json_output
from research_radar.models import LLMCallMetrics
from research_radar.store import RadarStore


def test_parse_agy_json_output_extracts_exact_usage() -> None:
    sample = json.dumps(
        {
            "conversation_id": "abc-123",
            "status": "SUCCESS",
            "response": '{"picks": []}',
            "duration_seconds": 4.33,
            "num_turns": 1,
            "usage": {
                "input_tokens": 18718,
                "output_tokens": 245,
                "thinking_tokens": 112,
                "cache_read_tokens": 4000,
                "total_tokens": 18963,
            },
        }
    )
    text, usage, dur = parse_agy_json_output(sample)
    assert text == '{"picks": []}'
    assert usage["input_tokens"] == 18718
    assert usage["output_tokens"] == 245
    assert usage["thinking_tokens"] == 112
    assert usage["cache_read_tokens"] == 4000
    assert usage["total_tokens"] == 18963
    assert dur == 4.33


def test_store_telemetry_rollups_and_last_n_calls(tmp_path: Path) -> None:
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)
    db_path = tmp_path / "radar.db"

    with RadarStore(db_path) as store:
        # 1. Older than 7 days (counts in month & all, NOT today or week)
        store.record_llm_call(
            LLMCallMetrics(
                operation="curate_radar",
                provider="agy",
                model="agy-cli",
                input_tokens=10000,
                output_tokens=500,
                thinking_tokens=100,
                total_tokens=10500,
                duration_ms=5000,
                context_label="old run",
                created_at=(now - timedelta(days=12)).isoformat(),
            )
        )
        # 2. Within last 7 days (counts in week, month, all; NOT today)
        store.record_llm_call(
            LLMCallMetrics(
                operation="generate_skim",
                provider="agy",
                model="agy-cli",
                input_tokens=8000,
                output_tokens=600,
                thinking_tokens=80,
                total_tokens=8600,
                duration_ms=4200,
                context_label="arxiv:2612.11111",
                created_at=(now - timedelta(days=3)).isoformat(),
            )
        )
        # 3. Today
        store.record_llm_call(
            LLMCallMetrics(
                operation="curate_radar",
                provider="agy",
                model="agy-cli",
                input_tokens=15000,
                output_tokens=700,
                thinking_tokens=150,
                total_tokens=15700,
                duration_ms=6100,
                context_label="18 candidates -> max 5",
                created_at=(now - timedelta(hours=2)).isoformat(),
            )
        )

        windows = store.llm_window_summary(now=now)
        assert windows["today"]["calls"] == 1
        assert windows["today"]["total_tokens"] == 15700

        assert windows["week"]["calls"] == 2
        assert windows["week"]["total_tokens"] == 8600 + 15700

        assert windows["month"]["calls"] == 3
        assert windows["all"]["total_tokens"] == 10500 + 8600 + 15700

        # Last 2 calls returned newest-first
        last2 = store.recent_llm_calls(limit=2)
        assert len(last2) == 2
        assert last2[0].context_label == "18 candidates -> max 5"
        assert last2[1].context_label == "arxiv:2612.11111"

        # Filter by operation
        skims = store.recent_llm_calls(limit=10, operation="generate_skim")
        assert len(skims) == 1
        assert skims[0].operation == "generate_skim"
