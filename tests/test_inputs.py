"""Local fixtures exercise both direct reads and simulated .eprj3 exports."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pintrace.exporter import ExportError, project_digest
from pintrace.inputs import Reader, load_manifest
from pintrace.model import InputError, Pin
from tests.make import encode, part, payload, wiring


NET = wiring(J1=["SRC"], J2=["DST"], JP=["SRC", "DST"])
SECOND = wiring(J1=["LINK"], J2=["LINK"])
SECRET = "private-test-folder"


class Adapter:
    def __init__(self):
        self.calls = []
        self.version = "test/1"
        self.data = NET
        self.on_export = lambda: None
        self.on_identify = lambda: None

    def identity(self):
        self.on_identify()
        return self.version

    def export(self, project):
        self.calls.append(project)
        self.on_export()
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class InputFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / SECRET
        self.root.mkdir()
        self.manifest = self.root / "核验.json"
        self.enet = self.root / "图纸 1.enet"
        self.project = self.root / "v1" / "main.eprj3"
        self.page = self.project.parent / "sch" / "P1.esch2"
        self.page.parent.mkdir(parents=True)
        self.project.write_bytes(b"entry")
        self.page.write_bytes(b"schematic")
        self.enet.write_bytes(NET)
        self.cache = self.root / "results" / ".cache"
        self.adapter = Adapter()
        self.doc = dict(schema="pintrace/1", title="逐版核对", source="J1.1", target="J2.1",
                        snapshots=[dict(id="01", enet="./图纸 1.enet", note="核对位号"),
                                   dict(id="1", project="v1\\main.eprj3")])

    def load(self, **edits):
        self.manifest.write_bytes(b"\xef\xbb\xbf" + encode({**self.doc, **edits}))
        return load_manifest(self.manifest)

    def run_one(self, **edits):
        m = self.load(**edits)
        return Reader(m, exporter=self.adapter, cache=self.cache).read(m.snapshots[-1])


class ManifestTests(InputFixture):
    def test_manifest_conserves_ids_notes_and_paths(self):
        m = self.load(replay={"from": "01", "to": "1"})
        self.assertEqual(m.title, "逐版核对")
        self.assertEqual(m.path, self.manifest)
        self.assertEqual(m.replay, ("01", "1"))
        self.assertEqual([s.id for s in m.snapshots], ["01", "1"])
        self.assertEqual([s.kind for s in m.snapshots], ["enet", "project"])
        self.assertEqual([s.path for s in m.snapshots], [self.enet, self.project])
        self.assertEqual([s.note for s in m.snapshots], ["核对位号", ""])
        self.assertEqual(m.rules.identity, "strict")
        self.assertIsNone(self.load().replay)

    def test_invalid_manifest(self):
        first = self.doc["snapshots"][0]
        bad = [
            {"schema": "pintrace/2"}, {"typo": 1}, {"title": ""}, {"source": "bad"},
            {"snapshots": []}, {"snapshots": None}, {"snapshots": [None]},
            {"snapshots": [first, first]}, {"snapshots": [dict(id=1, enet="a.enet")]},
            {"snapshots": [dict(first, id="")]}, {"snapshots": [dict(first, notes="")]},
            {"snapshots": [dict(first, project="a.eprj3")]}, {"snapshots": [dict(id="a")]},
            {"snapshots": [dict(first, aliases=42)]},
            {"snapshots": [dict(first, aliases={"U": "X", "V": "x"})]},
            {"snapshots": [dict(first, aliases={"U": "X", "u": "Y"})]},
            {"replay": {"from": "1", "to": "01"}}, {"replay": {"from": "1", "to": "1"}},
            {"replay": {"from": "01", "to": "2"}}, {"replay": {}}, {"replay": None},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(InputError):
                self.load(**data)
        for raw in (b"{}", b"\xff", b'{"a":1,"a":2}', b'{"n":Infinity}', b"[]"):
            self.manifest.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(InputError):
                load_manifest(self.manifest)

    def test_invalid_snapshot_paths(self):
        for name in ["", "http://example.com/h.enet", "C:photo.enet", r"C:\data\a.enet",
                     r"\\server\share\test.enet", "/root/s.enet", "a/../p.enet",
                     r"z\..\p.enet", "s.enet:stream.enet", "LPT1.enet", "a./b.enet",
                     "a /b.enet", "a?.enet", "s.enet/", "x.txt", "main.eprj3",
                     "A\x00.enet", r"\\?\C:\d\a.enet", "secret\n.enet", "../d.enet"]:
            with self.subTest(name=name), self.assertRaises(InputError):
                self.load(snapshots=[dict(id="x", enet=name)])
        with self.assertRaises(InputError):
            self.load(snapshots=[dict(id="x", project="bad.enet")])

    def test_output_cannot_alias_any_source(self):
        m = self.load()
        m.validate_output(self.cache)
        m.validate_output(self.root / "v10" / "x")
        for bad in [self.manifest, self.project, self.page, self.enet, self.project.parent,
                    self.project.parent / "unused" / "report", self.enet / "out"]:
            with self.subTest(path=bad), self.assertRaises(InputError):
                m.validate_output(bad)
        for bad in [self.root, self.project.parent, self.page, self.manifest]:
            with self.subTest(path=bad), self.assertRaises(InputError):
                Reader(m, cache=bad)
        self.assertFalse(self.cache.exists())

    def test_hard_link_output_refused(self):
        m = self.load()
        alias = self.root / "output"
        try:
            os.link(self.enet, alias)
        except OSError:
            self.skipTest("Filesystem does not provide hardlinks")
        with self.assertRaises(InputError):
            m.validate_output(alias)

    def test_reparse_points_rejected_before_opening(self):
        m = self.load()
        original = Path.lstat

        def as_link(path):
            if path in {self.enet, self.root / "results"}:
                return SimpleNamespace(st_mode=stat.S_IFREG,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, "lstat", as_link):
            self.assertEqual(Reader(m).read(m.snapshots[0]).code, "path_link")
            with self.assertRaises(InputError) as error:
                m.validate_output(self.cache)
            self.assertEqual(error.exception.code, "path_link")


class ReadTests(InputFixture):
    def test_snapshot_from_outside_the_manifest_is_refused(self):
        m = self.load()
        altered = replace(m.snapshots[0], path=self.project)
        result = Reader(m, exporter=self.adapter).read(altered)
        self.assertEqual((result.code, result.board, result.exports), ("foreign_snapshot", None, 0))

    def test_direct_input_never_uses_client_or_cache(self):
        m = self.load(snapshots=[dict(id="1", enet=self.enet.name, aliases={"JP": "K"})])
        r = Reader(m, exporter=self.adapter, cache=self.cache).read(m.snapshots[0])
        self.assertEqual((r.cache, r.exports, r.code), ("none", 0, "loaded"))
        self.assertEqual(r.board.physical(Pin("K", "1")), "JP.1")
        self.assertEqual(r.fingerprint, hashlib.sha256(NET).hexdigest())
        self.assertGreaterEqual(r.elapsed_ms, 0)
        self.assertFalse(self.cache.exists())
        self.assertEqual(self.adapter.calls, [])

    def test_missing_files_and_invalid_enet_do_not_hide_good_snapshots(self):
        rows = [dict(id="1", enet="missing.enet"), dict(id="2", project="z/missing.eprj3"),
                *[dict(row, id=str(i)) for i, row in enumerate(self.doc["snapshots"], 3)]]
        m = self.load(snapshots=rows)
        reader = Reader(m)
        results = [reader.read(s) for s in m.snapshots]
        self.assertEqual([r.code for r in results],
                         ["missing_input", "missing_input", "loaded", "eda_unavailable"])
        self.assertFalse(any(r.exports for r in results))
        for data, code in [(b"bad", "invalid_json"),
                           (payload(part("U", ["D"]), part("U", ["X"])), "duplicate_ref")]:
            self.enet.write_bytes(data)
            result = reader.read(m.snapshots[2])
            self.assertIsNone(result.board)
            self.assertEqual(result.code, code)
            self.assertEqual(result.fingerprint, hashlib.sha256(data).hexdigest())

    def test_bad_read_never_exposes_private_file_path(self):
        for exc in [PermissionError(str(self.enet)), RuntimeError(SECRET)]:
            with self.subTest(error=type(exc)):
                self.adapter.data = exc
                r = self.run_one()
                self.assertEqual((r.code, r.exports, r.board), ("input_io", 1, None))
                self.assertNotIn(SECRET, r.reason)
        self.assertFalse(self.cache.exists())

    def test_cache_disabled_still_checks_source(self):
        m = self.load()
        reader = Reader(m, exporter=self.adapter)
        for _ in range(2):
            r = reader.read(m.snapshots[-1])
            self.assertEqual((r.code, r.cache, r.exports), ("loaded", "off", 1))
            self.assertEqual(r.fingerprint, project_digest(self.project))
        self.assertEqual(self.adapter.calls, [self.project, self.project])
        self.assertFalse(self.cache.exists())

    def test_cold_and_hot_private_artifacts(self):
        before = project_digest(self.project)
        cold = self.run_one()
        hot = self.run_one(title="仅改变说明")
        self.assertEqual((cold.cache, cold.exports), ("miss", 1))
        self.assertEqual((hot.cache, hot.exports), ("hit", 0))
        self.assertEqual(cold.board, hot.board)
        self.assertEqual(cold.fingerprint, hot.fingerprint)
        self.assertEqual(before, project_digest(self.project))
        self.assertEqual(self.adapter.calls, [self.project])
        net, = self.cache.glob("*.enet")
        info, = self.cache.glob("*.json")
        self.assertEqual(net.read_bytes(), NET)
        self.assertEqual(info.stem, net.stem)
        self.assertNotIn(SECRET, info.read_text(encoding="utf-8"))
        meta = json.loads(info.read_bytes())
        self.assertEqual(meta["source_sha256"], before)
        self.assertEqual(meta["enet_sha256"], hashlib.sha256(NET).hexdigest())
        self.assertEqual(meta["exporter"], self.adapter.version)
        self.assertEqual(set(self.cache.iterdir()), {net, info})

    def test_every_dependency_is_in_cache_key(self):
        self.assertEqual(self.run_one().cache, "miss")
        self.assertEqual(self.run_one().cache, "hit")
        self.page.write_bytes(b"SCHEMATIC")
        self.assertEqual(self.run_one().cache, "miss")
        (self.page.parent / "new").mkdir()
        self.assertEqual(self.run_one().cache, "miss")
        self.assertEqual(self.run_one(identity="reviewed_refs").cache, "miss")
        self.assertEqual(self.run_one(bridges=[{"ref": "JP", "pins": ["1", "2"]}]).cache, "miss")
        self.assertEqual(self.run_one(snapshots=[
            dict(self.doc["snapshots"][1], aliases={"JP": "K"})]).cache, "miss")
        self.adapter.version = "test/2"
        self.assertEqual(self.run_one().cache, "miss")
        with patch("pintrace.inputs.__version__", "next"):
            self.assertEqual(self.run_one().cache, "miss")
        self.assertEqual(len(self.adapter.calls), 8)
        self.assertEqual(len(list(self.cache.glob("*.json"))), 8)

    def test_corrupt_valid_or_missing_cache_is_rebuilt(self):
        self.run_one()
        info, = self.cache.glob("*.json")
        net = info.with_suffix(".enet")
        for target, data in [(net, SECOND), (info, b"{}"), (info, None), (net, None)]:
            if data is None:
                target.unlink()
            else:
                target.write_bytes(data)
            r = self.run_one()
            self.assertEqual((r.cache, r.exports), ("miss", 1))
            self.assertEqual(net.read_bytes(), NET)
            self.assertEqual(self.run_one().cache, "hit")

    def test_reparsed_cache_must_be_a_valid_netlist(self):
        self.run_one()
        info, = self.cache.glob("*.json")
        net = info.with_suffix(".enet")
        malformed = b"{}"
        net.write_bytes(malformed)
        meta = json.loads(info.read_bytes())
        meta["enet_sha256"] = hashlib.sha256(malformed).hexdigest()
        info.write_bytes(json.dumps(meta, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode())
        self.assertEqual(self.run_one().cache, "miss")
        self.assertEqual(net.read_bytes(), NET)

    def test_invalid_exports_are_not_cached(self):
        for data, code in [(b"{}", "enet_version"), (ExportError("EXPORT", "导出失败"), "EXPORT")]:
            self.adapter.data = data
            result = self.run_one()
            self.assertEqual((result.code, result.board, result.exports), (code, None, 1))
            self.assertFalse(self.cache.exists())
        self.adapter.data = NET
        self.assertEqual(self.run_one().cache, "miss")

    def test_no_fallback_when_client_identity_is_missing(self):
        self.run_one()
        self.adapter.version = ""
        result = self.run_one()
        self.assertEqual((result.code, result.board, result.exports), ("eda_identity", None, 0))

    def test_project_changed_during_export_is_discarded(self):
        self.adapter.on_export = lambda: self.page.write_bytes(b"changed")
        r = self.run_one()
        self.assertEqual((r.code, r.board, r.exports), ("PROJECT_CHANGED", None, 1))
        self.assertFalse(self.cache.exists())

    def test_project_changed_after_initial_digest_is_not_a_usable_hit(self):
        self.run_one()
        self.adapter.on_identify = lambda: self.page.write_bytes(b"changed")
        r = self.run_one()
        self.assertEqual((r.code, r.board, r.exports), ("PROJECT_CHANGED", None, 0))
        self.assertNotEqual(r.cache, "hit")

    def test_cache_write_failure_preserves_valid_board(self):
        with patch("pintrace.inputs.os.replace", side_effect=PermissionError(SECRET)):
            result = self.run_one()
        self.assertIsNotNone(result.board)
        self.assertEqual((result.code, result.cache, result.exports), ("cache_write", "off", 1))
        self.assertNotIn(SECRET, result.reason)
        self.assertFalse(list(self.cache.iterdir()))

    def test_partial_pair_is_replaced_on_next_pass(self):
        replace_file = os.replace

        def interrupt(tmp, target):
            if target.suffix == ".json":
                raise PermissionError(SECRET)
            replace_file(tmp, target)

        with patch("pintrace.inputs.os.replace", side_effect=interrupt):
            first = self.run_one()
        self.assertEqual(first.code, "cache_write")
        self.assertEqual([p.suffix for p in self.cache.iterdir()], [".enet"])
        self.assertEqual(self.run_one().cache, "miss")
        self.assertEqual(self.run_one().cache, "hit")
        self.assertEqual(len(self.adapter.calls), 2)


if __name__ == "__main__":
    unittest.main()
