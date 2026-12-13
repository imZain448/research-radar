"""Obsidian community & custom plugin discovery, installation, and CLI activation."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml

from research_radar.config import VaultConfig, project_root

COMMUNITY_REGISTRY_URL = (
    "https://raw.githubusercontent.com/obsidianmd/obsidian-releases/master/community-plugins.json"
)
USER_AGENT = "research-radar/0.1"


@dataclass
class RecommendedPlugin:
    id: str
    name: str
    reason: str = ""
    enabled_by_default: bool = True


@dataclass
class PluginInstallResult:
    plugin_id: str
    kind: str  # "community" | "custom"
    installed: bool
    skipped: bool = False
    activated_via_cli: bool = False
    message: str = ""


def load_recommended_plugins(path: Path | None = None) -> list[RecommendedPlugin]:
    cfg_path = path or (project_root() / "config" / "plugins.yaml")
    if not cfg_path.exists():
        return []
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    plugins: list[RecommendedPlugin] = []
    for item in raw.get("community_plugins") or []:
        plugins.append(
            RecommendedPlugin(
                id=str(item["id"]).strip(),
                name=str(item.get("name") or item["id"]).strip(),
                reason=str(item.get("reason") or "").strip(),
                enabled_by_default=bool(item.get("enabled_by_default", True)),
            )
        )
    return plugins


def discover_custom_plugins(plugins_root: Path | None = None) -> list[Path]:
    """Auto-discover standalone custom plugins under `obsidian-plugins/*/`."""
    root = plugins_root or (project_root() / "obsidian-plugins")
    if not root.exists():
        return []
    discovered: list[Path] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "manifest.json").exists():
            discovered.append(child)
    return discovered


def list_installed_vault_plugins(vault_path: Path) -> set[str]:
    plugins_dir = vault_path.expanduser() / ".obsidian" / "plugins"
    try:
        if not plugins_dir.exists():
            return set()
        return {
            d.name
            for d in plugins_dir.iterdir()
            if d.is_dir() and (d / "manifest.json").exists()
        }
    except OSError:
        return set()


def enable_plugin_in_json(vault_path: Path, plugin_id: str) -> Path:
    """Register `plugin_id` in `<vault>/.obsidian/community-plugins.json` idempotently."""
    obs_dir = vault_path.expanduser() / ".obsidian"
    obs_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = obs_dir / "community-plugins.json"

    enabled: list[str] = []
    if cfg_file.exists():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                enabled = [str(x) for x in loaded]
        except json.JSONDecodeError:
            enabled = []

    if plugin_id not in enabled:
        enabled.append(plugin_id)
        cfg_file.write_text(json.dumps(enabled, indent=2) + "\n", encoding="utf-8")
    return cfg_file


def find_obsidian_cli() -> str | None:
    """Locate the official Obsidian CLI (`obsidian-cli` or `obsidian`)."""
    for name in ("obsidian-cli", "obsidian"):
        found = shutil.which(name)
        if found:
            return found
    for mac_path in (
        Path("/Applications/Obsidian.app/Contents/MacOS/obsidian-cli"),
        Path("/Applications/Obsidian.app/Contents/MacOS/obsidian"),
    ):
        if mac_path.exists():
            return str(mac_path)
    return None


def _run_obsidian_cli(
    args: list[str], vault_name: str | None = None, timeout: int = 20
) -> tuple[bool, str]:
    cli_bin = find_obsidian_cli()
    if not cli_bin:
        return False, "Obsidian CLI not found"
    cmd = [cli_bin]
    if vault_name:
        cmd.append(f"vault={vault_name}")
    cmd.extend(args)
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode == 0 and "unable to find obsidian" not in out.lower():
            return True, out
        return False, out
    except Exception as exc:
        return False, str(exc)


def try_obsidian_cli_enable(plugin_id: str, vault_name: str | None = None) -> bool:
    """Best-effort enable + reload via official Obsidian CLI (`obsidian-cli`)."""
    ok, _ = _run_obsidian_cli(
        ["plugin:enable", f"id={plugin_id}"], vault_name=vault_name, timeout=10
    )
    if ok:
        _run_obsidian_cli(["plugin:reload", f"id={plugin_id}"], vault_name=vault_name, timeout=10)
    return ok


def try_obsidian_cli_install(plugin_id: str, vault_name: str | None = None) -> tuple[bool, str]:
    """Install and enable a community plugin directly via official Obsidian CLI."""
    ok, out = _run_obsidian_cli(
        ["plugin:install", f"id={plugin_id}"], vault_name=vault_name, timeout=45
    )
    if not ok:
        return False, out
    _run_obsidian_cli(["plugin:enable", f"id={plugin_id}"], vault_name=vault_name, timeout=10)
    return True, out


def fetch_community_registry(timeout: float = 20.0) -> dict[str, str]:
    """Return mapping of `{plugin_id: "owner/repo"}` from Obsidian's official registry."""
    with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(COMMUNITY_REGISTRY_URL)
        resp.raise_for_status()
        entries = resp.json()
    return {
        str(e["id"]): str(e["repo"])
        for e in entries
        if isinstance(e, dict) and e.get("id") and e.get("repo")
    }


