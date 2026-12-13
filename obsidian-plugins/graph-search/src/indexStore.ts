/** External-path persistent chunk embedding index (keeps the vault root clean). */

import * as crypto from "crypto";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import type { EmbeddingVector } from "./embeddings";

export interface IndexedChunk {
  chunkId: string;
  filePath: string;
  heading: string;
  lineStart: number;
  snippet: string;
  vector: EmbeddingVector;
}

export interface IndexedFileEntry {
  filePath: string;
  title: string;
  contentHash: string;
  mtime: number;
  chunks: IndexedChunk[];
}

export interface PersistedIndex {
  version: number;
  modelKey: string;
  files: Record<string, IndexedFileEntry>;
}

export function hashContent(text: string): string {
  return crypto.createHash("sha256").update(text).digest("hex").slice(0, 16);
}

export function resolveIndexPath(configuredPath: string, vaultName: string): string {
  const safeVault = vaultName.replace(/[^a-zA-Z0-9._-]+/g, "_").toLowerCase() || "vault";
  const defaultFilename = `graph-search-${safeVault}.json`;
  const trimmed = configuredPath.trim();

  if (!trimmed) {
    return path.join(os.homedir(), ".local", "share", "obsidian-graph-search", defaultFilename);
  }

  const expanded = trimmed.startsWith("~/")
    ? path.join(os.homedir(), trimmed.slice(2))
    : trimmed;
  const resolved = path.resolve(expanded);

  // If the user gave a directory path (existing dir, trailing slash, or no .json extension),
  // store the index file cleanly inside that directory.
  const endsWithSep = trimmed.endsWith("/") || trimmed.endsWith("\\");
  let isExistingDir = false;
  try {
    isExistingDir = fs.existsSync(resolved) && fs.statSync(resolved).isDirectory();
  } catch {
    isExistingDir = false;
  }

  if (isExistingDir || endsWithSep || !resolved.toLowerCase().endsWith(".json")) {
    return path.join(resolved, defaultFilename);
  }
  return resolved;
}

export function loadPersistedIndex(indexFilePath: string, modelKey: string): PersistedIndex {
  try {
    if (fs.existsSync(indexFilePath)) {
      const parsed = JSON.parse(fs.readFileSync(indexFilePath, "utf-8")) as PersistedIndex;
      if (parsed && parsed.version === 2 && parsed.modelKey === modelKey && parsed.files) {
        return parsed;
      }
    }
  } catch {
    // Corrupted or incompatible index; rebuild cleanly
  }
  return { version: 2, modelKey, files: {} };
}

export function savePersistedIndex(indexFilePath: string, data: PersistedIndex): void {
  const dir = path.dirname(indexFilePath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = `${indexFilePath}.tmp`;
  fs.writeFileSync(tmpPath, JSON.stringify(data), "utf-8");
  fs.renameSync(tmpPath, indexFilePath);
}
