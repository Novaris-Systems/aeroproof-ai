from pathlib import Path

import numpy as np

from aeroproof.store import ChunkStore


def _unit(v):
    v = np.array(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_store_roundtrip_and_cosine_order(tmp_path: Path) -> None:
    store = ChunkStore(tmp_path / "idx.sqlite")
    vecs = np.vstack([_unit([1, 0, 0]), _unit([0, 1, 0]), _unit([1, 1, 0])])
    n = store.add_document(
        "doc-a", "a.md", "Doc A", "sha", [(0, "h0", "t0"), (1, "h1", "t1"), (2, "h2", "t2")], vecs
    )
    assert n == 3
    assert store.count() == (1, 3)

    hits = store.search(_unit([1, 0.1, 0]), top_k=3)
    assert [h.chunk.chunk_id for h in hits] == ["doc-a#000", "doc-a#002", "doc-a#001"]
    assert hits[0].chunk.heading == "h0"

    assert store.search(_unit([1, 0, 0]), top_k=3, min_score=0.9)[0].chunk.text == "t0"
    assert len(store.search(_unit([1, 0, 0]), top_k=3, min_score=0.9)) == 1

    assert store.get_chunk("doc-a#001").text == "t1"
    assert store.get_chunk("missing") is None

    store.set_meta("embedder", "tfidf")
    assert store.get_meta("embedder") == "tfidf"
    store.reset()
    assert store.count() == (0, 0)
    store.close()


def test_dim_mismatch_raises(tmp_path: Path) -> None:
    import pytest

    store = ChunkStore(tmp_path / "idx.sqlite")
    store.add_document("d", "d.md", "D", "sha", [(0, "h", "t")], np.ones((1, 4), dtype=np.float32))
    with pytest.raises(ValueError, match="query dim"):
        store.search(np.ones(3, dtype=np.float32))
    store.close()
