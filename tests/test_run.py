import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

from pintrace.__main__ import main
from pintrace.inputs import load_manifest
from pintrace.run import analyze, write_report
from tests.make import encode, wiring


class Integration(TestCase):
    def setUp(self):
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.out = self.root / "out"
        self.manifest = self.root / "check.json"
        self.doc = {
            "schema": "pintrace/1", "title": "双跳线</script><b>",
            "source": "J1.1", "target": "J2.1",
            "bridges": [{"ref": p, "pins": ["1", "2"], "part": "demo"} for p in ("P", "Q")],
            "snapshots": [],
            "replay": {"from": "v1", "to": "v4"},
        }
        for i, names in enumerate(("PQR", "QR", "PR", "", None, "QR"), 1):
            file = self.root / f"v{i}.enet"
            self.doc["snapshots"].append({"id": f"v{i}", "enet": file.name})
            if names is not None:
                file.write_bytes(wiring(J1=["left"], J2=["right"],
                                        **{k: ["left", "right"] for k in names}))
        self.save()

    def save(self):
        self.manifest.write_bytes(encode(self.doc))

    def cli(self, *args):
        console = io.StringIO()
        with redirect_stdout(console), redirect_stderr(console):
            code = main([str(self.manifest), "-o", str(self.out), *args])
        logs = console.getvalue()
        self.assertNotIn(str(self.root), logs)
        return code, logs

    def read(self):
        return json.loads((self.out / "report.json").read_bytes())

    def test_plain_cli(self):
        code, txt = self.cli()
        self.assertEqual(code, 0)
        self.assertIn("6 版", txt)
        self.assertIn("移除 P、移除 Q", txt)
        data = self.read()
        self.assertEqual(data["summary"]["gaps"], [dict(first="v5", last="v5", before="v4", after="v6")])
        self.assertEqual(data["summary"]["first_break"], "v4")
        self.assertEqual(data["summary"]["restored"], [])
        self.assertEqual(data["snapshots"][4]["code"], "missing_input")
        self.assertIsNone(data["snapshots"][5]["change"])
        self.assertEqual(data["metrics"]["exports"], 0)
        self.assertEqual(data["replay"]["state"], "verified")
        html = (self.out / "report.html").read_text("utf-8")
        self.assertNotIn(self.doc["title"], html)
        self.assertNotIn(self.root.name, html)
        self.assertNotIn(self.root.name, json.dumps(data))
        self.assertFalse((self.out / ".cache").exists())
        self.assertEqual(self.cli("--gate", "--quiet"), (4, ""))

    def test_gate_codes(self):
        self.doc["snapshots"] = self.doc["snapshots"][:4]
        self.save()
        self.assertEqual(self.cli("--gate")[0], 3)
        self.doc["snapshots"].pop()
        self.doc.pop("replay")
        self.save()
        self.assertEqual(self.cli("--gate")[0], 0)
        self.assertIsNone(self.read()["replay"])

    def test_unknown_not_an_event(self):
        self.doc["snapshots"][1]["enet"] = "missing.enet"
        self.doc["snapshots"].pop(2)
        self.save()
        self.assertEqual(self.cli("--gate")[0], 4)
        r = self.read()
        self.assertFalse(r["summary"]["first_is_exact"])
        self.assertIsNone(r["summary"]["first_break"])
        self.assertEqual(r["replay"]["state"], "verified")
        self.assertIn("未知版本", r["replay"]["reason"])

    def test_project_without_exporter(self):
        self.doc["snapshots"] = [{"id": "01", "project": "pr/demo.eprj3"}]
        self.doc.pop("replay")
        self.save()
        (self.root / "pr").mkdir()
        (self.root / "pr/demo.eprj3").write_bytes(b"demo")
        self.assertEqual(self.cli("--gate")[0], 4)
        self.assertEqual(self.read()["snapshots"][0]["code"], "eda_unavailable")
        self.assertEqual(self.read()["metrics"]["exports"], 0)

    def test_validate_before_replacing(self):
        self.assertEqual(self.cli()[0], 0)
        saved = (self.out / "report.json").read_bytes()
        self.assertEqual(self.cli("--trials", "1")[0], 2)
        self.assertEqual(self.cli("--timeout", "nan")[0], 2)
        self.assertEqual(self.cli("--eda", "relative.exe")[0], 2)
        self.assertEqual((self.out / "report.json").read_bytes(), saved)
        manifest = load_manifest(self.manifest)
        with patch("pintrace.run.render_html", side_effect=OSError("mock")):
            self.assertEqual(self.cli()[0], 2)
        self.assertEqual((self.out / "report.json").read_bytes(), saved)
        self.assertFalse(list(self.out.glob("*.tmp")))
        with self.assertRaises(ValueError):
            write_report(manifest, analyze(manifest), self.root / "v1.enet")

    def test_present_but_ambiguous_alias(self):
        self.doc["snapshots"][3]["aliases"] = {"J1": "J2"}
        self.save()
        self.assertEqual(self.cli()[0], 0)
        data = self.read()
        self.assertEqual(data["snapshots"][3]["code"], "alias_collision")
        self.assertEqual(data["replay"]["state"], "unavailable")
        self.assertFalse(data["summary"]["restored"])
