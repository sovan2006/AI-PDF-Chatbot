import pytest
from retrieval_quality_dataset import TOPICS
from retrieval_quality_metrics import evaluate_ranking


def test_dataset_contract():
    assert len(TOPICS) == 6

    assert all(
        set(translations) == {"en", "bn", "hi"} for translations in TOPICS.values()
    )

    passages = [
        passage
        for translations in TOPICS.values()
        for passage, query in translations.values()
        if query.strip()
    ]

    assert len(passages) == 18
    assert len(set(passages)) == 18


def test_perfect_ranking():
    result = evaluate_ranking(
        [1, 2, 3, 4, 5],
        {1, 2, 3},
    )

    assert result["hit"] == 1
    assert result["precision"] == 0.6
    assert result["recall"] == 1
    assert result["mrr"] == 1
    assert result["ndcg"] == pytest.approx(1)


def test_partial_ranking():
    result = evaluate_ranking(
        [4, 1, 5, 2, 6],
        {1, 2, 3},
    )

    assert result["precision"] == 0.4
    assert result["recall"] == pytest.approx(2 / 3)
    assert result["mrr"] == 0.5
    assert 0 < result["ndcg"] < 1


@pytest.mark.parametrize("ranked", [[], [4, 5, 6]])
def test_no_relevant_results(ranked):
    result = evaluate_ranking(
        ranked,
        {1, 2, 3},
    )

    assert all(value == 0 for value in result.values())


def test_cutoff():
    result = evaluate_ranking(
        [4, 5, 1],
        {1},
        k=2,
    )

    assert result["hit"] == 0


@pytest.mark.parametrize("k", [0, -1, True, 1.5])
def test_invalid_k(k):
    with pytest.raises(ValueError, match="INVALID_K"):
        evaluate_ranking([1], {1}, k)


def test_empty_relevance_set():
    with pytest.raises(ValueError, match="EMPTY_RELEVANCE_SET"):
        evaluate_ranking([1], set())


def test_duplicate_ranked_items():
    with pytest.raises(ValueError, match="DUPLICATE_RANKED_ITEMS"):
        evaluate_ranking([1, 1], {1})
