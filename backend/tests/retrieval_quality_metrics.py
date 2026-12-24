from math import log2


def evaluate_ranking(ranked, relevant, k=5):
    ranked = tuple(ranked)
    relevant = set(relevant)

    if type(k) is not int or k < 1:
        raise ValueError("INVALID_K")

    if not relevant:
        raise ValueError("EMPTY_RELEVANCE_SET")

    if len(ranked) != len(set(ranked)):
        raise ValueError("DUPLICATE_RANKED_ITEMS")

    selected = ranked[:k]

    relevance = [int(item in relevant) for item in selected]

    retrieved = sum(relevance)

    reciprocal_rank = next(
        (1 / rank for rank, value in enumerate(relevance, 1) if value),
        0.0,
    )

    dcg = sum(value / log2(rank + 1) for rank, value in enumerate(relevance, 1))

    ideal_dcg = sum(
        1 / log2(rank + 1)
        for rank in range(
            1,
            min(len(relevant), k) + 1,
        )
    )

    return {
        "hit": float(retrieved > 0),
        "precision": retrieved / k,
        "recall": retrieved / len(relevant),
        "mrr": reciprocal_rank,
        "ndcg": dcg / ideal_dcg,
    }
