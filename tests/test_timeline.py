import itertools
import unittest
from pintrace.timeline import summarize


def series(states):
    rows = [dict(id=str(i), state=dict(P="pass", F="fail", U="unknown")[k])
            for i, k in enumerate(states, 1)]
    return summarize(rows), [r["event"] for r in rows]


class TimelineTests(unittest.TestCase):
    def test_gap_then_earlier_observation(self):
        r, events = series("PUUFPFFP")
        self.assertEqual(r, dict(first_fail="4", last_pass="1", first_break="6",
                                  first_is_exact=False, restored=["5", "8"],
                                  gaps=[dict(first="2", last="3", before="1", after="4")]))
        self.assertEqual(events[3], "缺口后已断开")
        self.assertEqual(events[5], "确认断开")

    def test_gaps_at_edges_and_no_crossing(self):
        r, e = series("UFUUPU")
        self.assertEqual(r["restored"], [])
        self.assertIsNone(r["last_pass"])
        self.assertIsNone(r["gaps"][0]["before"])
        self.assertIsNone(r["gaps"][-1]["after"])
        self.assertEqual(e[4], "缺口后连通")
        self.assertFalse(series("FPF")[0]["first_is_exact"])
        self.assertTrue(series("PPFUFF")[0]["first_is_exact"])
        self.assertIsNone(series("UPP")[0]["last_pass"])

    def test_exhaustive_short_histories(self):
        # Independent reference computed from string matches.
        import re
        for states in itertools.product("PFU", repeat=7):
            raw = "".join(states)
            r, _ = series(raw)
            self.assertEqual(r["first_fail"], str(1 + raw.index("F")) if "F" in raw else None)
            self.assertEqual(r["first_break"], str(2 + raw.index("PF")) if "PF" in raw else None)
            self.assertEqual(r["first_is_exact"], bool(re.match("P+F", raw)))
            self.assertEqual(r["restored"], [str(m.end()) for m in re.finditer("FP", raw)])
            self.assertEqual([(g["first"], g["last"]) for g in r["gaps"]],
                             [(str(m.start()+1), str(m.end())) for m in re.finditer("U+", raw)])


if __name__ == "__main__":
    unittest.main()
