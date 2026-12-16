"""Small, synthetic v1 report. The optional jsdom tests use it as well."""

import base64
import hashlib
import json
import re
import unittest
from copy import deepcopy

from pintrace.report import render_html


def sample():
    def route(ref):
        return [
            dict(kind="net", via="IN", **{"from": "J1.01", "to": ref + ".1"}),
            dict(kind="bridge", via=ref, **{"from": ref + ".1", "to": ref + ".2"}),
            dict(kind="net", via="OUT", **{"from": ref + ".2", "to": "J2.1"}),
        ]

    def evidence(state, ref="JP1"):
        endpoints = [
            dict(pin="J1.01", physical="P7.01", net="IN"),
            dict(pin="J2.1", physical="J2.1", net="OUT"),
        ]
        return {
            "state": state,
            "code": {"pass": "connected", "fail": "disconnected", "unknown": "missing"}[state],
            "reason": {"pass": "存在路径", "fail": "两端分离", "unknown": "未找到网表"}[state],
            "endpoints": endpoints if state != "unknown" else [],
            "path": route(ref) if state == "pass" else [],
            "islands": [dict(pin=e["pin"], count=1, pins=[e["pin"]], nets=[e["net"]])
                        for e in endpoints] if state == "fail" else [],
        }

    states = ["pass", "pass", "fail", "pass", "unknown", "fail", "fail", "pass"]
    snapshots = [
        dict(id=f"v{i}", input_type="enet", cache="off", elapsed_ms=0, note="",
             stats={}, change=None, **evidence(state))
        for i, state in enumerate(states, 1)
    ]
    snapshots[0]["path"][0]["via"] = "SRC"
    snapshots[0]["endpoints"][0]["net"] = "SRC"
    snapshots[1]["change"] = {
        "equivalent": True, "renamed": [{"from": "SRC", "to": "IN", "count": 3}],
        "added": [], "removed": [], "rewired": [],
    }
    snapshots[2]["note"] = "撤下两只跳线"
    snapshots[2]["change"] = {
        "equivalent": False, "renamed": [], "added": [], "removed": ["JP1", "JP2"],
        "rewired": ["J1.01", "J2.1"],
    }
    groups = [
        dict(id=f"g0{i}", title=f"移除 JP{i}", kind="remove", detail="取消跳线",
             pins=[f"JP{i}.1", f"JP{i}.2"]) for i in (1, 2)
    ]
    checks = [dict(omit=None, **evidence("fail")),
              dict(omit="g01", **evidence("pass", "JP1")),
              dict(omit="g02", **evidence("pass", "JP2"))]
    return {
        "schema": "pintrace-report/1", "title": "并联跳线回归",
        "source": "J1.01", "target": "J2.1", "identity": "strict", "empty_net": "unknown",
        "bridges": [dict(ref=f"JP{i}", pins=["1", "2"]) for i in (1, 2)],
        "snapshots": snapshots,
        "summary": {
            "first_fail": "v3", "first_break": "v3", "first_is_exact": True,
            "last_pass": "v2", "restored": ["v4", "v8"],
            "gaps": [dict(first="v5", last="v5", before="v4", after="v6")],
        },
        "replay": {
            "from": "v1", "to": "v3", "state": "verified", "reason": "两项共同作用",
            "groups": groups, "kept": ["g01", "g02"], "checks": checks, "trials": 3,
            "breaks": snapshots[0]["path"],
            "trace": [
                dict(applied=[g["id"] for g in groups if g["id"] != ch["omit"]],
                     state=ch["state"], code=ch["code"], reason=ch["reason"]) for ch in checks
            ],
        },
        "metrics": {"snapshots": 8, "pass": 4, "fail": 3, "unknown": 1, "exports": 0,
                    "cache_hits": 0, "elapsed_ms": 0},
    }


