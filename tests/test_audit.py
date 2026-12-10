from pathlib import Path

from hwz_ocr import audit


def record(product: str, price: str) -> dict:
    return {"product": product, "price_sgd": price, "variant": "", "bundle_cpu": ""}


def test_price_row_skips_unparseable_records_and_blanks_optional_fields():
    assert audit.price_row({"product": "Widget"}) is None
    row = audit.price_row(record("Widget", "199"))
    assert row.product == "Widget" and row.price_sgd == 199.0 and row.variant is None


def test_audit_counts_failing_pages_per_vendor(tmp_path, monkeypatch):
    text_dir = tmp_path / "intermediate" / "bizgram" / "abcdef12"
    text_dir.mkdir(parents=True)
    layout = "\n".join(f"Widget {chr(65 + i)}   {200 + i}" for i in range(20))
    (text_dir / "p1.txt").write_text(layout)
    (text_dir / "p2.txt").write_text(layout)
    good = [record(f"Widget {chr(65 + i)}", str(200 + i)) for i in range(20)]
    bad = good[:4]
    pages = [
        ("bizgram", "abcdef12" + "0" * 56, 1, good),
        ("bizgram", "abcdef12" + "0" * 56, 2, bad),
    ]
    monkeypatch.setattr(audit, "published_pages", lambda data_dir, vendor=None: iter(pages))
    results = audit.audit(tmp_path)
    assert results["bizgram"].pages == 2
    assert results["bizgram"].failing == 1
    assert results["bizgram"].failures["numeric_recall"] == 1
    table = audit.format_audit(results)
    assert "| bizgram | 2 | 1 | 50% |" in table
    assert "1/2 published text pages would be quarantined (50.0%)." in table


def test_missing_source_text_pages_are_not_audited(tmp_path, monkeypatch):
    pages = [("laser", "f" * 64, 1, [record("Widget", "100")])]
    monkeypatch.setattr(audit, "published_pages", lambda data_dir, vendor=None: iter(pages))
    assert audit.audit(Path(tmp_path)) == {}
