"""Контроль целостности выгрузки и ограничений на сопоставленные блоки."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from view_pilot import load_csv


def verify(folder):
    protocol = json.loads((folder / "protocol.json").read_text(encoding="utf-8"))
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    history = (folder / "history_with_parents.txt").read_bytes()
    assert hashlib.sha256(history).hexdigest() == protocol["history_list_sha256"], "Хеш списка истории"
    records = [line.split() for line in history.decode("ascii").splitlines()]
    parents = {commit: commits for commit, *commits in records}
    assert len(parents) == summary["history_commits"], "Размер списка истории"

    candidates = load_csv(folder, "candidate_log.csv")
    pool = load_csv(folder, "candidate_pool.csv")
    blocks = load_csv(folder, "matched_blocks.csv")
    manifest = load_csv(folder, "pilot_manifest.csv")
    eligible = {row["candidate_id"]: row for row in pool}
    assert len(candidates) == summary["candidates_examined"], "Журнал кандидатов"
    assert len({row["candidate_id"] for row in candidates}) == len(candidates), "Повтор идентификатора"
    assert [row for row in candidates if not row["reason"]] == pool, "Журнал и пул расходятся"
    assert len(pool) == len(eligible) == summary["eligible"], "Размер пула"
    assert Counter(row["group_raw"] for row in pool) == summary["eligible_groups"], "Размеры групп"
    assert len(blocks) == summary["matched_blocks"], "Число блоков"
    assert len(manifest) == 2 * summary["preview_blocks"], "Размер предварительного манифеста"

    for row in pool:
        assert parents[row["commit"]] == [row["parent"]], row["candidate_id"]
        assert row["experiment"] == protocol["experiment"], row["candidate_id"]
        for field in ("raw", "normalized", "legacy"):
            group = "R" if int(row[f"repeat_score_{field}"]) > 0 else "U"
            assert row[f"group_{field}"] == group, row["candidate_id"]

    members = []
    preview = []
    for block in blocks:
        r, u = eligible[block["r_id"]], eligible[block["u_id"]]
        assert (r["group_raw"], u["group_raw"]) == ("R", "U"), block["block_id"]
        edits = [int(row["edit_scale"]) for row in (r, u)]
        sizes = [int(row["old_bytes"]) for row in (r, u)]
        sections = [int(row["edit_regions"]) for row in (r, u)]
        assert max(edits) <= min(edits) * protocol["edit_ratio_limit"], block["block_id"]
        assert max(sizes) <= min(sizes) * protocol["old_bytes_ratio_limit"], block["block_id"]
        assert max(sections) - min(sections) <= protocol["edit_region_gap_limit"], block["block_id"]
        members.extend((r, u))
        if block["in_preview"] == "1":
            preview.extend({"block_id": block["block_id"], **row} for row in (r, u))

    assert preview == manifest, "Манифест расходится со списком блоков"
    for keys in (("commit",), ("path",), ("path_family",), ("before_sha256", "after_sha256")):
        n = len({tuple(row[key] for key in keys) for row in members})
        print(f"Matched duplicate count ({', '.join(keys)}): {len(members) - n}")
        assert n == len(members), keys
    blobs = Counter(row[field] for row in members for field in ("old_blob", "new_blob"))
    print("Git blobs shared across observations:", sum(n > 1 for n in blobs.values()))
    print(f"Checked {len(pool)} eligible pairs and {len(blocks)} matched blocks")
    print("All recorded matching limits verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    verify(parser.parse_args().folder)
