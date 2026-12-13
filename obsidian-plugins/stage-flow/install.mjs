#!/usr/bin/env node
/**
 * Standalone, cross-platform installer for this Obsidian plugin (macOS / Linux / Windows).
 * Usage: node install.mjs <path-to-obsidian-vault> [--skip-build]
 */

import { execFileSync, spawnSync } from "child_process";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const skipBuild = args.includes("--skip-build");
const vaultArg = args.find((a) => !a.startsWith("-"));

if (!vaultArg) {
  console.error("Usage: node install.mjs <path-to-obsidian-vault> [--skip-build]");
  process.exit(1);
}

const vaultPath = path.resolve(vaultArg.replace(/^~(?=\/|$)/, process.env.HOME || ""));
const manifestPath = path.join(__dirname, "manifest.json");
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));
const pluginId = manifest.id;

if (!pluginId) {
  console.error("manifest.json is missing required 'id' field.");
  process.exit(1);
}

const npmCmd = process.platform === "win32" ? "npm.cmd" : "npm";

if (!skipBuild) {
  if (!fs.existsSync(path.join(__dirname, "node_modules"))) {
    console.log(`[${pluginId}] Installing npm dependencies...`);
    execFileSync(npmCmd, ["install"], { cwd: __dirname, stdio: "inherit" });
  }
  console.log(`[${pluginId}] Building plugin bundle...`);
  execFileSync(npmCmd, ["run", "build"], { cwd: __dirname, stdio: "inherit" });
}

const obsidianDir = path.join(vaultPath, ".obsidian");
const pluginDestDir = path.join(obsidianDir, "plugins", pluginId);
fs.mkdirSync(pluginDestDir, { recursive: true });

for (const file of ["manifest.json", "main.js", "styles.css"]) {
  const src = path.join(__dirname, file);
  if (fs.existsSync(src)) {
    fs.copyFileSync(src, path.join(pluginDestDir, file));
  }
}

// Register plugin in .obsidian/community-plugins.json
const communityPluginsFile = path.join(obsidianDir, "community-plugins.json");
let enabled = [];
if (fs.existsSync(communityPluginsFile)) {
  try {
    const parsed = JSON.parse(fs.readFileSync(communityPluginsFile, "utf-8"));
    if (Array.isArray(parsed)) enabled = parsed;
  } catch {
    enabled = [];
  }
}
if (!enabled.includes(pluginId)) {
  enabled.push(pluginId);
  fs.writeFileSync(communityPluginsFile, JSON.stringify(enabled, null, 2) + "\n", "utf-8");
}

// Best-effort enable & reload via official Obsidian CLI if Obsidian is running
const vaultName = path.basename(vaultPath);
const cliCandidates =
  process.platform === "darwin"
    ? [
        "obsidian-cli",
        "/Applications/Obsidian.app/Contents/MacOS/obsidian-cli",
        "obsidian",
        "/Applications/Obsidian.app/Contents/MacOS/obsidian",
      ]
    : ["obsidian-cli", "obsidian"];

for (const bin of cliCandidates) {
  const res = spawnSync(bin, [`vault=${vaultName}`, "plugin:enable", `id=${pluginId}`], {
    stdio: "ignore",
    timeout: 6000,
  });
  if (res.status === 0) {
    spawnSync(bin, [`vault=${vaultName}`, "plugin:reload", `id=${pluginId}`], {
      stdio: "ignore",
      timeout: 6000,
    });
    break;
  }
}

console.log(`Installed ${manifest.name} (${pluginId}) -> ${pluginDestDir}`);
