"""Измерение и проверка патчей на зафиксированном манифесте."""

import argparse
import csv
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from pilot import save_csv, save_json, sha256


ALGORITHMS = ("myers", "patience", "histogram")
HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MARKER = b"\\ No newline at end of file"
DIFF_ARGS = (
    "diff", "--no-index", "--no-color", "--no-ext-diff",
    "--no-textconv", "--no-indent-heuristic", "-U3",
)


def metrics(payload):
    rows = payload.split(b"\n")
    if rows[-1] == b"":
        rows.pop()
    added = deleted = context = service = hunks = 0
    old_left = new_left = 0
    previous_content = False
    for row in rows:
        header = HUNK.match(row)
        if header:
            if old_left or new_left:
                raise ValueError("Неполный блок diff")
            old_left = int(header[2] or b"1")
            new_left = int(header[4] or b"1")
            hunks += 1
            service += 1
            previous_content = False
        elif row == MARKER and previous_content:
            service += 1
            previous_content = False
        elif not hunks and row.startswith((b"diff --git ", b"index ", b"--- ", b"+++ ")):
            service += 1
        elif old_left or new_left:
            if row.startswith(b"+"):
                added += 1
                new_left -= 1
            elif row.startswith(b"-"):
                deleted += 1
                old_left -= 1
            elif row.startswith(b" "):
                context += 1
                old_left -= 1
                new_left -= 1
            else:
                raise ValueError(f"Неизвестная строка в блоке: {row!r}")
            previous_content = True
            if min(old_left, new_left) < 0:
                raise ValueError("Превышена длина блока diff")
        else:
            raise ValueError(f"Неожиданная строка diff: {row!r}")
    if not hunks or old_left or new_left or len(rows) != added + deleted + context + service:
        raise ValueError("Некорректная структура diff")
    return dict(L=len(rows), E=added + deleted, h=hunks, added=added, deleted=deleted,
                context=context, service=service)


def run_git(args, folder):
    env = os.environ.copy()
    env.update(LC_ALL="C", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1")
    return subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True)


def git_success(args, folder):
    result = run_git(args, folder)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return result.stdout


def version(repo, object_id, expected):
    data = git_success(["cat-file", "blob", object_id], repo)
    if sha256(data) != expected:
        raise ValueError(f"Не совпала контрольная сумма Git-объекта {object_id}")
    return data


def diff(case, algorithm, ext):
    result = run_git([*DIFF_ARGS, f"--diff-algorithm={algorithm}", f"before{ext}", f"after{ext}"], case)
    if result.returncode != 1 or not result.stdout:
        raise RuntimeError(f"git diff: код {result.returncode}\n{result.stderr.decode(errors='replace')}")
    return result.stdout


def verify_patch(patch, before, after, ext):
    with TemporaryDirectory() as work:
        root = Path(work)
        (root / f"before{ext}").write_bytes(before)
        (root / "change.diff").write_bytes(patch)
        git_success(["apply", "--no-index", "--check", "--whitespace=nowarn", "change.diff"], root)
        git_success(["apply", "--no-index", "--whitespace=nowarn", "change.diff"], root)
        if (root / f"after{ext}").read_bytes() != after:
            raise ValueError("Применённый патч не восстановил целевой файл")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source = args.selection / "dataset_manifest.csv"
    protocol = json.loads((args.selection / "selection.json").read_text(encoding="utf-8"))
    digest = protocol["dataset_manifest_sha256"]
    if sha256(source.read_bytes()) != digest:
        raise ValueError("Нарушена контрольная сумма зафиксированного манифеста")
    with source.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    cases = out / "dataset"
    cases.mkdir()
    print("Fixed manifest SHA-256:", digest, flush=True)
    save_json(out / "measurement_protocol.json", {
        "experiment": protocol["experiment"], "manifest_sha256": digest,
        "git": git_success(["--version"], args.repo).decode().strip(),
        "options": list(DIFF_ARGS), "algorithms": ALGORITHMS, "control_repeats": 1,
        "locale": "C", "git_system_and_global_config": "disabled",
    })
    records = []
    for i, row in enumerate(rows, 1):
        cid = row["candidate_id"]
        case = cases / cid
        case.mkdir()
        ext = Path(row["path"]).suffix.lower()
        before = version(args.repo, row["old_blob"], row["before_sha256"])
        after = version(args.repo, row["new_blob"], row["after_sha256"])
        # Отдельный каталог исключает влияние атрибутов рабочего дерева coreutils.
        with TemporaryDirectory() as work:
            root = Path(work)
            for name, blob in (("before", before), ("after", after)):
                (root / f"{name}{ext}").write_bytes(blob)
                (case / f"{name}{ext}").write_bytes(blob)
            save_json(case / "metadata.json", row | {"measurement_experiment": protocol["experiment"]})
            for algorithm in ALGORITHMS:
                patch = diff(root, algorithm, ext)
                (case / f"{algorithm}.diff").write_bytes(patch)
                record = {
                    "block_id": row["block_id"], "candidate_id": cid, "group_raw": row["group_raw"],
                    "group_normalized": row["group_normalized"], "algorithm": algorithm,
                    **metrics(patch), "diff_sha256": sha256(patch), "apply_ok": 0, "repeat_ok": 0,
                }
                verify_patch(patch, before, after, ext)
                record["apply_ok"] = 1
                records.append(record)
        print(f"Measured {i}/{len(rows)} {cid}", flush=True)

    for i, row in enumerate(rows, 1):
        case = cases / row["candidate_id"]
        ext = Path(row["path"]).suffix.lower()
        for record in records[(i - 1) * len(ALGORITHMS):i * len(ALGORITHMS)]:
            algorithm = record["algorithm"]
            repeated = diff(case, algorithm, ext)
            (case / f"{algorithm}_repeat.diff").write_bytes(repeated)
            if repeated != (case / f"{algorithm}.diff").read_bytes():
                raise ValueError(f"Расхождение контрольного повтора: {row['candidate_id']} {algorithm}")
            record["repeat_ok"] = 1
        if i % 25 == 0:
            print(f"Repeated {i}/{len(rows)}", flush=True)

    if sha256(source.read_bytes()) != digest:
        raise ValueError("Манифест изменился во время измерения")
    save_csv(out / "extended_metrics.csv", list(records[0]), records)
    summary = {"pairs": len(rows), "diffs": len(records), "apply_ok": sum(r["apply_ok"] for r in records),
               "repeat_ok": sum(r["repeat_ok"] for r in records), "manifest_sha256": digest}
    save_json(out / "measurement_summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
