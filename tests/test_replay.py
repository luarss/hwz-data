from hwz_ocr import replay

ROWS = '{"rows": [{"product": "Widget", "price_sgd": 100}]}'


def test_split_responses_returns_one_piece_per_chunk_and_ignores_prose():
    text = f"{ROWS}\nsome chatter\n{ROWS}\n"
    assert replay.split_responses(text) == [ROWS, ROWS]


def test_split_responses_keeps_a_truncated_tail():
    pieces = replay.split_responses(f'{ROWS}\n{{"rows": [{{"product": "Wid')
    assert pieces[0] == ROWS and len(pieces) == 2


def test_replay_counts_rows_and_failed_chunks_per_vendor(tmp_path):
    page = tmp_path / "intermediate" / "laser" / "abcdef12"
    page.mkdir(parents=True)
    (page / "p1.llm.json").write_text(f"{ROWS}\nno json here at all")
    (page / "p2.llm.json").write_text(f"{ROWS}\n{ROWS}")
    results = replay.replay(tmp_path)
    summary = results["laser"]
    assert (summary.pages, summary.chunks, summary.rows) == (2, 3, 3)
    assert summary.failed_chunks == 0
    assert "| laser | 2 | 3 |" in replay.format_replay(results)
    assert replay.replay(tmp_path, vendor="bizgram") == {}
