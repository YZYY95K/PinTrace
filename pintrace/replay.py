"""Reconstruct named pin partitions, then certify one-deletion minimality.

Both endpoints are independently reconstructed. No experiment touches an
EDA project. The removal predicate may be non-monotone, and an inconclusive
rollback is never evidence of restored connectivity.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from .graph import IdentityBook, Rules, evaluate, unknown
from .model import Board, InputError, Pin, require


class _Units:
    """Device changes and wiring changes can share an indivisible block."""

    def __init__(self):
        self.parent = {}

    def root(self, item):
        p = self.parent
        p.setdefault(item, item)
        while item != p[item]:
            p[item] = p[p[item]]
            item = p[item]
        return item

    def join(self, a, b):
        a, b = self.root(a), self.root(b)
        if a != b:
            self.parent[max(a, b)] = min(a, b)

    def groups(self):
        items = defaultdict(list)
        for item in sorted(self.parent):
            items[self.root(item)].append(item)
        return list(items.values())


def _stable_nets(board, stable):
    return {name: tuple(p for p in pins if p.ref in stable)
            for name, pins in board.nets.items()}


def _same(a, b):
    """Identity and partition equivalence, including unassigned pins."""
    return (a.parts.keys() == b.parts.keys()
            and all(a.parts[k].identity == b.parts[k].identity for k in a.parts)
            and a.groups() == b.groups()
            and {p for p, n in a.pins.items() if not n} == {p for p, n in b.pins.items() if not n})


class Delta:
    """Match nets by membership on retained pins, never by spelling alone."""

    def __init__(self, left: Board, right: Board):
        self.boards = (left, right)
        a, b = left.parts, right.parts
        self.refs = sorted(a.keys() | b.keys())
        stable = {k for k in a.keys() & b.keys() if a[k].identity == b[k].identity}
        self.devices, self.wires = {}, {}
        self.groups = []
        units = _Units()
        for key in self.refs:
            if key not in stable:
                units.root(("part", key))

        old, new = (_stable_nets(board, stable) for board in self.boards)
        new_by_members = {members: name for name, members in new.items() if members}
        self.align = {k: new_by_members[v] for k, v in old.items() if v in new_by_members}
        self.inverse = {v: k for k, v in self.align.items()}
        renamed = [{"from": k, "to": v, "count": len(old[k])}
                   for k, v in self.align.items() if k != v]
        # Network splits and joins affect an entire connected block in the
        # bipartite graph of old and new nets, including device edits on it.
        touched = {}
        rewired = []
        for p, old_name in left.pins.items():
            if p.ref not in stable:
                continue
            new_name = right.pins[p]
            if (not old_name and not new_name) or old_name in self.align:
                continue
            rewired.append(p)
            key = ("wire", str(p))
            units.root(key)
            for i, name in enumerate((old_name, new_name)):
                if name:
                    units.join(key, touched.setdefault((i, name), key))
        for i, board in enumerate(self.boards):
            for p, name in board.pins.items():
                if p.ref not in stable and (i, name) in touched:
                    units.join(("part", p.ref), touched[i, name])

        self.change = dict(added=sorted(b.keys() - a.keys()), removed=sorted(a.keys() - b.keys()),
                           replaced=sorted((a.keys() & b.keys()) - stable),
                           renamed=renamed, rewired=[str(p) for p in sorted(rewired)],
                           equivalent=left.groups() == right.groups())
        for index, items in enumerate(units.groups(), 1):
            tag = f"g{index:02d}"
            edits, pins = [], set()
            for kind, key in items:
                if kind == "part":
                    self.devices[key] = tag
                    op = "新增" if key not in a else ("移除" if key not in b else "更换")
                    edits.append(f"{op} {key}")
                    for parts in (a, b):
                        if key in parts:
                            pins.update(str(Pin(key, n)) for n in parts[key].pinout)
                else:
                    self.wires[Pin.parse(key)] = tag
                    pins.add(key)
            rewires = len(items) - len(edits)
            kind = "wiring" if not edits else ("coupled" if rewires else "part")
            if rewires:
                edits.append(f"改接 {rewires} 个保留引脚")
            title = "、".join(edits)
            self.groups.append(dict(id=tag, kind=kind, title=title, pins=sorted(pins),
                                    detail="关联的网络拆分或合并整体重放。" if rewires
                                    else "器件及其全部引脚一起改变。"))

    def build(self, selected) -> Board:
        """Apply selected actions; never merge unaligned nets by accident."""
        use = set(selected)
        require(use <= {g["id"] for g in self.groups}, "unknown_change", "改动编号不在当前区间。")
        complete = bool(use) and len(use) == len(self.groups)
        # Matched nets share an abstract identity. If an unmatched net used
        # the same label, there is no license to connect it to the alias.
        keys, items, seen, ids, names = set(), [], set(), set(), set()
        for ref in self.refs:
            # With the entire delta applied, use the submitted terminal
            # physical names and UIDs even for logically retained devices.
            # Net memberships are still reconstructed independently.
            side = int(complete or self.devices.get(ref) in use)
            part = self.boards[side].parts.get(ref)
            if part is None:
                continue
            require(ref.casefold() not in names and part.physical.casefold() not in seen
                    and (not part.uid or part.uid not in ids),
                    "hybrid_identity", "组合中的原位号或器件标识冲突。")
            names.add(ref.casefold())
            seen.add(part.physical.casefold())
            ids.add(part.uid)
            pins = []
            for num, _ in part.pins:
                pin = Pin(ref, num)
                src = side if ref in self.devices else int(self.wires.get(pin) in use)
                name = self.boards[src].pins[pin]
                if not name:
                    k = None
                elif not src and name in self.align:
                    k = (2, self.align[name])
                elif src and name in self.inverse:
                    k = (2, name)
                else:
                    k = (src, name)
                if k:
                    keys.add(k)
                pins.append((num, k))
            items.append((part, pins))

        labels = {None: ""}
        claimed = set()
        for k in sorted(keys):
            src, name = k
            if src == 2:
                # Render the original label for the empty replay and prefer
                # the destination spelling for other combinations.
                choices = (name, self.inverse[name]) if use else (self.inverse[name], name)
                name = next((v for v in choices if v not in claimed), None)
            require(name and name not in claimed, "hybrid_net",
                    "组合含不同归属的同名网络，无法确认跨版接线。")
            labels[k] = name
            claimed.add(name)
        parts = {}
        for part, pins in items:
            updates = tuple((num, labels[key]) for num, key in pins)
            parts[part.ref] = part if part.pins == updates else replace(part, pins=updates)
        return Board(parts)


def _breaks(path: list[dict], target: Board) -> list[dict]:
    broken = []
    for hop in path:
        a, b = Pin.parse(hop["from"]), Pin.parse(hop["to"])
        if a not in target.pins or b not in target.pins:
            broken.append(hop)
        elif hop["kind"] == "net" and (not target.pins[a] or target.pins[a] != target.pins[b]):
            broken.append(hop)
    return broken


def unavailable(start, end, reason):
    return {"from": start, "to": end, "state": "unavailable", "reason": reason, "groups": [],
            "kept": [], "checks": [], "trials": 0, "trace": [], "breaks": []}


def replay(start: str, end: str, left: Board | None, right: Board | None, rules: Rules,
           book: IdentityBook | None = None, *, trial_limit: int = 512) -> dict:
    """Try whole blocks, then iterate single deletions to a fixed point."""
    if left is None or right is None:
        return unavailable(start, end, "区间端点缺少可用网表。")
    book = book or IdentityBook(rules, (left, right))
    before, after = evaluate(left, rules, book), evaluate(right, rules, book)
    if before["state"] != "pass" or after["state"] != "fail":
        return unavailable(start, end, "请选择起点明确连通、终点明确断开的区间。")
    delta = Delta(left, right)
    full = tuple(item["id"] for item in delta.groups)
    res = unavailable(start, end, "分组无法重建所选的两个端点。")
    res.update(groups=delta.groups, breaks=_breaks(before["path"], right))
    if not full:
        return res
    if len(full) > 4096:
        res["reason"] = "改动组超过 4096，请缩短重放区间。"
        return res

    outcomes = {}

    def run(applied):
        if applied in outcomes:
            return outcomes[applied]
        if len(outcomes) >= trial_limit:
            raise InputError("budget", "达到组合核验上限，请缩短区间或提高核验上限。")
        try:
            board = delta.build(applied)
            if applied in ((), full) and not _same(board, right if applied else left):
                verdict = unknown("partition", "无法按原始分区还原端点。")
            else:
                verdict = evaluate(board, rules, book)
        except InputError as exc:
            verdict = unknown(exc.code, exc.message)
        item = {k: verdict[k] for k in ("state", "code", "reason")}
        outcomes[applied] = item
        res["trace"].append(dict(item, applied=list(applied)))
        res["trials"] = len(outcomes)
        return item

    try:
        if run(())["state"] != "pass" or run(full)["state"] != "fail":
            return res
        kept = full
        res.update(state="inconclusive", kept=list(kept))
        # Remove contiguous blocks first for large spans. No assumption
        # about subsets is used to prove a single rollback.
        width = len(full) // 2 if len(full) >= 12 else 1
        while width >= 2:
            k = 0
            while k < len(kept):
                trial = kept[:k] + kept[k + width:]
                if trial and run(trial)["state"] == "fail":
                    kept = trial
                    res["kept"] = list(kept)
                else:
                    k += width
            width //= 2
        while True:
            old = kept
            for tag in old:
                trial = tuple(g for g in kept if g != tag)
                if run(trial)["state"] == "fail":
                    kept = trial
                    res["kept"] = list(kept)
            if old == kept:
                break

        # Materialize witnesses only for the final certificate. The search
        # memo stores very small verdicts, not a graph for every trial.
        for omit in (None, *kept):
            applied = tuple(g for g in kept if g != omit)
            brief = run(applied)
            try:
                v = evaluate(delta.build(applied), rules, book)
            except InputError as exc:
                v = unknown(exc.code, exc.message)
            require((v["state"], v["code"]) == (brief["state"], brief["code"]),
                    "recheck", "重算结果不一致，无法给出反证。")
            res["checks"].append(dict(brief, omit=omit, path=v["path"], islands=v["islands"]))
        if (res["checks"][0]["state"] == "fail"
                and all(ch["state"] == "pass" for ch in res["checks"][1:])):
            res.update(state="verified",
                       reason="保留组合重现断连，每次单独撤回一组均恢复连通。"
                              "结论仅限当前区间、分组和规则，组合可能不唯一。")
        else:
            res["reason"] = "保留组合可重现断连，部分撤回结果未知，无法确认逐项必要性。"
    except InputError as exc:
        res.update(state="inconclusive", reason=exc.message)
    return res
