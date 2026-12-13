"""Safe YAML frontmatter parsing and writing for Obsidian Markdown notes."""

from __future__ import annotations

import re
from typing import Any

import yaml

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", flags=re.DOTALL)


def split_frontmatter(markdown: str) -> tuple[dict[str, Any], str]:
    """Return (frontmatter_dict, body_str). If no frontmatter exists, returns ({}, markdown)."""
    match = _FRONTMATTER_RE.match(markdown)
    if not match:
        return {}, markdown
    raw_yaml, body = match.group(1), match.group(2)
    try:
        parsed = yaml.safe_load(raw_yaml) or {}
    except yaml.YAMLError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    return parsed, body


def render_note_with_frontmatter(frontmatter: dict[str, Any], body: str) -> str:
    """Serialize frontmatter + body while preserving body content verbatim."""
    yaml_block = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        allow_unicode=True,
        width=100,
    ).strip()
    clean_body = body.lstrip("\n")
    return f"---\n{yaml_block}\n---\n\n{clean_body}"
