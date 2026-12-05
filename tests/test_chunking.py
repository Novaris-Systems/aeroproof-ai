from aeroproof.chunking import chunk_markdown, split_sections, window


def test_split_sections_tracks_heading_path_below_title():
    md = "# Doc Title\n\nintro text\n\n## 1. Scope\n\nscope text\n\n### 1.1 Detail\n\ndetail text\n"
    sections = split_sections(md)
    assert [s.heading for s in sections] == ["(introduction)", "1. Scope", "1. Scope › 1.1 Detail"]
    assert sections[2].text == "detail text"


def test_split_sections_without_h1_keeps_full_path():
    md = "## A\n\nx\n\n### B\n\ny\n"
    assert [s.heading for s in split_sections(md)] == ["A", "A › B"]


def test_window_overlaps_and_covers_text():
    text = " ".join(f"Sentence number {i}." for i in range(60))
    pieces = window(text, size=200, overlap=40)
    assert len(pieces) > 1
    assert all(len(p) <= 200 for p in pieces)
    # every sentence appears in at least one piece
    for i in range(60):
        assert any(f"Sentence number {i}." in p for p in pieces)


def test_chunk_markdown_ordinals_are_sequential():
    md = "# T\n\n## A\n\n" + ("alpha " * 300) + "\n\n## B\n\nbeta\n"
    triples = chunk_markdown(md, size=500, overlap=50)
    assert [o for o, _, _ in triples] == list(range(len(triples)))
    assert triples[-1][1] == "B"
    assert triples[-1][2] == "beta"


def test_window_rejects_bad_overlap():
    import pytest

    with pytest.raises(ValueError):
        window("abc", size=10, overlap=10)
