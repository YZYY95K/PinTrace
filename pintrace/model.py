"""Decode the connectivity subset of a JLCEDA 2.0.0 .enet snapshot.

Component and pin records retain the engineer's printed identities. Net
strings are local to a single revision and are never an inter-revision ID.
"""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping


class InputError(ValueError):
    """A problem a user can resolve without displaying private input text."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


def require(ok: Any, code: str, message: str) -> None:
    if not ok:
        raise InputError(code, message)


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(items)
    require(len(data) == len(items), "duplicate_key", "JSON 存在重名字段，不能判断应保留哪项。")
    return data


def _constant(_: str) -> None:
    raise InputError("invalid_json", "不接受非有限数值。")


def read_json(raw: bytes, limit: int = 64 * 1024 * 1024) -> dict:
    require(isinstance(raw, bytes) and 0 < len(raw) <= limit, "input_size", "内容为空或超过读取范围。")
    try:
        obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=_constant)
    except InputError:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise InputError("invalid_json", "无法读取 UTF-8 JSON。请重新导出。") from exc
    require(isinstance(obj, dict), "invalid_json", "预期为 JSON 对象。")
    return obj


def _printable(s: object, n: int, allow_empty: bool = False) -> bool:
    return (isinstance(s, str) and len(s) <= n and (bool(s) or allow_empty)
            and s == s.strip() and all(unicodedata.category(c) not in
            {"Cc", "Cs", "Cf", "Zl", "Zp"} for c in s))


def text(value: Any, n: int = 200) -> str:
    require(_printable(value, n, True), "bad_text", "字段过长、带首尾空白或含不可显示的字符。")
    return value


def ref(value: Any) -> str:
    require(_printable(value, 120) and not any(c.isspace() or c in ".?" for c in value),
            "bad_designator", "位号为空、未编号或存在有歧义的字符。")
    return value


def number(value: Any) -> str:
    require(_printable(value, 120) and not any(c.isspace() for c in value),
            "bad_pin", "需要非空的原始引脚编号字符串。")
    return value


@dataclass(frozen=True, order=True)
class Pin:
    ref: str
    number: str

    def __str__(self) -> str:
        return f"{self.ref}.{self.number}"

    @classmethod
    def parse(cls, s: object) -> Pin:
        require(isinstance(s, str) and "." in s, "bad_pin", "端点格式应为位号.脚号，例如 J1.1。")
        a, b = s.split(".", 1)
        return cls(ref(a), number(b))


@dataclass(frozen=True)
class Part:
    ref: str
    physical: str
    uid: str
    sku: str
    model: str
    pins: tuple[tuple[str, str], ...]

    @property
    def pinout(self) -> tuple[str, ...]:
        return tuple(key for key, _ in self.pins)

    @property
    def identity(self) -> tuple:
        return self.sku, self.model, self.pinout


@dataclass(frozen=True)
class Board:
    parts: Mapping[str, Part]
    pins: Mapping[Pin, str] = field(init=False, repr=False)
    nets: Mapping[str, tuple[Pin, ...]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        members: dict[str, list[Pin]] = {}
        names = {}
        ordered = dict(sorted(self.parts.items()))
        for key, part in ordered.items():
            require(key == part.ref, "bad_mapping", "位号和器件记录不符。")
            for num, value in part.pins:
                pin = Pin(key, num)
                require(pin not in names, "duplicate_pin", "一个引脚有多个网络归属。")
                names[pin] = value
                # Empty net labels are never a shared node.
                if value:
                    members.setdefault(value, []).append(pin)
        object.__setattr__(self, "parts", MappingProxyType(ordered))
        object.__setattr__(self, "pins", MappingProxyType(names))
        object.__setattr__(self, "nets", MappingProxyType({
            key: tuple(sorted(group)) for key, group in sorted(members.items())
        }))

    def groups(self) -> tuple[tuple[Pin, ...], ...]:
        """Canonical pin partitions with uncovered, unlabelled pins isolated."""
        return tuple(sorted([*self.nets.values(), *((p,) for p, n in self.pins.items() if not n)]))

    def physical(self, pin: Pin) -> str:
        return str(Pin(self.parts[pin.ref].physical, pin.number))


def parse_enet(raw: bytes, aliases: Mapping[str, str] | None = None) -> Board:
    root = read_json(raw)
    require(root.get("version") == "2.0.0", "enet_version", "仅接收 JLCEDA .enet 2.0.0。")
    rows = root.get("components")
    require(isinstance(rows, dict) and rows, "no_parts", "网表没有有效器件。")
    aliases = {} if aliases is None else aliases
    require(isinstance(aliases, Mapping), "bad_alias", "位号映射必须是对象。")
    for k, v in aliases.items():
        ref(k)
        ref(v)
    require(len({v.casefold() for v in aliases.values()}) == len(aliases),
            "bad_alias", "多个器件不能映射到同一位号。")
    parts, seen, uids = {}, set(), set()
    assigned = set()
    physical_names = set()
    for item in rows.values():
        require(isinstance(item, dict) and isinstance(item.get("props"), dict),
                "bad_component", "器件缺少属性对象。")
        props = item["props"]
        original = ref(props.get("Designator"))
        require(original.casefold() not in seen, "duplicate_ref", "存在重复位号或仅大小写不同的位号。")
        seen.add(original.casefold())
        physical_names.add(original)
        key = aliases.get(original, original)
        require(key.casefold() not in assigned, "alias_collision", "位号映射后出现重名。")
        assigned.add(key.casefold())
        uid = text(props.get("Unique ID", ""), 320)
        if uid:
            require(uid not in uids, "duplicate_uid", "多个元件的唯一标识重复，请核对位号映射。")
            uids.add(uid)
        sku = text(props.get("Supplier Part", ""), 320)
        model = text(props.get("Manufacturer Part", ""), 512)
        pins = item.get("pinInfoMap")
        require(isinstance(pins, dict) and pins, "no_pins", "器件的引脚表为空或缺失。")
        links = []
        for label, pin in pins.items():
            number(label)
            require(isinstance(pin, dict) and pin.get("number") == label,
                    "pin_mismatch", "引脚映射键与记录中的脚号不一致。")
            net = pin.get("net")
            require(_printable(net, 1024, True), "bad_net", "网名缺失或形式不明确。")
            links.append((label, net))
        parts[key] = Part(key, original, uid, sku, model, tuple(sorted(links)))
    require(set(aliases) <= physical_names, "bad_alias", "映射表引用的原位号不存在。")
    return Board(parts)
