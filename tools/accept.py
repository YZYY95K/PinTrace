"""Re-execute demo checks, with optional comparison to private EDA runs."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

from pintrace.inputs import load_manifest
from pintrace.model import parse_enet
from pintrace.replay import Delta
from pintrace.run import analyze, write_report

EX = ROOT / "examples"
STATES = {
    "A": ("PPPPPFFF", "A06", "A06", [], True, []),
    "B": ("PPPF", "B00", "B00", [], True, []),
    "B-one": ("PPFF", "B01", "B01", [], True, []),
    "C": ("PFFPUFP", "C02", "C02", ["C04", "C07"], True,
          [dict(first="C05", last="C05", before="C04", after="C06")]),
    "D": ("PUFPF", "D03", "D05", ["D04"], False,
          [dict(first="D02", last="D02", before="D01", after="D03")]),
}
RUNS = {
    "cold/A": (8, 0), "warm/A": (0, 8), "cold/B": (4, 0), "warm/B": (0, 4),
    "check/control": (1, 1), "reuse/C": (0, 6), "reuse/D": (0, 4)
}


def check(value, label):
    if not value:
        raise ValueError("核验未通过　" + label)


def read(key):
    return parse_enet((EX / "inputs" / (key + ".enet")).read_bytes())


def canonical(report):
    return {
        "rows": [{k: r[k] for k in ("id", "event", "state", "code", "stats", "endpoints",
                                     "path", "islands", "change")} for r in report["snapshots"]],
        "summary": report["summary"], "replay": report["replay"],
    }


def digest(report):
    raw = json.dumps(canonical(report), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def verify_case(key, doc):
    states, failed, confirmed, restored, exact, gaps = STATES[key]
    rows = doc["snapshots"]
    actual = "".join({"pass": "P", "fail": "F", "unknown": "U"}[r["state"]] for r in rows)
    check(states == actual, key + " 逐版状态")
    s = doc["summary"]
    check((s["first_fail"], s["first_break"], s["restored"], s["first_is_exact"], s["gaps"])
          == (failed, confirmed, restored, exact, gaps), key + " 时间线")
    for row in rows:
        if row["state"] == "unknown":
            check(row["code"] == "missing_input" and not row["islands"] and not row["path"],
                  "未知版本不给出结果")
        elif row["state"] == "pass":
            path = row["path"]
            check(path[0]["from"] == "J1.1" and path[-1]["to"] == "J2.1"
                  and all(a["to"] == b["from"] for a, b in zip(path, path[1:])), "路径连续")
        else:
            l, r = row["islands"]
            check("J1.1" in l["pins"] and "J2.1" in r["pins"] and
                  not set(l["pins"]).intersection(r["pins"]), "可达集合互不重叠")
    proof = doc["replay"]
    check(proof["state"] == "verified", key + " 组合反证")
    kept = [g["title"] for g in proof["groups"] if g["id"] in proof["kept"]]
    expected = ["移除 JP1", "移除 JP2"] if key == "B" else ["移除 JP1"]
    check(kept == expected, key + " 撤回对象")
    checks = proof["checks"]
    check([c["omit"] for c in checks] == [None] + proof["kept"] and checks[0]["state"] == "fail"
          and all(c["state"] == "pass" and c["path"] for c in checks[1:]), "单项必要性")
    if key == "A":
        check(rows[1]["change"]["equivalent"] and rows[7]["change"]["equivalent"], "移动")
        check(rows[2]["change"]["renamed"] == [{"from": "SRC", "to": "SOURCE_A", "count": 3}]
              and rows[4]["change"]["renamed"][0]["to"] == "SINK_B", "改名")
        check(rows[3]["change"]["removed"] == ["R4"] and rows[5]["change"]["removed"] == ["JP1"],
              "无关件与实际中断")
    if key == "B":
        # Recreate the three terminal combinations and compare every pin
        # against separate real schematics, including the retained R4.
        d = Delta(read("B11"), read("B00"))
        for witness, control in zip(checks, ("B00_control", "B10", "B01")):
            selected = set(proof["kept"]) - {witness["omit"]}
            built = d.build(selected)
            check(built.parts == read(control).parts, control + " 器件与引脚")
        check([w["path"] for w in checks[1:]] == [rows[1]["path"], rows[2]["path"]],
              "单改对照路径")
    if key == "B-one":
        original = json.loads((EX / "B.json").read_bytes())
        original["bridges"] = original["bridges"][:1]
        check(original == json.loads((EX / "B-one.json").read_bytes()), "只改变许可")
        check(rows[2]["stats"]["bridges"] == 0, "不自动许可另一只跳线")
    return actual


def validate_device(base, docs):
    records = {}
    for name, counts in RUNS.items():
        d = json.loads((base / name / "report.json").read_bytes())
        key = name.split("/")[1]
        m = d["metrics"]
        check((m["exports"], m["cache_hits"]) == counts, name + " 导出与命中")
        if key != "control":
            check(canonical(d) == canonical(docs[key]), name + " 与脱敏输入逐版逐证据等价")
        else:
            check(d["replay"]["state"] == "verified" and len(d["replay"]["kept"]) == 2
                  and d["snapshots"][-1]["islands"] == docs["B"]["replay"]["checks"][0]["islands"],
                  name + " 独立双删工程")
        records[name] = {"metrics": {k: m[k] for k in ("snapshots", "exports", "cache_hits",
                                                       "elapsed_ms", "pass", "fail", "unknown")},
                         "analysis_sha256": digest(d)}
        print(f'{name:14} {m["snapshots"]} 版　导出 {m["exports"]}　命中 {m["cache_hits"]}'
              f'　{m["elapsed_ms"]:.3f} ms')
    return records


def main():
    p = argparse.ArgumentParser(description="复核四组示例、单项许可对照与本机实测记录。")
    p.add_argument("--out", type=Path, help="另生成各例的 HTML 和 JSON 报告")
    p.add_argument("--device", type=Path, help="本机另存的完整项目实测报告根目录")
    args = p.parse_args()
    docs = {}
    for key in STATES:
        manifest = load_manifest(EX / (key + ".json"))
        doc = docs[key] = analyze(manifest)
        states = verify_case(key, doc)
        if args.out:
            write_report(manifest, doc, args.out / key)
        print(f'{key}　{states}　{doc["replay"]["state"]}　{digest(doc)[:16]}')
    if args.device:
        validate_device(args.device, docs)
    print("全部指定核验通过。P 为连通，F 为断开，U 为证据不足。")


if __name__ == "__main__":
    main()
