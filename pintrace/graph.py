"""Witness-producing, pin-level reachability on a schematic snapshot."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Iterable

from .model import Board, InputError, Part, Pin, number, ref, require, text


@dataclass(frozen=True, order=True)
class Bridge:
    ref: str
    first: str
    second: str
    part: str = ""

    @classmethod
    def load(cls, data: dict) -> Bridge:
        require(isinstance(data, dict) and set(data) <= {"ref", "pins", "part"},
                "bad_bridge", "只允许指定桥接的位号、脚对和可选料号。")
        pair = data.get("pins")
        require(isinstance(pair, list) and len(pair) == 2 and pair[0] != pair[1],
                "bad_bridge", "每条许可须指定同一器件上两个不同的引脚。")
        a, b = sorted(number(n) for n in pair)
        return cls(ref(data.get("ref")), a, b, text(data.get("part", ""), 320))

    def ends(self) -> tuple[Pin, Pin]:
        return Pin(self.ref, self.first), Pin(self.ref, self.second)

    def spec(self) -> dict:
        return {"ref": self.ref, "pins": [self.first, self.second], "part": self.part}


@dataclass(frozen=True)
class Rules:
    source: Pin
    target: Pin
    bridges: tuple[Bridge, ...] = ()
    identity: str = "strict"
    empty_net: str = "unknown"

    @classmethod
    def load(cls, doc: dict) -> Rules:
        a, b = Pin.parse(doc.get("source")), Pin.parse(doc.get("target"))
        require(a != b, "same_pin", "需要指定两个不同端点。")
        bs = doc.get("bridges", [])
        require(isinstance(bs, list), "bad_bridge", "桥接清单应为数组。")
        bridges = tuple(sorted(Bridge.load(item) for item in bs))
        require(len({br.ends() for br in bridges}) == len(bridges),
                "bad_bridge", "有重复的桥接许可。")
        identity = doc.get("identity", "strict")
        empty = doc.get("empty_net", "unknown")
        require(identity in ("strict", "reviewed_refs") and empty in ("unknown", "isolated"),
                "bad_policy", "身份或空网名处理选项不受支持。")
        return cls(a, b, bridges, identity, empty)

    def spec(self) -> dict:
        return dict(source=str(self.source), target=str(self.target),
                    bridges=[b.spec() for b in self.bridges],
                    identity=self.identity, empty_net=self.empty_net)

    @property
    def protected(self) -> set[str]:
        return {self.source.ref, self.target.ref} | {b.ref for b in self.bridges}


def _could_be_renamed(anchor: Part, other: Part) -> bool:
    """Exclusion test for a vanished ref. Never use this to grant a bridge."""
    # Missing catalogue values give no evidence either way. The exported
    # pin numbers are required. A known UID takes precedence over catalogue data.
    if anchor.uid and other.uid:
        return anchor.uid == other.uid
    if anchor.sku and other.sku and anchor.sku != other.sku:
        return False
    if anchor.model and other.model and anchor.model != other.model:
        return False
    return anchor.pinout == other.pinout


class IdentityBook:
    """Guard endpoint and bridge identity across snapshots, including removals.

    The book is prepared once, independent of the chosen replay interval.
    A missing link is allowed only when it is actually present somewhere in
    the input, so a typo in the allow-list cannot silently create a break.
    """

    def __init__(self, rules: Rules, boards: Iterable[Board]):
        self.rules = rules
        self.anchors: dict[str, Part] = {}
        self.first_seen: dict[str, Board] = {}
        watched = rules.protected
        for board in boards:
            for name in sorted(watched.intersection(board.parts)):
                self.anchors.setdefault(name, board.parts[name])
                self.first_seen.setdefault(name, board)

    def check(self, board: Board) -> None:
        protected = self.rules.protected
        require(protected <= self.anchors.keys(), "unknown_reference",
                "有端点或许可位号未在任何有效快照中找到。请核对许可清单。")
        ids = {row.uid: key for key, row in board.parts.items() if row.uid}
        for name in sorted(protected):
            anchor = self.anchors[name]
            entry = board.parts.get(name)
            if self.rules.identity == "strict" and anchor.uid:
                require(ids.get(anchor.uid, name) == name, "unexpected_rename",
                        "已跟踪器件的标识出现在另一位号。请确认映射。")
            if entry is None:
                if self.rules.identity == "strict":
                    # After the exact-UID check above, two populated IDs prove
                    # distinctness. Otherwise a reused ref alone is insufficient:
                    # only a stable UID proves the twin already coexisted.
                    prior = self.first_seen[name].parts
                    for key, other in board.parts.items():
                        if not _could_be_renamed(anchor, other):
                            continue
                        old = prior.get(key)
                        same_twin = (old and old.identity == other.identity
                                     and old.uid and old.uid == other.uid)
                        if not same_twin:
                            raise InputError("possible_rename",
                                             "旧位号消失，另有脚号相同的器件。请核对唯一标识、料号和型号，确认是否改名。")
                continue
            require(entry.identity == anchor.identity, "different_part",
                    "目标或许可器件的料号、型号或脚位变化，无法继承原映射。")
            if entry is anchor:
                continue
            if self.rules.identity == "strict":
                require(anchor.uid and entry.uid and anchor.uid == entry.uid,
                        "identity_uncertain", "无法确认同一器件标识。请核实位号、料号及引脚映射。")
            else:
                require(anchor.sku or anchor.model or (anchor.uid and anchor.uid == entry.uid),
                        "identity_uncertain", "没有可比对的料号、型号或稳定标识。")


def unknown(code: str, reason: str) -> dict:
    return dict(state="unknown", code=code, reason=reason, path=[], islands=[],
                stats={}, endpoints=[])


def _links(board: Board, rules: Rules) -> dict[Pin, list[Pin]]:
    links: dict[Pin, list[Pin]] = {}
    for spec in rules.bridges:
        part = board.parts.get(spec.ref)
        if part is None:
            continue
        require(not spec.part or spec.part == part.sku, "bridge_sku",
                "桥接许可的料号与当前器件不符。")
        a, b = spec.ends()
        require(a in board.pins and b in board.pins, "bridge_pin",
                "桥接器件存在，但其指定引脚不存在。")
        links.setdefault(a, []).append(b)
        links.setdefault(b, []).append(a)
    return links


def _walk(board: Board, links: dict[Pin, list[Pin]], start: Pin) -> dict:
    """BFS on a hypergraph. Expand a high-fanout net once, never as a clique."""
    parents: dict[Pin, tuple[Pin, str, str] | None] = {start: None}
    pending = deque([start])
    seen_nets = set()
    while pending:
        p = pending.popleft()
        name = board.pins[p]
        if name and name not in seen_nets:
            seen_nets.add(name)
            for q in board.nets[name]:
                if q not in parents:
                    parents[q] = (p, "net", name)
                    pending.append(q)
        for q in links.get(p, ()):
            if q not in parents:
                parents[q] = (p, "bridge", p.ref)
                pending.append(q)
    return parents


def _island(board: Board, start: Pin, parents: dict) -> dict:
    ordered = sorted(parents)
    result = dict(pin=str(start), count=len(parents), pins=[str(p) for p in ordered],
                  nets=sorted({board.pins[p] for p in ordered if board.pins[p]}))
    if any(p.ref != board.parts[p.ref].physical for p in ordered):
        result["physical_pins"] = [board.physical(p) for p in ordered]
    return result


def _unresolved_bridge(board, links, left, right):
    # One unknown on an endpoint island may complete the connection. A
    # separate island with two unknowns could connect both sides as well.
    floating = {p for p in links if not board.pins[p]}
    if any(p in left or p in right for p in floating):
        return True
    while len(floating) >= 2:
        start = floating.pop()
        component = _walk(board, links, start)
        if any(p in floating for p in component):
            return True
    return False


def _check(board: Board, rules: Rules, book: IdentityBook | None) -> dict:
    a, b = rules.source, rules.target
    require(a in board.pins and b in board.pins, "missing_endpoint", "至少有一个被测引脚缺失。")
    if book is not None:
        book.check(board)
    links = _links(board, rules)
    endpoints = [dict(pin=str(p), physical=board.physical(p), net=board.pins[p]) for p in (a, b)]
    stats = dict(components=len(board.parts), pins=len(board.pins), nets=len(board.nets),
                 floating=sum(not n for n in board.pins.values()),
                 bridges=sum(map(len, links.values())) // 2)
    ambiguous = not board.pins[a] or not board.pins[b]
    if rules.empty_net == "unknown" and ambiguous:
        return {**unknown("empty_endpoint", "被测脚网名为空，不能猜测连接。"),
                "stats": stats, "endpoints": endpoints}
    left = _walk(board, links, a)
    result = dict(path=[], islands=[], stats=stats, endpoints=endpoints)
    if b in left:
        # A known path is sufficient regardless of unrelated unlabelled pins.
        step = b
        while step != a:
            prev, kind, via = left[step]
            hop = {"from": str(prev), "to": str(step), "kind": kind, "via": via}
            for label, pin in (("from", prev), ("to", step)):
                if board.physical(pin) != str(pin):
                    hop[label + "_physical"] = board.physical(pin)
            if kind == "bridge" and board.parts[via].physical != via:
                hop["via_physical"] = board.parts[via].physical
            result["path"].append(hop)
            step = prev
        result["path"].reverse()
        return dict(result, state="pass", code="connected", reason="存在可逐跳核对的连通路径。")
    right = _walk(board, links, b)
    if rules.empty_net == "unknown" and _unresolved_bridge(board, links, left, right):
        return {**unknown("empty_bridge", "相关桥接脚网名为空，不能据此确认断连。"),
                "stats": stats, "endpoints": endpoints}
    result["islands"] = [_island(board, a, left), _island(board, b, right)]
    return dict(result, state="fail", code="disconnected", reason="两端属于不同的可达集合。")


def evaluate(board: Board, rules: Rules, book: IdentityBook | None = None) -> dict:
    try:
        return _check(board, rules, book)
    except InputError as exc:
        return unknown(exc.code, exc.message)
