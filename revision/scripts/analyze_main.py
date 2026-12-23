"""Описательные таблицы и точные условные проверки по готовым метрикам."""

import argparse
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from statistics import median

from measure import ALGORITHMS
from pilot import save_csv
from view_pilot import load_csv


ALTERNATIVES = ALGORITHMS[1:]
METRICS = ("L", "E", "h")


def signed_test(weights, positive):
    """Двусторонняя вероятность при всех независимых сменах знака."""
    distribution = Counter({0: 1})
    for weight in weights:
        shifted = Counter({total + weight: n for total, n in distribution.items()})
        distribution += shifted
    center_twice = sum(weights)
    observed = abs(2 * positive - center_twice)
    return sum(n for total, n in distribution.items() if abs(2 * total - center_twice) >= observed) / 2**len(weights)


def wilcoxon(differences):
    nonzero = sorted((abs(diff), diff > 0) for diff in differences if diff)
    if not nonzero:
        return None, None
    weights = []
    positive = 0
    first_rank = 1
    for _, tied in groupby(nonzero, key=lambda item: item[0]):
        group = list(tied)
        weight = 2 * first_rank + len(group) - 1
        weights.extend([weight] * len(group))
        positive += weight * sum(sign for _, sign in group)
        first_rank += len(group)
    return min(positive, sum(weights) - positive) / 2, signed_test(weights, positive)


def holm(rows, family_size):
    previous = 0
    available = sorted((row for row in rows if row["p"] is not None), key=lambda row: row["p"])
    for rank, row in enumerate(available):
        previous = max(previous, min(1.0, row["p"] * (family_size - rank)))
        row["p_holm"] = previous


def describe(values):
    return dict(n=len(values), median=median(values), total=sum(values),
                positive=sum(x > 0 for x in values), zero=values.count(0), negative=sum(x < 0 for x in values))


def test_record(values, **labels):
    count = sum(x != 0 for x in values)
    return {
        **labels, **describe(values), "nonzero": count,
        "minimum_two_sided_p": 2 ** (1 - count) if count else None,
        "nonzero_values": " ".join(map(str, sorted(x for x in values if x))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurement", type=Path)
    parser.add_argument("selection", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = load_csv(args.measurement, "extended_metrics.csv")
    manifest = load_csv(args.selection, "dataset_manifest.csv")
    by_id = defaultdict(dict)
    for row in rows:
        assert row["apply_ok"] == row["repeat_ok"] == "1"
        by_id[row["candidate_id"]][row["algorithm"]] = row
    assert len(rows) == 3 * len(manifest) and len(by_id) == len(manifest)
    repeat_counts = Counter((r["group_raw"], r["group_normalized"]) for r in manifest)
    save_csv(args.out / "repetition_comparison.csv", ("group_raw", "group_normalized", "n"), [
        {"group_raw": r, "group_normalized": n, "n": repeat_counts[r, n]}
        for r in ("R", "U") for n in ("R", "U")
    ])
    results = []
    for member in manifest:
        cid = member["candidate_id"]
        row = {field: member[field] for field in ("block_id", "candidate_id", "group_raw", "group_normalized", "edit_scale")}
        for key in METRICS:
            for algorithm in ALGORITHMS:
                row[f"{key}_{algorithm}"] = int(by_id[cid][algorithm][key])
            for algorithm in ALTERNATIVES:
                row[f"delta_{key}_{algorithm}"] = row[f"{key}_myers"] - row[f"{key}_{algorithm}"]
        results.append(row)
    save_csv(args.out / "results.csv", list(results[0]), results)

    summary = []
    deltas = []
    tests = []
    for criterion in ("raw", "normalized"):
        for group in ("R", "U"):
            members = [r for r in results if r[f"group_{criterion}"] == group]
            for key in METRICS:
                for algorithm in ALGORITHMS:
                    values = [r[f"{key}_{algorithm}"] for r in members]
                    summary.append(dict(criterion=criterion, group=group, metric=key, algorithm=algorithm,
                                        n=len(values), median=median(values), total=sum(values)))
                for algorithm in ALTERNATIVES:
                    values = [r[f"delta_{key}_{algorithm}"] for r in members]
                    deltas.append(dict(criterion=criterion, group=group, metric=key,
                                       algorithm=algorithm, **describe(values)))
                    if criterion == "raw" and key == "L":
                        statistic, p = wilcoxon(values)
                        tests.append(test_record(values, group=group, algorithm=algorithm,
                                                 W=statistic, p=p, p_holm=None))
    holm(tests, 4)
    for name, records in (("summary", summary), ("delta_summary", deltas), ("wilcoxon", tests)):
        save_csv(args.out / f"{name}.csv", list(records[0]), records)

    blocks = defaultdict(dict)
    for row in results:
        blocks[row["block_id"]][row["group_raw"]] = row
    interaction = []
    for block_id, members in blocks.items():
        r, u = members["R"], members["U"]
        interaction.append({
            "block_id": block_id, "edit_scale_R_minus_U": int(r["edit_scale"]) - int(u["edit_scale"]),
            **{name: r[f"delta_L_{name}"] - u[f"delta_L_{name}"] for name in ALTERNATIVES},
        })
    save_csv(args.out / "block_interaction.csv", list(interaction[0]), interaction)
    interaction_tests = []
    for algorithm in ALTERNATIVES:
        values = [r[algorithm] for r in interaction]
        weights = [abs(diff) for diff in values if diff]
        p = signed_test(weights, sum(diff for diff in values if diff > 0)) if weights else None
        interaction_tests.append(test_record(values, algorithm=algorithm, p=p, p_holm=None))
    holm(interaction_tests, 2)
    save_csv(args.out / "interaction_tests.csv", list(interaction_tests[0]), interaction_tests)
    with (args.out / "wilcoxon.txt").open("w", encoding="utf-8") as stream:
        print("Delta = Myers - alternative; alpha = 0.05; zeros excluded from ranks.", file=stream)
        print("Two-sided exact sign distribution with averaged tied ranks; Holm family of four.", file=stream)
        for row in tests:
            print(row, file=stream)
        print("\nMatched R-U interaction: exact sign flips of block differences, Holm family of two.", file=stream)
        print("P-values are conditional on sign exchangeability; this is observational matching.", file=stream)
        for row in interaction_tests:
            print(row, file=stream)
    print(f"Analyzed {len(results)} pairs in {len(blocks)} matched blocks")
    print((args.out / "wilcoxon.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
