/** Lightweight Okapi BM25 ranker over indexed chunks (unigrams + bigrams). */

const STOPWORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could",
  "do", "does", "for", "from", "had", "has", "have", "how", "in", "into", "is",
  "it", "its", "may", "more", "most", "no", "not", "of", "on", "one", "only",
  "or", "other", "our", "out", "over", "so", "some", "such", "than", "that",
  "the", "their", "them", "then", "there", "these", "they", "this", "those",
  "through", "to", "too", "under", "use", "used", "using", "very", "was", "we",
  "were", "what", "when", "where", "which", "while", "who", "will", "with",
  "would", "you", "your",
]);

export interface LexicalStats {
  /** Term -> raw frequency (bigrams weighted 1.5x) */
  tf: Record<string, number>;
  /** Total token length for BM25 length normalization */
  docLen: number;
}

export function tokenizeForBm25(text: string): string[] {
  const matches = text.toLowerCase().match(/[a-z][a-z0-9-]{1,}/g) || [];
  return matches.filter((t) => t.length >= 2 && !STOPWORDS.has(t));
}

export function buildLexicalStats(text: string, maxTerms = 220): LexicalStats {
  const tokens = tokenizeForBm25(text);
  if (tokens.length === 0) {
    return { tf: {}, docLen: 0 };
  }

  const counts = new Map<string, number>();
  for (const tok of tokens) {
    counts.set(tok, (counts.get(tok) || 0) + 1);
  }
  for (let i = 0; i < tokens.length - 1; i++) {
    const bg = `${tokens[i]}_${tokens[i + 1]}`;
    counts.set(bg, (counts.get(bg) || 0) + 1.5);
  }

  const top = Array.from(counts.entries())
    .sort((a, b) => b[1] - a[1])
    .slice(0, maxTerms);

  const tf: Record<string, number> = {};
  for (const [k, v] of top) {
    tf[k] = v;
  }
  return { tf, docLen: tokens.length };
}

export interface Bm25Document {
  id: string;
  tf: Record<string, number>;
  docLen: number;
}

/**
 * Compute Okapi BM25 scores for a query against a corpus of chunks.
 * Returns a list of `{ id, score }` sorted descending (only positive matches).
 */
export function rankBm25(
  queryText: string,
  docs: Bm25Document[],
  k1 = 1.5,
  b = 0.75
): Array<{ id: string; score: number }> {
  if (docs.length === 0) return [];
  const qStats = buildLexicalStats(queryText, 64);
  const queryTerms = Object.keys(qStats.tf);
  if (queryTerms.length === 0) return [];

  const N = docs.length;
  let totalLen = 0;
  const df = new Map<string, number>();

  for (const doc of docs) {
    totalLen += Math.max(1, doc.docLen);
    for (const term of queryTerms) {
      if (doc.tf[term] !== undefined && doc.tf[term] > 0) {
        df.set(term, (df.get(term) || 0) + 1);
      }
    }
  }

  const avgdl = Math.max(1, totalLen / N);
  const idf = new Map<string, number>();
  for (const term of queryTerms) {
    const freq = df.get(term) || 0;
    if (freq > 0) {
      // Standard Robertson-Sparck Jones smoothed IDF (always positive)
      idf.set(term, Math.log(1 + (N - freq + 0.5) / (freq + 0.5)));
    }
  }

  if (idf.size === 0) return [];

  const scored: Array<{ id: string; score: number }> = [];
  for (const doc of docs) {
    const dl = Math.max(1, doc.docLen);
    let score = 0;
    for (const [term, termIdf] of idf.entries()) {
      const f = doc.tf[term];
      if (!f) continue;
      const num = f * (k1 + 1);
      const denom = f + k1 * (1 - b + (b * dl) / avgdl);
      // Slight extra weight if query repeated or matched a bigram
      const qWeight = term.includes("_") ? 1.25 : 1.0;
      score += qWeight * termIdf * (num / denom);
    }
    if (score > 0) {
      scored.push({ id: doc.id, score });
    }
  }

  scored.sort((a, b) => b.score - a.score);
  return scored;
}
