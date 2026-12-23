"""Пилот единого отбора пар из закреплённой истории coreutils."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import subprocess
import sys

from repetition import EDIT_RADIUS, FRAGMENT_LINES, edit_regions, git_lines, scores


EXPERIMENT = "rdsu05-revision-v1"
HEAD = "f9b160571b07ed363dd8806bdd512c69129cc98a"
HISTORY_LIMIT = 10_000
SEED = 42
MAX_BYTES = 250_000
MIN_EDITS = 2
MAX_EDITS = 600
EDIT_RATIO = 1.5
SIZE_RATIO = 2
REGION_GAP = 1
FIELDS = (
    "experiment candidate_id order commit parent path status old_blob new_blob "
    "old_bytes new_bytes old_lines new_lines edit_scale edit_regions "
    "repeat_score_raw repeat_score_normalized repeat_score_legacy "
    "group_raw group_normalized group_legacy path_family before_sha256 after_sha256 reason"
).split()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def c_path(path):
    return Path(path).suffix.lower() in {".c", ".h"}


def file_changes(repo, parent, commit):
    payload = git(repo, "diff-tree", "-r", "--raw", "--no-abbrev", "--no-commit-id",
                  "--find-renames=50%", "-l0", "-z", parent, commit)
    items = iter(payload.split(b"\0"))
    for header in items:
        if not header:
            break
        old_mode, new_mode, old_blob, new_blob, status = header[1:].decode("ascii").split()
        old_path = next(items).decode("utf-8", errors="surrogateescape")
        path = next(items).decode("utf-8", errors="surrogateescape") if status[0] in "RC" else old_path
        yield old_mode, new_mode, old_blob, new_blob, status, old_path, path


def root_path(families, path):
    while path in families:
        path = families[path]
    return path


def link_paths(families, old, new):
    left = root_path(families, old)
    right = root_path(families, new)
    if left != right:
        first, second = sorted((left, right))
        families[second] = first


def discover(repo, history, out):
    families = {}
    candidates = []
    skipped_commits = []
    renames = []
    outside_c = 0
    for index, record in enumerate(history, 1):
        commit, *parents = record.split()
        if len(parents) != 1:
            skipped_commits.append({
                "commit": commit, "parents": " ".join(parents),
                "reason": "root_commit" if not parents else "merge_commit",
            })
            continue
        parent = parents[0]
        for old_mode, new_mode, old_blob, new_blob, status, old_path, path in file_changes(repo, parent, commit):
            if status.startswith("R"):
                link_paths(families, old_path, path)
                renames.append({"commit": commit, "status": status, "old_path": old_path, "path": path})
            if not (c_path(old_path) or c_path(path)):
                outside_c += 1
                continue
            reason = {"A": "added_file", "D": "deleted_file", "R": "renamed_file",
                      "C": "copied_file", "T": "changed_file_type"}.get(status[0], "")
            if not reason and status != "M":
                reason = "other_git_status"
            if not reason and {old_mode, new_mode} - {"100644", "100755"}:
                reason = "not_regular_file"
            # Байтовое представление ключа однозначно даже для нестандартных путей.
            key = f"{commit}\0{path}".encode("utf-8", errors="surrogateescape")
            candidates.append({
                "experiment": EXPERIMENT,
                "candidate_id": "RDSU05V1-" + sha256(key)[:24],
                "commit": commit, "parent": parent, "path": path, "status": status,
                "old_blob": old_blob, "new_blob": new_blob, "reason": reason,
            })
        if index % 1000 == 0:
            print(f"History {index}/{len(history)}", flush=True)

    candidates.sort(key=lambda row: (row["commit"], row["path"], row["status"]))
    random.Random(SEED).shuffle(candidates)
    for order, row in enumerate(candidates, 1):
        row["order"] = order
        row["path_family"] = root_path(families, row["path"])
        # CSV содержит читаемое обратимое представление не-UTF-8 байтов.
        for field in ("path", "path_family"):
            row[field] = row[field].encode("utf-8", errors="backslashreplace").decode()
    assert len({row["candidate_id"] for row in candidates}) == len(candidates)
    save_csv(out / "excluded_commits.csv", ("commit", "parents", "reason"), skipped_commits)
    save_csv(out / "rename_links.csv", ("commit", "status", "old_path", "path"), [
        {k: v.encode("utf-8", errors="backslashreplace").decode() for k, v in rename.items()}
        for rename in renames
    ])
    return candidates, Counter(row["reason"] for row in skipped_commits), outside_c, len(renames)


def read_blob(process, object_id):
    process.stdin.write(object_id.encode("ascii") + b"\n")
    process.stdin.flush()
    header = process.stdout.readline().split()
    if len(header) != 3 or header[1] != b"blob":
        raise RuntimeError(f"Git object is not a readable blob: {object_id}")
    size = int(header[2])
    content = process.stdout.read(size)
    if len(content) != size or process.stdout.read(1) != b"\n":
        raise RuntimeError(f"Incomplete Git blob: {object_id}")
    return size, content if size <= MAX_BYTES else None


def eligible_pool(repo, candidates):
    seen = set()
    pool = []
    pool_regions = []
    with subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as blobs:
        for row in candidates:
            if row["order"] % 2000 == 0:
                print(f"Candidate checks {row['order']}/{len(candidates)}", flush=True)
            if row["reason"]:
                continue
            signature = (row["old_blob"], row["new_blob"])
            if signature[0] == signature[1]:
                row["reason"] = "unchanged_content"
                continue
            if signature in seen:
                row["reason"] = "duplicate_versions"
                continue
            seen.add(signature)
            old_size, before = read_blob(blobs, signature[0])
            new_size, after = read_blob(blobs, signature[1])
            row.update(old_bytes=old_size, new_bytes=new_size)
            if before is None or after is None:
                row["reason"] = "file_size"
                continue
            if b"\0" in before or b"\0" in after:
                row["reason"] = "binary_nul"
                continue
            try:
                before_text = before.decode("utf-8")
                after_text = after.decode("utf-8")
            except UnicodeDecodeError:
                row["reason"] = "invalid_utf8"
                continue
            old = git_lines(before_text)
            new = git_lines(after_text)
            regions = edit_regions(old, new)
            scale = sum(j - i + l - k for i, j, k, l in regions)
            row.update(edit_scale=scale, edit_regions=len(regions), old_lines=len(old), new_lines=len(new))
            if not MIN_EDITS <= scale <= MAX_EDITS:
                row["reason"] = "edit_scale_above" if scale > MAX_EDITS else "edit_scale_below"
                continue
            row.update(before_sha256=sha256(before), after_sha256=sha256(after))
            pool.append(row)
            pool_regions.append(regions)
        blobs.stdin.close()
        if blobs.wait():
            raise RuntimeError("git cat-file --batch завершился с ошибкой")
    return pool, pool_regions


def classify(repo, pool, pool_regions):
    with subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as blobs:
        for index, (row, regions) in enumerate(zip(pool, pool_regions, strict=True), 1):
            _, before = read_blob(blobs, row["old_blob"])
            _, after = read_blob(blobs, row["new_blob"])
            before_text = before.decode("utf-8")
            after_text = after.decode("utf-8")
            old, new = git_lines(before_text), git_lines(after_text)
            for field, score in zip(("raw", "normalized", "legacy"),
                                    scores(before_text, after_text, old, new, regions)):
                row[f"repeat_score_{field}"] = score
                row[f"group_{field}"] = "R" if score else "U"
            if index % 1000 == 0:
                print(f"Repeat scores {index}/{len(pool)}", flush=True)
        blobs.stdin.close()
        if blobs.wait():
            raise RuntimeError("git cat-file --batch завершился с ошибкой")


def compatible(left, right):
    return (
        left["commit"] != right["commit"] and left["path_family"] != right["path_family"]
        and left["path"] != right["path"]
        and max(left["old_bytes"], right["old_bytes"]) <= SIZE_RATIO * min(left["old_bytes"], right["old_bytes"])
        and abs(left["edit_regions"] - right["edit_regions"]) <= REGION_GAP
    )


def match(pool):
    index = {}
    for group in ("R", "U"):
        rows = sorted((row for row in pool if row["group_raw"] == group), key=lambda row: row["edit_scale"])
        index[group] = ([row["edit_scale"] for row in rows], rows)

    def partners(row):
        other = "U" if row["group_raw"] == "R" else "R"
        scales, rows = index[other]
        low = bisect_left(scales, row["edit_scale"] / EDIT_RATIO)
        high = bisect_right(scales, row["edit_scale"] * EDIT_RATIO)
        return (other_row for other_row in rows[low:high] if compatible(row, other_row))

    # Сначала обрабатываем кандидатов с редкими сочетаниями характеристик.
    counts = {row["candidate_id"]: sum(1 for _ in partners(row)) for row in pool}
    ordered = sorted(pool, key=lambda row: (counts[row["candidate_id"]], row["order"]))
    used_commits = set()
    used_paths = set()
    used_families = set()
    blocks = []

    def available(row):
        return (
            row["commit"] not in used_commits and row["path"] not in used_paths
            and row["path_family"] not in used_families
        )

    def distance(left, right):
        return (
            abs(math.log2(left["edit_scale"] / right["edit_scale"]))
            + abs(math.log2(left["old_bytes"] / right["old_bytes"]))
            + abs(left["edit_regions"] - right["edit_regions"])
        )

    for row in ordered:
        if not counts[row["candidate_id"]] or not available(row):
            continue
        partner = min(
            (other for other in partners(row) if available(other)),
            key=lambda other: (distance(row, other), other["order"]),
            default=None,
        )
        if partner is None:
            continue
        pair = (row, partner) if row["group_raw"] == "R" else (partner, row)
        blocks.append((*pair, distance(*pair)))
        for member in pair:
            used_commits.add(member["commit"])
            used_paths.add(member["path"])
            used_families.add(member["path_family"])
    return blocks, counts


FEATURES = ("edit_scale", "old_bytes", "new_bytes", "old_lines", "new_lines", "edit_regions")


def characteristics(stage, rows):
    result = []
    for group in ("R", "U"):
        members = [row for row in rows if row["group_raw"] == group]
        for field in FEATURES:
            values = [row[field] for row in members]
            row = {"stage": stage, "group": group, "metric": field, "n": len(values)}
            if values:
                q1, median, q3 = statistics.quantiles(values, n=4, method="inclusive") if len(values) > 1 else values * 3
                row.update(minimum=min(values), q1=q1, median=median, q3=q3, maximum=max(values))
            result.append(row)
    return result


def write_results(out, candidates, pool, blocks, counts, requested):
    chosen_blocks = blocks if requested is None else blocks[:requested]
    chosen = []
    block_rows = []
    selected_ids = set()
    for number, (r, u, distance) in enumerate(blocks, 1):
        block_id = f"RDSU05V1-B{number:04d}"
        in_preview = number <= len(chosen_blocks)
        block = {"block_id": block_id, "r_id": r["candidate_id"], "u_id": u["candidate_id"],
                 "distance": distance, "in_preview": int(in_preview)}
        block.update({f"r_minus_u_{key}": r[key] - u[key] for key in FEATURES})
        block_rows.append(block)
        for member in (r, u):
            selected_ids.add(member["candidate_id"])
            if in_preview:
                chosen.append({"block_id": block_id, **member})

    flat = [row for r, u, _ in blocks for row in (r, u)]
    decisions = []
    for row in pool:
        cid = row["candidate_id"]
        count = counts[cid]
        if cid in selected_ids:
            decision = "matched"
        elif not count:
            decision = "outside_common_support"
        else:
            decision = "unmatched_after_unique_greedy"
        decisions.append({"candidate_id": cid, "initial_partners": count, "decision": decision})

    save_csv(out / "candidate_log.csv", FIELDS, candidates)
    save_csv(out / "candidate_pool.csv", FIELDS, pool)
    save_csv(out / "matching_decisions.csv", ("candidate_id", "initial_partners", "decision"), decisions)
    save_csv(out / "matched_blocks.csv",
             ("block_id", "r_id", "u_id", "distance", "in_preview", *(f"r_minus_u_{x}" for x in FEATURES)),
             block_rows)
    save_csv(out / "pilot_manifest.csv", ("block_id", *FIELDS), chosen)
    group_rows = characteristics("pool", pool) + characteristics("matched", flat)
    if requested is not None:
        group_rows += characteristics("preview", chosen)
    save_csv(out / "group_characteristics.csv",
             ("stage", "group", "metric", "n", "minimum", "q1", "median", "q3", "maximum"), group_rows)
    comparisons = Counter((r["group_raw"], r["group_normalized"]) for r in pool)
    legacy_comparisons = Counter((r["group_raw"], r["group_legacy"]) for r in pool)
    comparison_rows = [
        {"reference": label, "group_raw": r, "group_other": other, "n": table[r, other]}
        for label, table in (("normalized", comparisons), ("legacy", legacy_comparisons))
        for r in ("R", "U") for other in ("R", "U")
    ]
    save_csv(out / "repetition_comparison.csv", ("reference", "group_raw", "group_other", "n"), comparison_rows)

    duplicates = {
        "commit": len(flat) - len({r["commit"] for r in flat}),
        "path": len(flat) - len({r["path"] for r in flat}),
        "path_family": len(flat) - len({r["path_family"] for r in flat}),
        "version_pair": len(flat) - len({(r["before_sha256"], r["after_sha256"]) for r in flat}),
    }
    assert not any(duplicates.values()), duplicates
    return {
        "eligible_groups": dict(Counter(r["group_raw"] for r in pool)),
        "candidate_exclusions": dict(Counter(r["reason"] for r in candidates if r["reason"])),
        "matching_decisions": dict(Counter(row["decision"] for row in decisions)),
        "matched_blocks": len(blocks),
        "preview_requested_per_group": requested,
        "preview_blocks": len(chosen_blocks),
        "score_diff_raw_normalized": sum(r["repeat_score_raw"] != r["repeat_score_normalized"] for r in pool),
        "group_diff_raw_normalized": comparisons["R", "U"] + comparisons["U", "R"],
        "score_diff_normalized_legacy": sum(r["repeat_score_normalized"] != r["repeat_score_legacy"] for r in pool),
        "group_diff_normalized_legacy": sum(r["group_normalized"] != r["group_legacy"] for r in pool),
        "duplicates_in_matched": duplicates,
        "extra_records_with_shared_parent": len(flat) - len({r["parent"] for r in flat}),
        "candidate_commits_also_observed_as_parents": len({r["commit"] for r in flat} & {r["parent"] for r in flat}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, help="число блоков для предварительного манифеста")
    args = parser.parse_args()
    if args.count is not None and args.count < 1:
        parser.error("--count должен быть положительным")

    repo, out = args.repo.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    history_bytes = git(repo, "rev-list", "--parents", f"--max-count={HISTORY_LIMIT}", HEAD)
    history = history_bytes.decode("ascii").splitlines()
    (out / "history_with_parents.txt").write_bytes(history_bytes)
    protocol = {
        "experiment": EXPERIMENT, "repository": git(repo, "remote", "get-url", "origin").decode().strip(),
        "observed_head": git(repo, "rev-parse", "HEAD").decode().strip(),
        "history_tip": HEAD, "history_last_entry": history[-1].split()[0],
        "history_limit": HISTORY_LIMIT, "history_list_sha256": sha256(history_bytes),
        "git": git(repo, "--version").decode().strip(), "python": sys.version.split()[0],
        "seed": SEED, "max_file_bytes_each": MAX_BYTES, "edit_scale_min": MIN_EDITS, "edit_scale_max": MAX_EDITS,
        "repeat_fragment_lines": FRAGMENT_LINES, "repeat_radius": EDIT_RADIUS,
        "primary_criterion": "repeat_score_raw", "rename_similarity_percent": 50,
        "edit_ratio_limit": EDIT_RATIO, "old_bytes_ratio_limit": SIZE_RATIO, "edit_region_gap_limit": REGION_GAP,
        "matching": "initial candidate degree, shuffled order, greedy minimum distance, unique global IDs",
        "invocation": sys.argv, "script_sha256": sha256(Path(__file__).read_bytes()),
        "repetition_module_sha256": sha256(Path(__file__).with_name("repetition.py").read_bytes()),
    }
    save_json(out / "protocol.json", protocol)
    print(f"History: {len(history)} commits; seed={SEED}; HEAD={HEAD}", flush=True)
    candidates, skipped, outside_c, renames = discover(repo, history, out)
    print(f"C/H changes recorded: {len(candidates)}", flush=True)
    pool, pool_regions = eligible_pool(repo, candidates)
    print(f"Eligible pool: {len(pool)}", flush=True)
    classify(repo, pool, pool_regions)
    print("Matching R-U blocks", flush=True)
    blocks, counts = match(pool)
    summary = write_results(out, candidates, pool, blocks, counts, args.count)
    summary.update(history_commits=len(history), excluded_commits=dict(skipped), non_c_changes=outside_c,
                   rename_links=renames, candidates_examined=len(candidates), eligible=len(pool))
    save_json(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
