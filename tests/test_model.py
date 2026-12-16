import unittest

from pintrace.model import InputError, Pin, parse_enet, read_json
from tests.make import doc, encode, part, payload, wiring


class ModelTests(unittest.TestCase):
    def fails(self, code, raw, aliases=None):
        with self.assertRaises(InputError) as caught:
            parse_enet(raw, aliases)
        self.assertEqual(caught.exception.code, code)

    def test_numbers_are_strings_not_quantities(self):
        b = parse_enet(wiring(J4={"01": "30V", "1": "S", "1C12": "T", "A.7": "V"}))
        self.assertEqual(b.pins[Pin.parse("J4.01")], "30V")
        self.assertEqual(b.pins[Pin.parse("J4.1")], "S")
        self.assertEqual(b.pins[Pin.parse("J4.1C12")], "T")
        self.assertEqual(b.pins[Pin.parse("J4.A.7")], "V")

    def test_net_text_is_exact_and_empty_labels_never_connect(self):
        b = parse_enet(wiring(J1=["A", "a", "", "", "信号"], J2=["信号"]))
        self.assertEqual(len(b.nets), 3)
        self.assertNotIn("", b.nets)
        self.assertEqual(len(b.groups()), 5)
        self.assertEqual(b.nets["信号"], (Pin("J1", "5"), Pin("J2", "1")))
        with self.assertRaises(TypeError):
            b.pins[Pin("J1", "5")] = "new"

    def test_field_order_and_bom(self):
        a = part("U1", {"10": "b", "9": "a"})
        b = part("U1", {"9": "a", "10": "b"})
        self.assertEqual(parse_enet(b'\xef\xbb\xbf' + payload(a)), parse_enet(payload(b)))

    def test_aliases_keep_source_reference_and_reject_collisions(self):
        raw = wiring(X2=["A"], X3=["B"])
        board = parse_enet(raw, {"X2": "J1"})
        self.assertEqual(board.physical(Pin.parse("J1.1")), "X2.1")
        self.fails("bad_alias", raw, {"X2": "K", "X3": "k"})
        self.fails("alias_collision", raw, {"X2": "X3"})
        self.fails("bad_alias", raw, {"NO": "J"})

    def test_duplicate_keys_and_bad_versions(self):
        self.fails("duplicate_key", b'{"version":"2.0.0","version":"2.0.0"}')
        self.fails("duplicate_key", b'{"obj":{"number":"1","number":"2"}}')
        self.fails("enet_version", b'{"version":"2.0.1"}')
        self.fails("no_parts", encode(doc()))
        for raw in (b'[0]', b'{"y":NaN}', b'\xff\xfe\x01', b'{' * 100):
            self.fails("invalid_json", raw)

    def test_ambiguous_identity(self):
        self.fails("duplicate_ref", payload(part("A", ["x"]), part("a", ["x"])))
        self.fails("duplicate_uid", payload(part("A", ["x"]), part("B", ["y"], uid="u-A")))
        self.fails("bad_designator", payload(part("C?", ["A"])))
        self.fails("bad_designator", payload(part("U.1", ["A"])))

    def test_missing_or_malformed_pins(self):
        row = part("J1", ["A"])
        row["pinInfoMap"]["1"]["number"] = "01"
        self.fails("pin_mismatch", payload(row))
        self.fails("bad_net", wiring(J1=[None]))
        self.fails("bad_net", wiring(J1=[" H"]))
        self.fails("bad_net", wiring(J1=["a\u202eb"]))
        self.fails("no_pins", wiring(J1=[]))
        for wrong in [None, [], 3, "invalid"]:
            self.fails("bad_component", payload(wrong))

    def test_private_input_omitted_from_parse_error(self):
        with self.assertRaises(InputError) as e:
            read_json(b'{"details":"PRIVATE', limit=100)
        self.assertNotIn("PRIVATE", str(e.exception))
        with self.assertRaises(InputError):
            read_json(b'{"note":"s"}', limit=3)

    def test_programmatic_large_net(self):
        b = parse_enet(wiring(**{f"J{i}": ["GND", ""] for i in range(1000)}))
        self.assertEqual(len(b.nets["GND"]), 1000)
        self.assertEqual(len(b.groups()), 1001)


if __name__ == "__main__":
    unittest.main()
