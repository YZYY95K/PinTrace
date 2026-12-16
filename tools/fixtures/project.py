"""Rebuild or verify de-identified teaching data against local JLCEDA recordings."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys

if __package__:
    from .build import HERE, LAB, PLANS, PREVIEW, FixtureError, compare, require, unique
else:
    from build import HERE, LAB, PLANS, PREVIEW, FixtureError, compare, require, unique


OUTPUT = HERE.parents[1] / "examples"
# Explicit sample-only vocabulary. Keep arbitrary project text out of public files.
PARTS = {
    "J1": ("C124375", "B-2100S02P-A110"),
    "J2": ("C124375", "B-2100S02P-A110"),
    "J3": ("C124375", "B-2100S02P-A110"),
    "JP1": ("C21189", "0603WAF0000T5E"),
    "JP2": ("C21189", "0603WAF0000T5E"),
    "R1": ("C25804", "0603WAF1002T5E"),
    "R2": ("C25804", "0603WAF1002T5E"),
    "R3": ("C21190", "0603WAF1001T5E"),
    "R4": ("C25804", "0603WAF1002T5E"),
}
NETS = {"SRC", "DST", "SOURCE_A", "SINK_B", "INPUT", "GND", "AUX_SENSE", "AUX_RET"}
BASE = {
    "J1": [220, 565], "J2": [720, 565], "J3": [220, 335],
    "JP1": [470, 620], "JP2": [470, 520], "R1": [360, 470],
    "R2": [580, 470], "R3": [360, 300], "R4": [580, 300],
}
DEMO = {ref: f"sample-{i:02}" for i, ref in enumerate(sorted(PARTS), 1)}


def verify_png(data):
    """Check the CAD-rendered original; do not rewrite its pixels or metadata."""
    require(data.startswith(PREVIEW), "预览不是 PNG。")
    offset, chunks = len(PREVIEW), []
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], "big")
        chunks.append(data[offset + 4:offset + 8])
        offset += 12 + size
    require(offset == len(data) and len(chunks) >= 3 and chunks[0] == b"IHDR" and
            chunks[-1] == b"IEND" and set(chunks[1:-1]) == {b"IDAT"},
            "PNG 含附加区块或结构异常，请人工检查。")


def read_capture(folder, label):
    raw = (folder / (label + ".enet")).read_bytes()
    pic = (folder / (label + ".png")).read_bytes()
    checks = json.loads((folder / (label + ".json")).read_bytes(), object_pairs_hook=unique)
    require(checks["strict"] is True and checks["drc"] is True and checks["issues"] == 0,
            "DRC 记录异常。")
    require(len(raw) == checks["bytes"] and len(pic) == checks["pngBytes"] and
            hashlib.sha256(raw).hexdigest() == checks["sha256"] and
            hashlib.sha256(pic).hexdigest() == checks["pngSha256"], "原始记录摘要不匹配。")
    verify_png(pic)
    spec = PLANS.get(label, {})
    expected = {ref: [spec.get("move", {}).get(ref, x), y] for ref, (x, y) in BASE.items()
                if ref not in spec.get("remove", ())}
    require(checks["positions"] == expected, "实测器件位置与预定变更不符。")
    return json.loads(raw, object_pairs_hook=unique), pic


def project(doc, label, identities):
    require(doc["version"] == "2.0.0", "网表版本不符。")
    expected = set(PARTS) - set(PLANS.get(label, {}).get("remove", ()))
    components = {}
    for key, part in doc["components"].items():
        props = part["props"]
        ref = props["Designator"]
        require(ref in expected, "位号重复或不属于演示电路。")
        expected.remove(ref)
        uid = props["Unique ID"]
        require(isinstance(uid, str) and key == uid and uid, "缺少唯一器件编号。")
        if label == "B11":
            identities[ref] = uid
        require(identities.get(ref) == uid, "跨版原始器件编号不稳定。")
        require((props["Supplier Part"], props["Manufacturer Part"]) == PARTS[ref],
                "标准料号或型号变化。")
        pins = part["pinInfoMap"]
        require(set(pins) == {"1", "2"}, "引脚集合异常。")
        selected = {}
        for number, pin in pins.items():
            require(pin["number"] == number and pin["net"] in NETS, "脚号或网络不属于演示电路。")
            selected[number] = {"number": pin["number"], "net": pin["net"]}
        # Same physical ID, same deterministic pseudonym. No hash of a private ID is published.
        pseudonym = DEMO[ref]
        components[pseudonym] = {
            "props": {
                "Designator": ref, "Unique ID": pseudonym,
                "Supplier Part": props["Supplier Part"], "Manufacturer Part": props["Manufacturer Part"],
            },
            "pinInfoMap": selected,
        }
    require(not expected, "演示器件缺失。")
    content = {"version": doc["version"], "components": components}
    return (json.dumps(content, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def publish_or_check(run, write, labels):
    records = {}
    identities = {}
    for label in dict.fromkeys(("B11", *labels)):
        before, _ = read_capture(run / "before", label)
        reopened, png = read_capture(run / "raw", label)
        compare(before, reopened, label)
        netlist = project(reopened, label, identities)
        if label in labels:
            records[OUTPUT / "inputs" / (label + ".enet")] = netlist
            records[OUTPUT / "schematics" / (label + ".png")] = png
    for path, data in records.items():
        require((write and not path.exists()) or path.read_bytes() == data,
                "已有示例与本地录制不同，未覆盖文件。")
    if write:
        for path, data in records.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                with path.open("xb") as output:
                    output.write(data)
    print(f"已核对 {len(labels)} 份脱敏网表和 {len(labels)} 份原始区域预览。")


def main():
    parser = argparse.ArgumentParser(description="将本机演示工程录制与公开示例逐字节比对。")
    parser.add_argument("run", help="生成器显示的本地 run-… 目录名")
    parser.add_argument("--write", action="store_true", help="创建缺失的公开候选文件，不覆盖已有文件")
    parser.add_argument("--only", nargs="+", choices=["B11", *PLANS], help="核对指定样本，默认全部")
    args = parser.parse_args()
    require(re.fullmatch("run-[a-f0-9]{12}", args.run), "无效的本地记录目录名。")
    publish_or_check(LAB / args.run, args.write, tuple(dict.fromkeys(args.only or ["B11", *PLANS])))


if __name__ == "__main__":
    try:
        main()
    except FixtureError as error:
        sys.exit(str(error))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        sys.exit("复查已停止。请检查本地录制与候选文件。错误类型 " + type(error).__name__)
