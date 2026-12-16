"""One complete, read-only scan of all selected revisions."""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from . import __version__
from .graph import IdentityBook, evaluate, unknown
from .inputs import Manifest, Reader
from .model import require
from .replay import Delta, replay
from .report import render_html
from .timeline import summarize


def analyze(manifest: Manifest, *, exporter=None, cache: Path | None = None, trial_limit=512,
            progress=None) -> dict:
    require(isinstance(trial_limit, int) and 2 <= trial_limit <= 65536,
            "bad_budget", "核验次数须在 2 至 65536 之间。")
    start = time.perf_counter_ns()
    reader = Reader(manifest, exporter=exporter, cache=cache)
    readings = {}
    rules = manifest.rules
    exports = hits = 0
    for index, shot in enumerate(manifest.snapshots, 1):
        if progress:
            progress(index, len(manifest.snapshots), shot.id)
        r = readings[shot.id] = reader.read(shot)
        exports += r.exports
        hits += (r.cache == "hit")
    book = IdentityBook(rules, (r.board for r in readings.values() if r.board is not None))
    rows = []
    prev = None
    for shot in manifest.snapshots:
        r = readings[shot.id]
        board = r.board
        tick = time.perf_counter_ns()
        v = evaluate(board, rules, book) if board is not None else unknown(r.code, r.reason)
        usable = board if v["state"] != "unknown" else None
        change = Delta(prev, usable).change if prev is not None and usable is not None else None
        prev = usable
        if r.code == "cache_write":
            v["reason"] += " 本次导出未写入缓存。"
        elapsed = r.elapsed_ms + (time.perf_counter_ns() - tick) / 1e6
        rows.append(dict(v, id=shot.id, note=shot.note, input_type=shot.kind,
                         fingerprint=r.fingerprint, cache=r.cache, elapsed_ms=round(elapsed, 3),
                         change=change))
    summary = summarize(rows)
    proof = None
    if manifest.replay:
        a, b = manifest.replay
        proof = replay(a, b, readings[a].board, readings[b].board, rules, book, trial_limit=trial_limit)
        order = list(readings)
        if any(r["state"] == "unknown" for r in rows[order.index(a)+1:order.index(b)]):
            proof["reason"] += " 区间内有未知版本，只比较两端，无法据此确定发生时间。"
    counts = {s: sum(r["state"] == s for r in rows) for s in ("pass", "fail", "unknown")}
    metrics = dict(counts, snapshots=len(rows), exports=exports, cache_hits=hits,
                   elapsed_ms=round((time.perf_counter_ns() - start) / 1e6, 3))
    return dict(schema="pintrace-report/1", tool=__version__, title=manifest.title,
                **rules.spec(), snapshots=rows, summary=summary, replay=proof, metrics=metrics)


def validate_destination(manifest: Manifest, out: Path):
    manifest.validate_output(out)
    require(not out.exists() or out.is_dir(), "bad_output", "请选择独立的报告目录。")
    for name in ("report.json", "report.html"):
        file = out / name
        manifest.validate_output(file)
        require(not file.exists() or file.is_file(), "bad_output", "报告目标必须是普通文件。")


def write_report(manifest: Manifest, report: dict, out: Path) -> None:
    """Stage both renderings before replacing either output."""
    validate_destination(manifest, out)
    rendered = {
        "report.json": json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        "report.html": render_html(report),
    }
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    validate_destination(manifest, out)
    pending = {}
    try:
        for name, value in rendered.items():
            fd, tmp = tempfile.mkstemp(dir=out, prefix="pintrace-", suffix=".tmp")
            pending[out / name] = Path(tmp)
            with os.fdopen(fd, "wb") as file:
                file.write(value.encode("utf-8"))
        for path, tmp in pending.items():
            manifest.validate_output(path)
            os.replace(tmp, path)
    finally:
        for tmp in pending.values():
            tmp.unlink(missing_ok=True)
