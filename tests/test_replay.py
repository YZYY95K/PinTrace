import itertools
import random
import unittest
from pintrace.graph import IdentityBook, evaluate
from pintrace.model import InputError, parse_enet
from pintrace.replay import Delta, replay
from tests.make import part, payload, wiring
from tests.test_graph import circuit, rules


def attempt(start, finish, *bridges, **options):
    return replay("a", "b", start, finish, rules(*bridges), **options)


class ReplayTests(unittest.TestCase):
    def test_past_ref_cannot_validate_a_reappearing_twin_without_uid(self):
        def board(*parts):
            return parse_enet(payload(part("J1", ["L"]), part("J2", ["R"]), *parts))
        p = part("P", ["L", "R"], uid="p")
        a = board(p, part("R4", ["X", "Y"], uid="old"))
        b = board(p)
        c = board(part("R4", ["L", "R"], uid=""))
        policy = rules("P")
        for history, previous in (((a, c), a), ((b, c), b), ((a, b, c), b)):
            with self.subTest(snapshots=len(history), previous=len(previous.parts)):
                book = IdentityBook(policy, history)
                self.assertEqual(evaluate(c, policy, book)["code"], "possible_rename")
                self.assertNotEqual(replay("prev", "c", previous, c, policy, book)["state"], "verified")

    def test_parallel_removals_and_noise(self):
        a = circuit(JP1=["L", "R"], JP2=["R", "L"], R4=["L", "R"])
        b = parse_enet(wiring(J1=["S"], J2=["T"]))
        r = attempt(a, b, "JP1", "JP2")
        self.assertEqual(r["state"], "verified")
        self.assertEqual(r["kept"], ["g01", "g02"])
        self.assertEqual([v["state"] for v in r["checks"]], ["fail", "pass", "pass"])
        self.assertEqual([v["path"][1]["via"] for v in r["checks"][1:]], ["JP1", "JP2"])
        self.assertEqual([v["kind"] for v in r["breaks"]], ["net", "bridge", "net"])
        self.assertEqual(len(r["trace"]), r["trials"])
        self.assertEqual(len({tuple(v["applied"]) for v in r["trace"]}), r["trials"])
        self.assertEqual(len(a.parts), 5)
        self.assertEqual(len(b.parts), 2)

    def test_name_permutation_does_not_rewire(self):
        a = circuit(R=["L", "R"])
        b = parse_enet(wiring(J1=["R"], J2=["L"], R=["R", "L"]))
        d = Delta(a, b)
        self.assertTrue(d.change["equivalent"])
        self.assertEqual(d.change["renamed"],
                         [{"from": "L", "to": "R", "count": 2},
                          {"from": "R", "to": "L", "count": 2}])
        self.assertFalse(d.groups)
        self.assertEqual(d.build(()).pins, a.pins)

    def test_split_and_touching_parts_are_atomic(self):
        a = parse_enet(wiring(J1=["L"], J2=["L"], U1=["L", "Q"]))
        b = parse_enet(wiring(J1=["L"], J2=["R"], C3=["R", "Z"]))
        d = Delta(a, b)
        self.assertEqual(len(d.groups), 1)
        self.assertEqual(d.groups[0]["kind"], "coupled")
        self.assertEqual(d.change["rewired"], ["J1.1", "J2.1"])
        self.assertEqual(d.build(["g01"]).pins, b.pins)
        r = attempt(a, b)
        self.assertEqual(r["state"], "verified")
        self.assertEqual(r["breaks"], [{"from": "J1.1", "to": "J2.1", "kind": "net", "via": "L"}])

    def test_pure_rename_and_disjoint_changes(self):
        a = parse_enet(wiring(J1=["L"], J2=["L"], U1=["J", "J"], C=["K"]))
        b = parse_enet(wiring(J1=["F"], J2=["R"], U1=["X", "Y"], C=["K2"]))
        d = Delta(a, b)
        self.assertEqual(len(d.groups), 2)
        self.assertEqual(d.change["renamed"], [{"from": "K", "to": "K2", "count": 1}])
        self.assertEqual(attempt(a, b)["kept"], ["g01"])

    def test_unknown_is_not_proof(self):
        a = circuit(P=["L", ""], Q=["L", "R"])
        b = circuit()
        r = attempt(a, b, "P", "Q")
        self.assertEqual(r["state"], "inconclusive")
        self.assertEqual([v["state"] for v in r["checks"]], ["fail", "unknown", "pass"])
        self.assertEqual(attempt(None, b)["state"], "unavailable")
        self.assertEqual(attempt(b, b)["state"], "unavailable")
        budget = attempt(a, b, "P", "Q", trial_limit=2)
        self.assertEqual(budget["trials"], 2)
        self.assertEqual(budget["state"], "inconclusive")
        self.assertFalse(budget["checks"])

    def test_revisit_retained_item_after_nonmonotone_edit(self):
        # A connects X-R, B connects L-X. Restoring A works only while
        # the added B exists. A single pass would incorrectly retain A.
        a = circuit(A=["X", "R"], C=["L", "R"], TP=["X"])
        b = circuit(B=["L", "X"], TP=["X"])
        result = attempt(a, b, "A", "B", "C")
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["kept"], ["g03"])
        self.assertIn(["g02", "g03"], [x["applied"] for x in result["trace"] if x["state"] == "pass"])
        self.assertEqual(result["checks"][1]["path"][1]["via"], "C")

    def test_identity_conflict_in_partial_replay(self):
        def board(name):
            return parse_enet(payload(part("J1", ["L"]), part("J2", ["R"]),
                                      part(name, ["L", "R"], uid="same")))
        d = Delta(board("X"), board("Y"))
        with self.assertRaisesRegex(InputError, "标识冲突"):
            d.build({"g02"})
        with self.assertRaises(InputError):
            d.build({"g06"})

    def test_completely_unassigned_jumper_cannot_confirm_a_regression(self):
        result = attempt(circuit(P=["", ""], Q=["L", "R"]), circuit(P=["", ""]), "P", "Q")
        self.assertEqual(result["state"], "unavailable")
        self.assertFalse(result["checks"])

    def test_unanchored_same_name_in_a_hybrid(self):
        d = Delta(circuit(X=["L", "N"]), circuit(Y=["N", "R"]))
        with self.assertRaisesRegex(InputError, "同名"):
            d.build(["g02"])
        self.assertEqual(len(d.build(["g01", "g02"]).parts), 3)

    def test_endpoint_renamed_and_original_ref_reassigned(self):
        a = circuit(P=["L", "R"])
        b = parse_enet(payload(part("X1", ["L"], uid="u-J1"), part("J2", ["R"]),
                               part("J1", ["L"], uid="probe")), {"X1": "J1", "J1": "TP"})
        d = Delta(a, b)
        self.assertEqual(d.build({g["id"] for g in d.groups}).parts, b.parts)
        self.assertEqual(attempt(a, b, "P")["state"], "verified")

    def test_case_variants_are_not_valid_together(self):
        d = Delta(circuit(a=["L"]), circuit(A=["R"]))
        with self.assertRaisesRegex(InputError, "冲突"):
            d.build(["g01"])

    def test_floating_state_is_distinct(self):
        a = circuit(D=[""])
        b = circuit(D=["U"])
        d = Delta(a, b)
        self.assertEqual(d.change["rewired"], ["D.1"])
        self.assertEqual(d.build([]).pins, a.pins)
        self.assertEqual(d.build(["g01"]).pins, b.pins)

    def test_large_interval_block_deletion(self):
        wires = {f"X{k}": ["L", "R"] for k in range(120)}
        r = attempt(circuit(JP=["L", "R"], **wires), circuit(), "JP")
        self.assertEqual(r["kept"], ["g01"])
        self.assertLess(r["trials"], 32)

    def test_random_roundtrip_and_rollback_certificates(self):
        rng = random.Random(5469)
        verified = 0
        policy = rules("X1", "X2")
        names = ["", "A", "B", "C", "D"]
        for _ in range(160):
            def rand():
                pins = {i: rng.choices(names, k=2) for i in ("X1", "X2", "R", "W") if rng.random() < .82}
                return parse_enet(wiring(J1=[rng.choice(names[1:])], J2=[rng.choice(names[1:])], **pins))
            a, b = rand(), rand()
            d = Delta(a, b)
            ids = [g["id"] for g in d.groups]
            self.assertEqual(d.build([]).pins, a.pins)
            if ids:
                self.assertEqual(d.build(ids).pins, b.pins)
            r = replay("v0", "v1", a, b, policy)
            if r["state"] == "verified":
                verified += 1
                self.assertEqual(evaluate(d.build(r["kept"]), policy)["state"], "fail")
                for combination in itertools.combinations(r["kept"], len(r["kept"]) - 1):
                    self.assertEqual(evaluate(d.build(combination), policy)["state"], "pass")
        self.assertGreater(verified, 4)


if __name__ == "__main__":
    unittest.main()
