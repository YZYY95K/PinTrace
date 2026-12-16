"""Independent small-graph oracle, with no EDA or network dependencies.

Use literal pairwise adjacency plus transitive closure instead of the production
hypergraph walk. For unlabelled bridge pins enumerate possible assignments to
existing nets. A path in the known graph is definite. A path that only exists
under some assignment is insufficient evidence for either definitive result.
"""
from __future__ import annotations

import json
import os
import unittest
from itertools import combinations, product
from pathlib import Path

from pintrace.graph import Rules, evaluate
from pintrace.inputs import load_manifest
from pintrace.model import parse_enet
from pintrace.replay import Delta, replay
from pintrace.run import analyze
from tests.make import wiring


EXAMPLES = Path(__file__).absolute().parents[1] / "examples"
SOURCE, TARGET = "J1.1", "J2.1"


def _rules(names, empty="unknown"):
    return Rules.load({
        "source": SOURCE, "target": TARGET, "empty_net": empty,
        "bridges": [{"ref": name, "pins": ["1", "2"]} for name in sorted(names)],
    })


def _pins(raw):
    components = json.loads(raw)["components"]
    return {
        f'{item["props"]["Designator"]}.{number}': pin["net"]
        for item in components.values()
        for number, pin in item["pinInfoMap"].items()
    }


def _closure(pins, bridges):
    edges = set()
    neighbors = {p: {p} for p in pins}
    for a, b in combinations(pins, 2):
        if pins[a] and pins[a] == pins[b]:
            edges.add((a, b, "net", pins[a]))
        if frozenset((a, b)) in bridges:
            edges.add((a, b, "bridge", a.split(".", 1)[0]))
    edges |= {(b, a, kind, via) for a, b, kind, via in edges}
    for a, b, _, _ in edges:
        neighbors[a].add(b)
    for middle in neighbors:
        for row in neighbors.values():
            if middle in row:
                row.update(neighbors[middle])
    return neighbors, edges


def _oracle(pins, bridges, isolated=False):
    neighbors, edges = _closure(pins, bridges)
    if not isolated and not (pins[SOURCE] and pins[TARGET]):
        return "unknown", neighbors, edges
    if TARGET in neighbors[SOURCE]:
        return "pass", neighbors, edges
    if not isolated:
        loose = [p for p, name in pins.items() if not name and any(p in pair for pair in bridges)]
        choices = sorted(set(pins.values()) - {""})
        if loose:
            for labels in product(choices, repeat=len(loose)):
                candidate, _ = _closure({**pins, **dict(zip(loose, labels))}, bridges)
                if TARGET in candidate[SOURCE]:
                    return "unknown", neighbors, edges
    return "fail", neighbors, edges


class IndependentOracle(unittest.TestCase):
    def check_witness(self, observed, pins, names, isolated=False):
        bridges = {frozenset((f"{name}.1", f"{name}.2")) for name in names}
        expected, neighbors, edges = _oracle(pins, bridges, isolated)
        self.assertEqual(observed["state"], expected, (pins, names, isolated))
        if expected == "pass":
            here = SOURCE
            self.assertTrue(observed["path"])
            for hop in observed["path"]:
                self.assertEqual(here, hop["from"])
                self.assertIn((here, hop["to"], hop["kind"], hop["via"]), edges)
                here = hop["to"]
            self.assertEqual(here, TARGET)
        elif expected == "fail":
            self.assertEqual([row["pin"] for row in observed["islands"]], [SOURCE, TARGET])
            for row in observed["islands"]:
                region = neighbors[row["pin"]]
                self.assertEqual(set(row["pins"]), region)
                self.assertEqual(row["count"], len(region))
                self.assertEqual(set(row["nets"]), {pins[p] for p in region} - {""})
            self.assertTrue(neighbors[SOURCE].isdisjoint(neighbors[TARGET]))
        else:
            self.assertFalse(observed["path"])
            self.assertFalse(observed["islands"])

    def test_every_assignment_of_six_pins(self):
        names = ("P", "Q")
        policies = (_rules(names), _rules(names, "isolated"))
        for values in product(("L", "R", "X", ""), repeat=6):
            raw = wiring(J1=values[:1], J2=values[1:2], P=values[2:4], Q=values[4:])
            board = parse_enet(raw)
            pins = _pins(raw)
            for policy in policies:
                self.check_witness(evaluate(board, policy), pins, names, policy.empty_net == "isolated")

    def test_recorded_examples_and_parallel_controls(self):
        expected = {"A": "PPPPPFFF", "B": "PPPF", "C": "PFFPUFP", "D": "PUFPF"}
        for key, states in expected.items():
            manifest = load_manifest(EXAMPLES / f"{key}.json")
            report = analyze(manifest)
            names = ("JP1", "JP2") if key == "B" else ("JP1",)
            self.assertEqual("".join(s["state"][0].upper() for s in report["snapshots"]), states)
            for row, shot in zip(report["snapshots"], manifest.snapshots):
                if shot.path.name == "intentionally_missing.enet":
                    self.assertEqual(row["code"], "missing_input")
                else:
                    self.check_witness(row, _pins(shot.path.read_bytes()), names)
            proof = report["replay"]
            self.assertEqual(proof["state"], "verified")
            if key == "B":
                # Compare each in-memory counterfactual with a separate
                # captured project, including the control retaining R4.
                titles = {g["id"]: g["title"] for g in proof["groups"]}
                controls = {None: "B00_control", "移除 JP1": "B10", "移除 JP2": "B01"}
                self.assertEqual(len(proof["checks"]), len(controls))
                self.assertEqual({titles.get(c["omit"]) for c in proof["checks"]}, set(controls))
                for check in proof["checks"]:
                    control = controls[titles.get(check["omit"])]
                    raw = (EXAMPLES / "inputs" / f"{control}.enet").read_bytes()
                    self.check_witness(check, _pins(raw), names)

    @unittest.skipUnless(os.getenv("PINTRACE_DEEP_TESTS") == "1", "set PINTRACE_DEEP_TESTS=1")
    def test_ten_thousand_replay_intervals(self):
        boards = []
        options = [None, *product("LRX", repeat=2)]
        for p, q in product(options, repeat=2):
            pairs = {ref: nets for ref, nets in (("P", p), ("Q", q)) if nets}
            raw = wiring(J1=["L"], J2=["R"], **pairs)
            boards.append((set(pairs), parse_enet(raw)))
        count = 0
        for (names_a, a), (names_b, b) in product(boards, repeat=2):
            names = names_a | names_b
            delta = Delta(a, b)
            tags = [g["id"] for g in delta.groups]
            self.assertEqual(delta.build([]).pins, a.pins)
            if tags:
                self.assertEqual(delta.build(tags).pins, b.pins)
            else:
                self.assertEqual(a.groups(), b.groups())
            proof = replay("a", "b", a, b, _rules(names))
            if proof["state"] != "verified":
                continue
            count += 1
            self.assertTrue(proof["kept"])
            self.assertEqual([c["omit"] for c in proof["checks"]], [None, *proof["kept"]])
            for check in proof["checks"]:
                selected = [g for g in proof["kept"] if g != check["omit"]]
                board = delta.build(selected)
                self.assertEqual(check["state"], "pass" if check["omit"] else "fail")
                self.check_witness(check, {str(p): v for p, v in board.pins.items()}, names)
        self.assertGreater(count, 2000)


if __name__ == "__main__":
    unittest.main()