def install_community_plugin(
    vault_path: Path,
    plugin_id: str,
    *,
    registry: dict[str, str] | None = None,
    force: bool = False,
    use_obsidian_cli: bool = True,
    timeout: float = 30.0,
) -> PluginInstallResult:
    """Install a community plugin via official Obsidian CLI first, falling back to GitHub releases."""
    vault = vault_path.expanduser()
    vault_name = vault.name
    target_dir = vault / ".obsidian" / "plugins" / plugin_id

    if not force and (target_dir / "manifest.json").exists() and (target_dir / "main.js").exists():
        enable_plugin_in_json(vault, plugin_id)
        return PluginInstallResult(
            plugin_id=plugin_id,
            kind="community",
            installed=True,
            skipped=True,
            message="Already installed",
        )

    # Path 1: Official Obsidian CLI (`obsidian-cli vault=<name> plugin:install id=<id>`)
    if use_obsidian_cli:
        cli_ok, _ = try_obsidian_cli_install(plugin_id, vault_name=vault_name)
        if cli_ok and (target_dir / "manifest.json").exists():
            enable_plugin_in_json(vault, plugin_id)
            return PluginInstallResult(
                plugin_id=plugin_id,
                kind="community",
                installed=True,
                activated_via_cli=True,
                message="Installed & enabled via Obsidian CLI",
            )

    # Path 2: Direct GitHub release download from Obsidian's official community registry
    reg = registry if registry is not None else fetch_community_registry()
    repo = reg.get(plugin_id)
    if not repo:
        return PluginInstallResult(
            plugin_id=plugin_id,
            kind="community",
            installed=False,
            message=f"Plugin ID '{plugin_id}' not found in Obsidian community registry.",
        )

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        ) as client:
            rel_resp = client.get(api_url)
            rel_resp.raise_for_status()
            release = rel_resp.json()
            assets = {
                a["name"]: a["browser_download_url"]
                for a in release.get("assets") or []
                if a.get("name") and a.get("browser_download_url")
            }

            if "manifest.json" not in assets or "main.js" not in assets:
                return PluginInstallResult(
                    plugin_id=plugin_id,
                    kind="community",
                    installed=False,
                    message=f"Latest release of {repo} is missing manifest.json or main.js.",
                )

            target_dir.mkdir(parents=True, exist_ok=True)
            for fname in ("manifest.json", "main.js", "styles.css"):
                if fname in assets:
                    f_resp = client.get(assets[fname])
                    f_resp.raise_for_status()
                    (target_dir / fname).write_bytes(f_resp.content)
    except Exception as exc:
        return PluginInstallResult(
            plugin_id=plugin_id,
            kind="community",
            installed=False,
            message=f"Download failed for {repo}: {exc}",
        )

    enable_plugin_in_json(vault, plugin_id)
    cli_enabled = try_obsidian_cli_enable(plugin_id, vault_name=vault_name)
    return PluginInstallResult(
        plugin_id=plugin_id,
        kind="community",
        installed=True,
        activated_via_cli=cli_enabled,
        message=f"Installed from {repo}",
    )


def install_custom_plugin(plugin_dir: Path, vault_path: Path) -> PluginInstallResult:
    """Install a local standalone plugin by invoking its own `install.mjs` script."""
    manifest = json.loads((plugin_dir / "manifest.json").read_text(encoding="utf-8"))
    plugin_id = str(manifest["id"])
    installer = plugin_dir / "install.mjs"

    if not installer.exists():
        return PluginInstallResult(
            plugin_id=plugin_id,
            kind="custom",
            installed=False,
            message=f"Missing standalone installer: {installer}",
        )

    node_bin = shutil.which("node")
    if not node_bin:
        return PluginInstallResult(
            plugin_id=plugin_id,
            kind="custom",
            installed=False,
            message="`node` is required to build and install custom Obsidian plugins.",
        )

    proc = subprocess.run(
        [node_bin, str(installer), str(vault_path.expanduser())],
        cwd=str(plugin_dir),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode != 0:
        return PluginInstallResult(
            plugin_id=plugin_id,
            kind="custom",
            installed=False,
            message=f"Installer failed: {proc.stderr.strip() or proc.stdout.strip()}",
        )

    cli_ok = try_obsidian_cli_enable(plugin_id, vault_name=vault_path.expanduser().name)
    return PluginInstallResult(
        plugin_id=plugin_id,
        kind="custom",
        installed=True,
        activated_via_cli=cli_ok,
        message=proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "Installed",
    )


def configure_stage_flow_for_vault(
    vault_config: VaultConfig,
    radar_bin: str,
) -> Path:
    """Write Stage Flow plugin `data.json` tailored to this vault's config (keeping the plugin itself generic)."""
    plugin_dir = vault_config.vault_path.expanduser() / ".obsidian" / "plugins" / "stage-flow"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    fm = vault_config.frontmatter
    settings: dict[str, Any] = {
        "propertyName": fm.status_field,
        "updatedAtProperty": "status_updated",
        "stages": [
            {"value": fm.statuses.skim, "label": "Skim", "targetFolder": ""},
            {"value": fm.statuses.deep, "label": "Deep Study", "targetFolder": ""},
            {"value": fm.statuses.build, "label": "Build / Core", "targetFolder": ""},
            {"value": fm.statuses.dropped, "label": "Dropped", "targetFolder": ""},
        ],
        "commandHooks": [
            {
                "name": "Sync Research Funnel",
                "command": f'"{radar_bin}" sync',
                "cwd": "",
            },
            {
                "name": "Run Daily Research Radar",
                "command": f'"{radar_bin}" run',
                "cwd": "",
            },
        ],
    }
    data_path = plugin_dir / "data.json"
    data_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return data_path
