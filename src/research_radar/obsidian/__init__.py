"""Obsidian vault note generation, frontmatter utilities, and Room 1 <-> Room 2 sync."""

from research_radar.obsidian.frontmatter import (
    render_note_with_frontmatter,
    split_frontmatter,
)
from research_radar.obsidian.radar_note import render_radar_markdown, write_radar_note
from research_radar.obsidian.skim_note import render_skim_markdown, write_skim_note
from research_radar.obsidian.sync import SyncReport, promote_paper_to_skim, sync_vault

__all__ = [
    "SyncReport",
    "promote_paper_to_skim",
    "render_note_with_frontmatter",
    "render_radar_markdown",
    "render_skim_markdown",
    "split_frontmatter",
    "sync_vault",
    "write_radar_note",
    "write_skim_note",
]
