from __future__ import annotations

import itertools
import unittest
from pintrace.model import InputError, parse_enet
from pintrace.graph import Rules, IdentityBook, evaluate
from tests.make import part, payload, wiring


def rules(*names, **options):
    return Rules.load({"source": "J1.1", "target": "J2.1",
                       "bridges": [{"ref": name, "pins": ["1", "2"]} for name in names],
                       **options})


def circuit(**parts):
    return parse_enet(wiring(J1=["L"], J2=["R"], **parts))


def results(policy, *boards):
    book = IdentityBook(policy, boards)
    return [evaluate(b, policy, book) for b in boards]


class ConnectivityTests(unittest.TestCase):
    def test_no_auto_short(self):
        b = circuit(R1=["L", "R"], C1=["L", "R"])
        v = evaluate(b, rules())
        self.assertEqual(v["state"], "fail")
        self.assertEqual(v["islands"][0]["count"], 3)
        self.assertEqual(v["islands"][1]["pins"], ["C1.2", "J2.1", "R1.2"])
        self.assertFalse(set(v["islands"][0]["pins"]) & set(v["islands"][1]["pins"]))

    def test_wire_witness_includes_real_pins(self):
        b = circuit(R1=["L", "R"], R2=["R", "L"])
        v = evaluate(b, rules("R1"))
        self.assertEqual(v["state"], "pass")
        self.assertEqual(v["path"], [
            {"from": "J1.1", "to": "R1.1", "kind": "net", "via": "L"},
            {"from": "R1.1", "to": "R1.2", "kind": "bridge", "via": "R1"},
            {"from": "R1.2", "to": "J2.1", "kind": "net", "via": "R"},
        ])
        self.assertEqual(v["stats"]["bridges"], 1)

    def test_permission_is_for_one_pair(self):
        b = circuit(JP=["L", "Z", "R"])
        self.assertEqual(evaluate(b, rules("JP"))["state"], "fail")
        v = evaluate(b, rules(bridges=[{"ref": "JP", "pins": ["3", "1"], "part": "demo"}]))
        self.assertEqual(v["state"], "pass")
        self.assertEqual(v["path"][1]["to"], "JP.3")

    def test_disconnected_and_unknown_are_different(self):
        no = parse_enet(wiring(J1=["L"]))
        empty = parse_enet(wiring(J1=[""], J2=[""]))
        self.assertEqual(evaluate(no, rules())["code"], "missing_endpoint")
        self.assertEqual(evaluate(empty, rules())["state"], "unknown")
        self.assertEqual(evaluate(empty, rules(empty_net="isolated"))["state"], "fail")
        self.assertEqual(evaluate(circuit(P=["L", ""]), rules("P"))["code"], "empty_bridge")
        self.assertEqual(evaluate(circuit(P=["X", ""]), rules("P"))["state"], "fail")

    def test_permission_mismatch(self):
        p = circuit(P=["L", "R"])
        wrong = rules(bridges=[{"ref": "P", "pins": ["2", "1"], "part": "other"}])
        self.assertEqual(evaluate(p, wrong)["code"], "bridge_sku")
        self.assertEqual(evaluate(circuit(P=["L"]), rules("P"))["code"], "bridge_pin")
        self.assertEqual(results(rules("P"), circuit())[0]["code"], "unknown_reference")

    def test_invalid_rules(self):
        for kw in [{"bridges": [{"ref": "A", "pins": ["1", "1"]}]},
                   {"source": "J2.1"}, {"bridges": [1]}, {"identity": True}]:
            with self.assertRaises(InputError):
                rules(**kw)
        with self.assertRaises(InputError):
            rules("A", "A")

    def test_parallel_paths_exist_independently(self):
        boards = [circuit(**{n: ["L", "R"] for i, n in enumerate("PQ") if flags[i]})
                  for flags in itertools.product((True, False), repeat=2)]
        vals = results(rules("P", "Q"), *boards)
        self.assertEqual([v["state"] for v in vals], ["pass", "pass", "pass", "fail"])
        self.assertEqual([v["stats"]["bridges"] for v in vals], [2, 1, 1, 0])
        self.assertEqual([v["path"][1]["via"] for v in vals[:3]], ["P", "P", "Q"])

    def test_policy_does_not_follow_reused_reference(self):
        def rev(name="P", uid="old", sku="foo", aliases=None):
            return parse_enet(payload(part("J1", ["L"]), part("J2", ["R"]),
                                      part(name, ["L", "R"], sku=sku, uid=uid)), aliases)
        a, b, c, d = rev(), rev(uid="new"), rev(sku="other"), rev("Z")
        states = results(rules("P"), a, b, c, d)
        self.assertEqual([v["code"] for v in states],
                         ["connected", "identity_uncertain", "different_part", "unexpected_rename"])
        self.assertEqual(results(rules("P"), a, rev("Z", aliases={"Z": "P"}))[1]["state"], "pass")
        checked = results(rules("P", identity="reviewed_refs"), a, b, c)
        self.assertEqual([s["state"] for s in checked], ["pass", "pass", "unknown"])

    def test_high_fanout_single_hop(self):
        b = parse_enet(wiring(**{f"J{i}": ["common"] for i in range(5000)}))
        state = evaluate(b, rules())
        self.assertEqual(state["state"], "pass")
        self.assertEqual(len(state["path"]), 1)

    def test_unknown_can_span_a_separate_island(self):
        for board, allowed in ((circuit(P=["", ""]), ("P",)),
                               (circuit(P=["Z", ""], Q=["Z", ""]), ("P", "Q"))):
            self.assertEqual(evaluate(board, rules(*allowed))["code"], "empty_bridge")
            self.assertEqual(evaluate(board, rules(*allowed, empty_net="isolated"))["state"], "fail")
        separate = circuit(P=["Z", ""], Q=["Y", ""])
        self.assertEqual(evaluate(separate, rules("P", "Q"))["state"], "fail")
        connected = circuit(P=["", ""], Q=["L", "R"])
        self.assertEqual(evaluate(connected, rules("P", "Q"))["state"], "pass")

    def test_rename_without_confirmed_id_does_not_indicate_removal(self):
        def revision(name, uid, other=None):
            parts = [part("J1", ["L"]), part("J2", ["R"]), part(name, ["L", "R"], uid=uid)]
            if other:
                parts.append(part(other, ["L", "R"], uid=""))
            return parse_enet(payload(*parts))
        for before, after in (("", ""), ("uP", ""), ("", "uQ")):
            a, b = revision("P", before), revision("Q", after)
            self.assertEqual(results(rules("P"), a, b)[1]["code"], "possible_rename")
            self.assertEqual(results(rules("P", identity="reviewed_refs"), a, b)[1]["state"], "fail")
        old, same = revision("P", "uP", "Q"), revision("Q", "")
        self.assertEqual(results(rules("P"), old, same)[1]["code"], "possible_rename")
        before = parse_enet(payload(part("J1", ["L"]), part("J2", ["R"]),
                                    part("P", ["L", "R"], uid=""), part("Q", ["X", "Y"], uid="old")))
        self.assertEqual(results(rules("P"), before, revision("Q", "new"))[1]["code"], "possible_rename")

    def test_coexisting_twin_needs_positive_evidence_to_rule_out_rename(self):
        for anchor_uid, old_uid, current_uid in itertools.product(("", "p"), ("", "q"), ("", "q", "new")):
            with self.subTest(anchor=anchor_uid, old=old_uid, new=current_uid):
                a = parse_enet(payload(part("J1", ["L"]), part("J2", ["R"]),
                                       part("P", ["L", "R"], uid=anchor_uid),
                                       part("Q", ["X", "Y"], uid=old_uid)))
                b = parse_enet(payload(part("J1", ["L"]), part("J2", ["R"]),
                                       part("Q", ["L", "R"], uid=current_uid)))
                checked = results(rules("P"), a, b)[1]
                # A UID distinct from P's, or a UID matching a simultaneous twin,
                # supplies positive evidence that Q cannot be the missing P.
                proved = current_uid and (anchor_uid or old_uid == current_uid)
                if proved:
                    self.assertEqual(checked["state"], "fail")
                else:
                    self.assertEqual(checked["code"], "possible_rename")

    def test_show_original_pins_for_reviewed_aliases(self):
        board = parse_enet(wiring(J1=["L"], K2=["R"], Q=["L", "R"]), {"Q": "P", "K2": "J2"})
        v = evaluate(board, rules("P"))
        self.assertEqual(v["path"][0]["to_physical"], "Q.1")
        self.assertEqual(v["path"][1]["via_physical"], "Q")
        self.assertEqual(v["path"][2]["to_physical"], "K2.1")
        v = evaluate(board, rules())
        self.assertEqual(v["islands"][0]["physical_pins"], ["J1.1", "Q.1"])


if __name__ == "__main__":
    unittest.main()
