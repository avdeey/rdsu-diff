"""Фиксация утверждённых 75 блоков до измерений."""

import argparse
from collections import Counter
from pathlib import Path
import random

from pilot import FEATURES, FIELDS, SEED, characteristics, save_csv, save_json, sha256
from verify_pilot import verify
from view_pilot import load_csv


COUNT = 75


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pilot", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    verify(args.pilot)
    source = args.pilot / "pilot_manifest.csv"
    rows = load_csv(args.pilot, source.name)
    blocks = sorted({row["block_id"] for row in rows})
    assert len(blocks) == 79 and len(rows) == 158, "Ожидается полный манифест пилота"
    assert Counter(row["block_id"] for row in rows) == dict.fromkeys(blocks, 2)
    keep = set(random.Random(SEED).sample(blocks, COUNT))
    selected = [row for row in rows if row["block_id"] in keep]
    excluded = [row for row in rows if row["block_id"] not in keep]
    assert Counter(row["group_raw"] for row in selected) == {"R": COUNT, "U": COUNT}

    args.out.mkdir(parents=True, exist_ok=False)
    manifest = args.out / "dataset_manifest.csv"
    save_csv(manifest, ("block_id", *FIELDS), selected)
    save_csv(args.out / "excluded_blocks.csv", ("block_id", *FIELDS), excluded)
    for row in selected:
        for field in FEATURES:
            row[field] = int(row[field])
    balance = characteristics("main", selected)
    save_csv(args.out / "group_characteristics.csv",
             ("stage", "group", "metric", "n", "minimum", "q1", "median", "q3", "maximum"), balance)
    checksum = sha256(manifest.read_bytes())
    save_json(args.out / "selection.json", {
        "experiment": "rdsu05-main-v1", "pilot_manifest_sha256": sha256(source.read_bytes()),
        "method": "Random(42).sample(sorted(block_ids), 75)", "seed": SEED,
        "selected_blocks": sorted(keep), "excluded_blocks": sorted(set(blocks) - keep),
        "count_per_group": COUNT, "dataset_manifest_sha256": checksum,
        "selection_script_sha256": sha256(Path(__file__).read_bytes()),
    })
    print("Selected blocks:", len(keep))
    print("Excluded blocks:", " ".join(sorted(set(blocks) - keep)))
    print("Manifest SHA-256:", checksum)
    for row in balance:
        if row["metric"] in ("edit_scale", "old_bytes", "edit_regions"):
            print(row["group"], row["metric"], "median", row["median"], "IQR", row["q1"], row["q3"])


if __name__ == "__main__":
    main()
