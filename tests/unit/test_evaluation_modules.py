"""Unit tests for evaluation/ module (brings evaluation/ coverage above 80%)."""
from __future__ import annotations

from types import SimpleNamespace
import pytest

from evaluation.evaluation_dataset import EVALUATION_DATASET
from evaluation.retrieval_evaluator import RetrievalEvaluator
from evaluation.retriever_comparison import RetrieverComparisonEvaluator

pytestmark = pytest.mark.unit


def _fake_retriever(docs):
    return SimpleNamespace(retrieve=lambda query, top_k=5: docs[:top_k])


def test_evaluation_dataset_shape():
    assert len(EVALUATION_DATASET) == 5
    for item in EVALUATION_DATASET:
        assert {"question", "relevant_document", "expected_keywords"} <= set(item.keys())


def test_retrieval_evaluator_hit_and_miss():
    with pytest.raises(ValueError):
        RetrievalEvaluator(None)
    empty = RetrievalEvaluator(_fake_retriever([]))
    assert empty.evaluate_question("q", ["a"])["hit"] is False
    ev = RetrievalEvaluator(_fake_retriever([
        {"document": "Multi-head attention projects keys and values.", "metadata": {"source": "/x/a.pdf"}}
    ]))
    summary = ev.evaluate_dataset([
        {"question": "q1", "expected_keywords": ["attention", "missing"]},
        {"question": "q2", "expected_keywords": ["unrelated"]},
    ], top_k=3)
    assert summary["total_questions"] == 2
    assert summary["hit_rate"] == 0.5
    assert summary["average_keyword_recall"] == 0.25


def test_retriever_comparison_evaluator():
    ok = _fake_retriever([{"document": "text", "metadata": {"source": "/p/NIPS-2017-attention-is-all-you-need-Paper.pdf"}}])
    miss = _fake_retriever([{"document": "text", "metadata": {"source": "/p/other.pdf"}}])
    with pytest.raises(ValueError):
        RetrieverComparisonEvaluator(None, ok, ok)
    with pytest.raises(ValueError):
        RetrieverComparisonEvaluator(ok, None, ok)
    with pytest.raises(ValueError):
        RetrieverComparisonEvaluator(ok, ok, None)
    cmp_eval = RetrieverComparisonEvaluator(ok, miss, ok)
    res = cmp_eval.compare(EVALUATION_DATASET[:2], top_k=2)
    assert res["dense"]["hit_rate_at_k"] == 1.0
    assert res["dense"]["mrr"] == 1.0
    assert res["bm25"]["hit_rate_at_k"] == 0.0
    assert res["hybrid"]["recall_at_k"] == 1.0