class HtmlReportTests(unittest.TestCase):
    def payload(self, html):
        match = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(match)
        return json.loads(match[1])

    def test_report_is_standalone_and_repeatable(self):
        report = sample()
        original = deepcopy(report)
        html = render_html(report)
        self.assertEqual(report, original)
        self.assertEqual(render_html(original), html)
        self.assertIn('lang="zh-CN"', html)
        self.assertIn('<noscript>', html)
        self.assertIn("确认恢复　v4、v8", html)
        self.assertIn("并联跳线回归", html)
        self.assertNotRegex(html, r'(?i)<(script|link|iframe|img)\b[^>]*\s(?:src|href)\s*=')
        self.assertIn("default-src 'none'", html)
        for code in re.findall(r"<(?:script|style)>(.+?)</(?:script|style)>", html, re.S):
            digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
            self.assertIn("sha256-" + digest, html)
        data = self.payload(html)
        self.assertEqual(data["summary"], original["summary"])
        self.assertEqual(data["snapshots"][2]["islands"], original["snapshots"][2]["islands"])
        self.assertEqual(data["replay"]["checks"][2]["path"][1]["via"], "JP2")
        self.assertEqual(data["snapshots"][0]["endpoints"][0]["physical"], "P7.01")

    def test_input_round_trips_as_text_only(self):
        marker = '</script><img src=x onerror="bad()"><&>\u2028\u2029'
        report = sample()
        report["title"] = marker
        report["snapshots"][0]["note"] = marker
        report["snapshots"][1]["path"][2]["via"] = "A" * 1024
        report["replay"]["groups"][1]["title"] = marker
        html = render_html(report)
        self.assertNotIn("<img", html)
        self.assertNotIn(".innerHTML", html)
        self.assertEqual(html.count("</script>"), 2)
        data = self.payload(html)
        self.assertEqual(data["title"], marker)
        self.assertEqual(data["snapshots"][0]["note"], marker)
        self.assertEqual(data["snapshots"][1]["path"][2]["via"], "A" * 1024)
        self.assertEqual(data["replay"]["groups"][1]["title"], marker)

    def test_excludes_unrelated_metadata(self):
        report = sample()
        report["project"] = "private-location"
        report["snapshots"][0]["raw"] = {"path": "private-location"}
        report["replay"]["groups"][1]["user"] = "private-location"
        self.assertNotIn("private-location", render_html(report))

    def test_physical_names_replacements_and_static_text(self):
        report = sample()
        row = report["snapshots"][1]
        row["change"]["replaced"] = ["R9"]
        into, bridge, out = row["path"]
        into["to_physical"] = "LK9.1"
        bridge.update(from_physical="LK9.1", to_physical="LK9.2", via_physical="LK9")
        out["from_physical"] = "LK9.2"
        island = report["snapshots"][2]["islands"][0]
        island["physical_pins"] = ["P7.01"]
        html = render_html(report)
        payload = self.payload(html)
        self.assertEqual(payload["snapshots"][1]["change"]["replaced"], ["R9"])
        self.assertEqual(payload["snapshots"][1]["path"], row["path"])
        self.assertEqual(payload["snapshots"][2]["islands"][0], island)
        fallback = html.split("<noscript>")[1].split("</noscript>")[0]
        self.assertIn("首次失败前最近通过　v2", fallback)
        self.assertIn("器件替换　R9", fallback)
        self.assertIn("P7.01 ─ IN ─ LK9.1 ─ [LK9] ─ LK9.2 ─ OUT ─ J2.1", fallback)
        self.assertIn("撤回「移除 JP1」　通过", fallback)
        self.assertIn("撤回「移除 JP2」　通过", fallback)

    def test_missing_optional_fields_and_empty_reports(self):
        for report in ({}, {"title": None, "summary": None, "snapshots": [], "replay": None},
                       {"snapshots": [{"id": "01", "state": "unknown", "reason": None}]}):
            with self.subTest(report=report):
                self.assertEqual(self.payload(render_html(report)).get("snapshots", []),
                                 report.get("snapshots", []))


if __name__ == "__main__":
    unittest.main()
