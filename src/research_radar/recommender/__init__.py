"""Local multi-signal affinity recommender."""

from research_radar.recommender.embeddings import cosine_similarity, embed_text
from research_radar.recommender.index import EmbeddingIndex
from research_radar.recommender.indexer import IndexStats, rebuild_index
from research_radar.recommender.scorer import rank_papers, score_paper

__all__ = [
    "EmbeddingIndex",
    "IndexStats",
    "cosine_similarity",
    "embed_text",
    "rank_papers",
    "rebuild_index",
    "score_paper",
]
