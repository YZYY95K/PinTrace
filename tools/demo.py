"""Build the offline schematic comparison from checked-in demo inputs."""
from __future__ import annotations

import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))
from tools.accept import EX, STATES, check, digest, verify_case
from pintrace.inputs import load_manifest
from pintrace.run import analyze, write_report


def bundle(out):
    out = out.absolute()
    records = json.loads((ROOT / "docs/observations.json").read_bytes())
    photos, reports, lab = {}, {}, {}
    for key in STATES:
        manifest = load_manifest(EX / f"{key}.json")
        v = analyze(manifest)
        verify_case(key, v)
        if key != "B-one":
            run = ("cold/" if key in ("A", "B") else "reuse/") + key
            check(digest(v) == records["runs"][run]["analysis_sha256"], "独立工程证据 " + key)
        reports[key] = v
        write_report(manifest, v, out / key)
        for item, shot in zip(v["snapshots"], manifest.snapshots):
            # The overview displays measured device timings from observations.
            # The per-run offline timing stays only in the individual report.
            item.pop("elapsed_ms", None)
            if item["state"] != "unknown":
                item["drawing"] = shot.path.stem
                photos[shot.path.stem] = EX / "schematics" / (shot.path.stem + ".png")

    for key in ("B", "B-one"):
        # Keep each R4 control separate. The four-version sequence ends
        # at B00 (no R4). This two-version sequence ends at B00_control.
        group = key + "-control"
        m = load_manifest(EX / (group + ".json"))
        result = analyze(m)
        start, end = result["snapshots"]
        proof = result["replay"]
        check([start["id"], end["id"]] == ["B11", "B00_control"]
              and [start["state"], end["state"]] == ["pass", "fail"]
              and start["fingerprint"] == reports[key]["snapshots"][0]["fingerprint"]
              and result["bridges"] == reports[key]["bridges"]
              and end["stats"]["components"] == 7, group + " 工程与许可")
        labels = [g["title"] for g in proof["groups"] if g["id"] in proof["kept"]]
        expected = ["移除 JP1", "移除 JP2"] if key == "B" else ["移除 JP1"]
        check(proof["state"] == "verified" and labels == expected
              and [c["state"] for c in proof["checks"]] == ["fail"] + ["pass"] * len(expected),
              group + " 反证")
        if key == "B":
            check(digest(result) == records["runs"]["check/control"]["analysis_sha256"],
                  "双删对照工程记录")
            control_input = end["fingerprint"]
        else:
            check(end["fingerprint"] == control_input, "只切换桥接许可")
        write_report(m, result, out / group)
        # Keep measured timings out of the deterministic overview.
        row = dict(end, drawing="B00_control")
        row.pop("elapsed_ms", None)
        lab[key] = {s["id"]: s for s in reports[key]["snapshots"]}
        lab[key][row["id"]] = row
    photos["B00_control"] = EX / "schematics/B00_control.png"
    figures = {k: "data:image/png;base64," + b64encode(p.read_bytes()).decode("ascii")
               for k, p in photos.items()}
    patch = {"cases": {k: v["snapshots"] for k, v in reports.items() if k in ("A", "C", "D")},
             "lab": lab, "photos": figures, "runs": records["runs"]}
    # All content originates in the fixed showcase corpus.
    value = json.dumps(patch, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = (ROOT / "tools/showcase.html.in").read_text("utf-8")
    script = template.split("<script>", 1)[1].split("</script>", 1)[0]
    check(template.count("{{DATA}}") == 1, "示例模板")
    page = template.replace("{{DATA}}", value).replace(
        "{{SHA}}", b64encode(sha256(script.encode("utf-8")).digest()).decode("ascii"))
    target = out / "index.html"
    # Restrict writes to generated files, like report generation.
    for key in (*STATES, "B-control", "B-one-control"):
        load_manifest(EX / f"{key}.json").validate_output(target)
    if target.exists() and "pintrace-showcase/1" not in target.read_text("utf-8")[:800]:
        raise ValueError("请提供独立输出目录，不覆盖已有网页。")
    target.write_bytes(page.encode("utf-8"))
    return target


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成可离线浏览的演示图册与七份报告。")
    p.add_argument("--out", type=Path, default=Path("pintrace-out/demo"))
    bundle(p.parse_args().out)
    print("已生成 index.html、五份时间线报告和两份独立双删对照报告。")
