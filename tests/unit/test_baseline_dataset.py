from pathlib import Path

from arbitrage.core.identifiers import normalize_identifier


def test_baseline_dataset_is_valid_and_deterministic():
    path = Path(__file__).parents[1] / "datasets/books_baseline.txt"
    rows = [line.strip() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")]
    assert len(rows) == 30
    assert len(rows) == len(set(rows))
    assert all(normalize_identifier(row) == row for row in rows)
    assert all(row.startswith(("978", "979")) for row in rows)
