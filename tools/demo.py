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
from tools.accept import EX, STATES, check, digest, read, verify_case
from pintrace.graph import evaluate, IdentityBook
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
        m = load_manifest(EX / (key + ".json"))
        boards = [read(s.id) for s in m.snapshots]
        control = read("B00_control")
        identity = IdentityBook(m.rules, boards + [control])
        v = evaluate(control, m.rules, identity)
        check(v["state"] == "fail", "双删保留辅助电阻")
        v.update(id="B00_control", drawing="B00_control",
                 note="只拆下 JP1 和 JP2，辅助回路中的 R4 仍在。")
        lab[key] = {s["id"]: s for s in reports[key]["snapshots"]}
        lab[key][v["id"]] = v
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
    for key in STATES:
        load_manifest(EX / f"{key}.json").validate_output(target)
    if target.exists() and "pintrace-showcase/1" not in target.read_text("utf-8")[:800]:
        raise ValueError("请提供独立输出目录，不覆盖已有网页。")
    target.write_bytes(page.encode("utf-8"))
    return target


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="生成可离线浏览的演示图册与五份报告。")
    p.add_argument("--out", type=Path, default=Path("pintrace-out/demo"))
    bundle(p.parse_args().out)
    print("已生成 index.html 与 A、B、B-one、C、D 五份可点击的报告。")
