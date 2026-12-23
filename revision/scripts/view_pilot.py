"""Короткие таблицы пилота для терминала. Полные данные остаются в CSV."""

import argparse
import csv
import json
from pathlib import Path


def load_csv(folder, name):
    with (folder / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=";"))


def show_summary(folder):
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    print("Commits:", summary["history_commits"])
    print("C/H candidates:", summary["candidates_examined"])
    print("Excluded:", summary["candidates_examined"] - summary["eligible"])
    print("Eligible R:", summary["eligible_groups"].get("R", 0))
    print("Eligible U:", summary["eligible_groups"].get("U", 0))
    print("Matched R-U blocks:", summary["matched_blocks"])
    print("Raw / normalized: different scores =", summary["score_diff_raw_normalized"])
    print("Raw / normalized: changed groups   =", summary["group_diff_raw_normalized"])
    print("Duplicates in matched blocks:")
    for field, n in summary["duplicates_in_matched"].items():
        print(f"  {field}: {n}")
    print("Extra observations with a shared parent:", summary["extra_records_with_shared_parent"])
    print("Selected commits also found as parents:", summary["candidate_commits_also_observed_as_parents"])


def show_balance(folder):
    rows = load_csv(folder, "group_characteristics.csv")
    print(f"{'Stage':<9} {'Group':<5} {'Metric':<15} {'N':>5} {'Min':>8} {'Q1':>9} {'Median':>9} {'Q3':>9} {'Max':>8}")
    for row in rows:
        if row["stage"] not in ("pool", "matched") or row["metric"] not in ("edit_scale", "old_bytes", "edit_regions"):
            continue
        sizes = " ".join(f"{row[key]:>9}" for key in ("minimum", "q1", "median", "q3", "maximum"))
        print(f"{row['stage']:<9} {row['group']:<5} {row['metric']:<15} {row['n']:>5} {sizes}")


def show_manifest(folder):
    rows = load_csv(folder, "pilot_manifest.csv")
    for row in rows[:4]:
        print(f"{row['block_id']}  {row['group_raw']}  {row['candidate_id']}")
        print(f"  {row['path']}")
        print(f"  commit {row['commit']}   parent {row['parent']}")
        print(f"  repeat_score raw={row['repeat_score_raw']} normalized={row['repeat_score_normalized']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("table", choices=("summary", "balance", "manifest"))
    args = parser.parse_args()
    {"summary": show_summary, "balance": show_balance, "manifest": show_manifest}[args.table](args.folder)


if __name__ == "__main__":
    main()
