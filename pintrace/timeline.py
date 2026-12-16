"""Three-state history. No bisection or interpolation across unknowns."""
from __future__ import annotations


def _event(previous, current):
    if current == "unknown":
        return "证据不足" if previous != "unknown" else "继续未知"
    if previous is None:
        return "起始连通" if current == "pass" else "起始已断开"
    if previous == "unknown":
        return "缺口后连通" if current == "pass" else "缺口后已断开"
    if previous == current:
        return "保持连通" if current == "pass" else "仍然断开"
    return "确认恢复" if current == "pass" else "确认断开"


def summarize(rows: list[dict]) -> dict:
    """Annotate records and summarize observed and confirmed events separately."""
    first_fail = first_break = last_pass = None
    exact = False
    prev = None
    previous_id = None
    gaps, restored = [], []
    for row in rows:
        key, state = row["id"], row["state"]
        row["event"] = _event(prev, state)
        if state == "unknown":
            if prev != "unknown":
                gaps.append(dict(first=key, last=key, before=previous_id, after=None))
            else:
                gaps[-1]["last"] = key
        elif prev == "unknown":
            gaps[-1]["after"] = key
        if first_fail is None:
            if state == "fail":
                first_fail = key
                exact = prev == "pass" and not gaps
            elif state == "pass":
                last_pass = key
        if prev == "pass" and state == "fail" and first_break is None:
            first_break = key
        if prev == "fail" and state == "pass":
            restored.append(key)
        prev, previous_id = state, key
    return dict(first_fail=first_fail, first_break=first_break, first_is_exact=exact,
                last_pass=last_pass if first_fail else None, restored=restored, gaps=gaps)
