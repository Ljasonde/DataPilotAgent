from math import log2
from statistics import fmean


def retrieval_metrics(ranked, relevant, context_size=5):
    """Binary relevance; a repeated table occupies a rank but earns credit only once."""
    target = set(relevant)
    if not target or context_size < 1:
        raise ValueError("Expected relevant tables and a positive context size")
    seen = set()
    ranks = []
    for position, name in enumerate(ranked, 1):
        if name in target and name not in seen:
            ranks.append(position)
            seen.add(name)

    def recall(k):
        return sum(rank <= k for rank in ranks) / len(target)

    ideal = sum(1 / log2(i+1) for i in range(1, min(5, len(target))+1))
    dcg = sum(1 / log2(i+1) for i in ranks if i <= 5)
    return {
        **{f"Recall@{k}": recall(k) for k in (1, 3, 5, 10)},
        "Full-Table-Hit@5": float(recall(5) == 1),
        "MRR": 1 / ranks[0] if ranks else 0.0,
        "NDCG@5": dcg / ideal,
        "ContextRecall": recall(context_size),
        "ContextFullHit": float(recall(context_size) == 1),
    }


def macro_average(rows):
    if not rows:
        raise ValueError("Cannot average an empty evaluation")
    return {key: fmean(row[key] for row in rows) for key in rows[0]}
