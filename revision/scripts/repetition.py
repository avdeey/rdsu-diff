"""Фиксированная разметка правки и критерии локальной повторяемости."""

from collections import defaultdict
from difflib import SequenceMatcher


FRAGMENT_LINES = 3
EDIT_RADIUS = 6


def git_lines(text):
    """Разделяем по LF, сохраняя его присутствие в каждой строке."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def edit_regions(old, new):
    return [
        (i, j, k, l)
        for tag, i, j, k, l in SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        if tag != "equal"
    ]


def near_edit(lines, regions):
    near = bytearray(len(lines))
    for i, j, _, _ in regions:
        start = max(0, i - EDIT_RADIUS)
        end = min(len(lines), max(j, i + 1) + EDIT_RADIUS)
        near[start:end] = b"\1" * (end - start)
    return near


def repeat_score(lines, near, normalized=False):
    stripped = [line.strip() for line in lines]
    with_letters = [any(char.isalpha() for char in line) for line in lines]
    keys = stripped if normalized else lines
    occurrences = defaultdict(list)

    for start in range(len(lines) - FRAGMENT_LINES + 1):
        end = start + FRAGMENT_LINES
        if all(stripped[start:end]) and sum(with_letters[start:end]) >= 2:
            occurrences[tuple(keys[start:end])].append(start)

    score = 0
    for starts in occurrences.values():
        if starts[-1] - starts[0] < FRAGMENT_LINES:
            continue
        # Крайних вхождений достаточно для проверки неперекрытия.
        if any(
            (pos - starts[0] >= FRAGMENT_LINES or starts[-1] - pos >= FRAGMENT_LINES)
            and any(near[pos : pos + FRAGMENT_LINES])
            for pos in starts
        ):
            score += 1
    return score


def scores(before_text, after_text, old, new, regions):
    near = near_edit(old, regions)
    raw = repeat_score(old, near)
    normalized = repeat_score(old, near, normalized=True)

    # Старая статья размечала участки по splitlines(), включая файлы без LF.
    legacy_old = before_text.splitlines()
    legacy_new = after_text.splitlines()
    if old == [line + "\n" for line in legacy_old] and new == [
        line + "\n" for line in legacy_new
    ]:
        legacy = normalized
    else:
        legacy = repeat_score(
            legacy_old, near_edit(legacy_old, edit_regions(legacy_old, legacy_new)), normalized=True
        )
    return raw, normalized, legacy
