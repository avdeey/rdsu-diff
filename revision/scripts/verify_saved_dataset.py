"""Проверка сохранённого набора: SHA-256 исходных файлов, патчей, повторов и метрики."""
import csv
import hashlib
import json
from pathlib import Path
from measure import ALGORITHMS, metrics

ROOT = Path(__file__).resolve().parents[1]

def sha(data):
    return hashlib.sha256(data).hexdigest()

def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=";"))

def main():
    analysis = ROOT / "analysis"
    measurement = ROOT / "main"
    manifest_file = analysis / "dataset_manifest.csv"
    manifest = read_csv(manifest_file)
    rows = read_csv(measurement / "extended_metrics.csv")
    assert (analysis / "extended_metrics.csv").read_bytes() == (measurement / "extended_metrics.csv").read_bytes()
    md = sha(manifest_file.read_bytes())
    for name in ("measurement_protocol.json", "measurement_summary.json"):
        assert json.loads((measurement / name).read_text(encoding="utf-8"))["manifest_sha256"] == md
    assert len(manifest) == 150 and len(rows) == 450
    by_id = {r["candidate_id"]: r for r in manifest}
    by_key = {(r["candidate_id"], r["algorithm"]): r for r in rows}
    assert len(by_id) == 150 and len(by_key) == 450
    assert set(by_key) == {(cid, a) for cid in by_id for a in ALGORITHMS}
    source_count = patch_count = repeat_count = 0
    for cid, member in by_id.items():
        folder = measurement / "dataset" / cid
        ext = Path(member["path"]).suffix.lower()
        for side in ("before", "after"):
            data = (folder / f"{side}{ext}").read_bytes()
            assert sha(data) == member[f"{side}_sha256"], (cid, side)
            source_count += 1
        for a in ALGORITHMS:
            row = by_key[cid, a]
            patch = (folder / f"{a}.diff").read_bytes()
            repeat = (folder / f"{a}_repeat.diff").read_bytes()
            assert sha(patch) == row["diff_sha256"], (cid, a)
            assert all(int(row[k]) == v for k, v in metrics(patch).items()), (cid, a)
            assert row["apply_ok"] == row["repeat_ok"] == "1"
            patch_count += 1
            assert patch == repeat, (cid, a)
            repeat_count += 1
    print(f"Исходные и целевые файлы: {source_count}/300, SHA-256 совпадают")
    print(f"Патчи: {patch_count}/450, SHA-256 и метрики совпадают")
    print(f"Повторы: {repeat_count}/450, побайтовое совпадение")
    print("Копии extended_metrics.csv идентичны; SHA-256 манифеста совпадает с протоколом.")
    print("Проверены сохранённые данные; Git diff повторно не запускался.")

if __name__ == "__main__":
    main()
