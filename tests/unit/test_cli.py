import json

from arbitrage.cli.__main__ import run


def _snapshot(path, records):
    path.write_text(json.dumps({"records": records}), encoding="utf-8")


def test_bench_compare_returns_failure_on_regression(tmp_path, capsys):
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    _snapshot(before, [{"identifier": "a", "status": "offer", "price": "10"}])
    _snapshot(after, [{"identifier": "a", "status": "error", "price": None}])
    exit_code = run(["bench", "compare", str(before), str(after), "--fail-on-regression"])
    assert exit_code == 1
    output = json.loads(capsys.readouterr().out)
    assert output["summary"]["regressions"] == 1


def test_bench_compare_has_no_regressions_for_identical_snapshots(tmp_path):
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    records = [{"identifier": "a", "status": "offer", "price": "10"}]
    _snapshot(before, records)
    _snapshot(after, records)
    assert run(["bench", "compare", str(before), str(after), "--fail-on-regression"]) == 0
