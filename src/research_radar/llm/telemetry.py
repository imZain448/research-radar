"""Shared LLM invocation helpers with exact token & latency telemetry capture."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from typing import Callable

from research_radar.models import LLMCallMetrics

TelemetrySink = Callable[[LLMCallMetrics], None]


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def parse_agy_json_output(raw_stdout: str) -> tuple[str, dict[str, int], float | None]:
    """Parse `agy --output-format json` envelope into (response_text, usage_dict, duration_seconds)."""
    data = json.loads(raw_stdout.strip())
    response_text = str(data.get("response") or "")
    usage_raw = data.get("usage") or {}
    usage = {
        "input_tokens": int(usage_raw.get("input_tokens") or 0),
        "output_tokens": int(usage_raw.get("output_tokens") or 0),
        "thinking_tokens": int(usage_raw.get("thinking_tokens") or 0),
        "cache_read_tokens": int(usage_raw.get("cache_read_tokens") or 0),
        "total_tokens": int(usage_raw.get("total_tokens") or 0),
    }
    if usage["total_tokens"] == 0:
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    dur = data.get("duration_seconds")
    duration_sec = float(dur) if dur is not None else None
    return response_text, usage, duration_sec


def call_agy_prompt(
    prompt: str,
    *,
    operation: str,
    context_label: str = "",
    timeout_sec: int = 100,
    sink: TelemetrySink | None = None,
) -> tuple[str, LLMCallMetrics]:
    """Invoke local `agy` CLI with `--output-format json` and record exact token telemetry."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        raise RuntimeError("`agy` CLI was not found on PATH.")

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            agy_bin,
            "-p",
            prompt,
            "--disable-slash-commands",
            "--effort",
            "low",
            "--print-timeout",
            f"{max(30, timeout_sec - 10)}s",
            "--output-format",
            "json",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    if proc.returncode != 0 or not proc.stdout.strip():
        err = proc.stderr.strip() or f"exit {proc.returncode}"
        metrics = LLMCallMetrics(
            operation=operation,
            provider="agy",
            model="agy-cli",
            status="error",
            duration_ms=elapsed_ms,
            context_label=context_label,
            error_message=err[:300],
        )
        if sink:
            sink(metrics)
        raise RuntimeError(f"agy CLI failed (exit {proc.returncode}): {err}")

    try:
        response_text, usage, dur_sec = parse_agy_json_output(proc.stdout)
        metrics = LLMCallMetrics(
            operation=operation,
            provider="agy",
            model="agy-cli",
            status="success",
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            thinking_tokens=usage["thinking_tokens"],
            cache_read_tokens=usage["cache_read_tokens"],
            total_tokens=usage["total_tokens"],
            estimated=False,
            duration_ms=int(dur_sec * 1000) if dur_sec is not None else elapsed_ms,
            context_label=context_label,
        )
    except (json.JSONDecodeError, ValueError):
        # Fallback if an older agy CLI version returned plain text
        response_text = proc.stdout
        in_tok = estimate_tokens(prompt)
        out_tok = estimate_tokens(response_text)
        metrics = LLMCallMetrics(
            operation=operation,
            provider="agy",
            model="agy-cli",
            status="success",
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=in_tok + out_tok,
            estimated=True,
            duration_ms=elapsed_ms,
            context_label=context_label,
        )

    if sink:
        sink(metrics)
    return response_text, metrics


def call_gemini_prompt(
    prompt: str,
    *,
    model: str,
    operation: str,
    context_label: str = "",
    sink: TelemetrySink | None = None,
) -> tuple[str, LLMCallMetrics]:
    """Invoke Gemini API (`google-genai`) and record exact `usage_metadata` token counts."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    try:
        from google import genai  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "google-genai is not installed. Run `uv sync --extra gemini` to enable Gemini API mode."
        ) from exc

    t0 = time.monotonic()
    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(model=model, contents=prompt)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        text = response.text or ""
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        metrics = LLMCallMetrics(
            operation=operation,
            provider="gemini",
            model=model,
            status="error",
            duration_ms=elapsed_ms,
            context_label=context_label,
            error_message=str(exc)[:300],
        )
        if sink:
            sink(metrics)
        raise

    meta = getattr(response, "usage_metadata", None)
    if meta is not None:
        in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
        think_tok = int(getattr(meta, "thoughts_token_count", 0) or 0)
        cache_tok = int(getattr(meta, "cached_content_token_count", 0) or 0)
        total_tok = int(getattr(meta, "total_token_count", 0) or (in_tok + out_tok + think_tok))
        estimated = total_tok == 0
        if estimated:
            in_tok = estimate_tokens(prompt)
            out_tok = estimate_tokens(text)
            total_tok = in_tok + out_tok
    else:
        in_tok = estimate_tokens(prompt)
        out_tok = estimate_tokens(text)
        think_tok = 0
        cache_tok = 0
        total_tok = in_tok + out_tok
        estimated = True

    metrics = LLMCallMetrics(
        operation=operation,
        provider="gemini",
        model=model,
        status="success",
        input_tokens=in_tok,
        output_tokens=out_tok,
        thinking_tokens=think_tok,
        cache_read_tokens=cache_tok,
        total_tokens=total_tok,
        estimated=estimated,
        duration_ms=elapsed_ms,
        context_label=context_label,
    )
    if sink:
        sink(metrics)
    return text, metrics
