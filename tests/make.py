"""Small programmatically constructed netlists. No EDA equipment required."""
import json


def part(name, pins, *, sku="demo", uid=None, model=""):
    if not isinstance(pins, dict):
        pins = {str(i): n for i, n in enumerate(pins, 1)}
    return {
        "props": {
            "Designator": name, "Unique ID": uid if uid is not None else "u-" + name,
            "Supplier Part": sku, "Manufacturer Part": model,
        },
        "pinInfoMap": {n: {"number": n, "net": net} for n, net in pins.items()},
    }


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def doc(*rows):
    return {"version": "2.0.0", "components": {f"item{n}": r for n, r in enumerate(rows)}}


def payload(*rows):
    return encode(doc(*rows))


def wiring(**parts):
    return payload(*(part(name, pins) for name, pins in parts.items()))
