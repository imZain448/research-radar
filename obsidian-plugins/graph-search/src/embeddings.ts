/** Pluggable hybrid embeddings: Ollama (/api/embed), OpenAI-compatible (/v1/embeddings), + BM25 lexical stats. */

import { buildLexicalStats, type LexicalStats } from "./bm25";

export type EmbeddingProviderKind = "ollama" | "openai-compatible" | "offline";

export interface EmbeddingConfig {
  provider: EmbeddingProviderKind;
  endpoint: string;
  model: string;
  apiKey: string;
}

export interface EmbeddingVector {
  dense?: number[];
  /** Raw term frequencies + doc length for corpus-level Okapi BM25 ranking */
  lexical: LexicalStats;
}

function normalizeDense(values: number[]): number[] {
  let sumSq = 0;
  for (const v of values) sumSq += v * v;
  const norm = Math.sqrt(sumSq) || 1;
  return values.map((v) => Math.round((v / norm) * 100000) / 100000);
}

export function cosineDense(a?: number[], b?: number[]): number {
  if (!a || !b || a.length === 0 || a.length !== b.length) return 0;
  let dot = 0;
  for (let i = 0; i < a.length; i++) dot += a[i] * b[i];
  return Math.max(0, Math.min(1, dot));
}

async function fetchDenseOllama(
  texts: string[],
  endpoint: string,
  model: string
): Promise<number[][]> {
  const base = endpoint.replace(/\/+$/, "");
  const res = await fetch(`${base}/api/embed`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model, input: texts }),
  });

  if (res.ok) {
    const data = (await res.json()) as { embeddings?: number[][] };
    if (Array.isArray(data.embeddings) && data.embeddings.length === texts.length) {
      return data.embeddings.map(normalizeDense);
    }
  }

  const out: number[][] = [];
  for (const prompt of texts) {
    const single = await fetch(`${base}/api/embeddings`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model, prompt }),
    });
    if (!single.ok) {
      throw new Error(`Ollama embedding error (${single.status}): ${await single.text()}`);
    }
    const body = (await single.json()) as { embedding?: number[] };
    if (!Array.isArray(body.embedding)) {
      throw new Error("Ollama returned empty embedding vector.");
    }
    out.push(normalizeDense(body.embedding));
  }
  return out;
}

async function fetchDenseOpenAICompat(
  texts: string[],
  endpoint: string,
  model: string,
  apiKey: string
): Promise<number[][]> {
  const base = endpoint.replace(/\/+$/, "");
  const url = base.endsWith("/embeddings") ? base : `${base}/v1/embeddings`;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey.trim()) {
    headers["Authorization"] = `Bearer ${apiKey.trim()}`;
  }
  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify({ model, input: texts }),
  });
  if (!res.ok) {
    throw new Error(`OpenAI-compatible embedding error (${res.status}): ${await res.text()}`);
  }
  const body = (await res.json()) as {
    data?: Array<{ index: number; embedding: number[] }>;
  };
  if (!Array.isArray(body.data) || body.data.length !== texts.length) {
    throw new Error("Unexpected embeddings response format.");
  }
  return body.data
    .slice()
    .sort((a, b) => a.index - b.index)
    .map((item) => normalizeDense(item.embedding));
}

export async function embedTexts(
  texts: string[],
  config: EmbeddingConfig
): Promise<{ vectors: EmbeddingVector[]; usedDense: boolean; warning?: string }> {
  const lexicalList = texts.map((t) => buildLexicalStats(t));

  if (config.provider === "offline" || texts.length === 0) {
    return {
      vectors: lexicalList.map((lexical) => ({ lexical })),
      usedDense: false,
    };
  }

  try {
    const denseList =
      config.provider === "ollama"
        ? await fetchDenseOllama(texts, config.endpoint, config.model)
        : await fetchDenseOpenAICompat(texts, config.endpoint, config.model, config.apiKey);

    return {
      vectors: lexicalList.map((lexical, i) => ({ dense: denseList[i], lexical })),
      usedDense: true,
    };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return {
      vectors: lexicalList.map((lexical) => ({ lexical })),
      usedDense: false,
      warning: `Dense provider '${config.provider}' unreachable (${msg}); using offline BM25 fallback.`,
    };
  }
}
