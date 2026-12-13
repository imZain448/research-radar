"""Pluggable text embedding utilities: zero-dependency local sparse vectors or Gemini dense embeddings."""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from typing import Union

Vector = Union[dict[str, float], list[float]]

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "between", "both", "but", "by",
        "can", "could", "do", "does", "during", "each", "for", "from", "had", "has", "have",
        "how", "in", "into", "is", "it", "its", "may", "more", "most", "no", "not", "of",
        "on", "one", "only", "or", "other", "our", "out", "over", "paper", "propose",
        "proposed", "results", "show", "shown", "shows", "study", "such", "than", "that",
        "the", "their", "them", "then", "there", "these", "they", "this", "those", "through",
        "to", "two", "under", "use", "used", "using", "was", "we", "were", "what", "when",
        "where", "which", "while", "who", "will", "with", "within", "without", "work",
    }
)
_TOKEN_RE = re.compile(r"[a-z][a-z0-9-]{2,}")


def _tokenize(text: str) -> list[str]:
    raw = _TOKEN_RE.findall(text.lower())
    return [tok for tok in raw if tok not in _STOPWORDS]


def embed_local(text: str, *, max_features: int = 256) -> dict[str, float]:
    """Build an L2-normalized unigram + bigram sparse feature vector (offline, zero API key)."""
    tokens = _tokenize(text)
    if not tokens:
        return {}

    counts: Counter[str] = Counter()
    for tok in tokens:
        counts[tok] += 1.0
    # Bigrams capture domain phrases like "working memory", "cognitive load", "active inference"
    for i in range(len(tokens) - 1):
        bigram = f"{tokens[i]}_{tokens[i + 1]}"
        counts[bigram] += 1.5

    # Sublinear TF scaling + top-K truncation for compact SQLite storage
    weighted = {k: 1.0 + math.log(v) for k, v in counts.items()}
    top_items = sorted(weighted.items(), key=lambda kv: kv[1], reverse=True)[:max_features]
    norm = math.sqrt(sum(v * v for _, v in top_items))
    if norm == 0.0:
        return {}
    return {k: round(v / norm, 5) for k, v in top_items}


def embed_gemini(text: str, *, model: str = "text-embedding-004") -> list[float]:
    """Generate a dense L2-normalized embedding via Gemini API (`GEMINI_API_KEY`)."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set for Gemini embeddings.")
    from google import genai  # type: ignore[import-not-found]

    client = genai.Client(api_key=api_key)
    resp = client.models.embed_content(model=model, contents=text[:8000])
    values = list(resp.embeddings[0].values)
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [round(v / norm, 6) for v in values]


def embed_text(
    text: str,
    *,
    provider: str = "local",
    gemini_model: str = "text-embedding-004",
) -> Vector:
    """Compute an L2-normalized vector using the configured provider."""
    if provider == "gemini":
        return embed_gemini(text, model=gemini_model)
    return embed_local(text)


def cosine_similarity(a: Vector, b: Vector) -> float:
    """Cosine similarity for two L2-normalized vectors (sparse dict or dense list)."""
    if not a or not b:
        return 0.0
    if isinstance(a, dict) and isinstance(b, dict):
        if len(a) > len(b):
            a, b = b, a
        dot = sum(val * b[key] for key, val in a.items() if key in b)
        return max(0.0, min(1.0, dot))
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        dot = sum(x * y for x, y in zip(a, b))
        return max(0.0, min(1.0, dot))
    return 0.0
