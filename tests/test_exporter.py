"""Exercise the entire editor boundary with an in-memory substitute for the CLI."""

from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pintrace import exporter
from pintrace.exporter import EdaExporter, ExportError, project_digest


VERSION = "4.1.128.eafc08c8"
SECRET = "private-label-not-for-the-report"
NETLIST = ('\ufeff{"version":"2.0.0","components":{},"comment":"电路 ' + "x" * 12500 + '"}\r\n').encode()


def payload(blob=NETLIST):
    return {"exported": True, "size": len(blob), "base64": base64.b64encode(blob).decode("ascii")}


class FakeCli:
    """Only the commands present in a read-only export are implemented."""

    def __init__(self):
        self.calls = []
        self.copies = []
        self.sessions = {"existing": {"sessionId": "existing", "origin": "user", "title": SECRET}}
        self.mode = "HALF_OFFLINE"
        self.mode_after_open = None
        self.doctor = {"connected": True, "versionMatch": True, "bridgeVersion": VERSION, "endpoint": SECRET}
        self.invoke = lambda path: payload()
        self.opened = {}
        self.open_timeout = False
        self.close_errors = 0
        self.script = None

    def __call__(self, command, *, input, stdout, stderr, timeout, shell, check):
        args = command[1:]
        self.calls.append(args)
        if shell or check or stdout != subprocess.PIPE or stderr != subprocess.DEVNULL:
            raise AssertionError("Unsafe subprocess configuration")
        if args == ["--help"]:
            return subprocess.CompletedProcess(command, 0, f"\r\nJLCEDA Pro {VERSION}\r\nUsage:\r\n".encode())
        if args == ["doctor"]:
            value = self.doctor
        elif args == ["mode", "query"]:
            value = {"mode": self.mode}
        elif args == ["session", "list"]:
            value = list(self.sessions.values())
        elif args[:3] == ["open", "--headless", "--path"]:
            self.copies.append(Path(args[3]))
            value = {"sessionId": "new", "headless": True, "path": args[3], "renderId": 3, **self.opened}
            self.sessions.setdefault(value["sessionId"], {"origin": "cli", **value})
            if self.mode_after_open:
                self.mode = self.mode_after_open
            if self.open_timeout:
                raise subprocess.TimeoutExpired(command, timeout, output=SECRET.encode())
        elif args[:5] == ["invoke", "--session", "new", "--code-file", "-"]:
            self.script = input.decode()
            value = self.invoke(self.copies[-1])
        elif args == ["session", "close", "--session", "new", "--destroy"]:
            if self.close_errors:
                self.close_errors -= 1
                raise OSError(SECRET)
            self.sessions.pop("new")
            value = {"sessionId": "new", "status": "closed", "headless": True}
        else:
            raise AssertionError(f"Unexpected CLI operation {args}")
        output = json.dumps({"ok": True, "value": value, "logs": [SECRET]}).encode()
        return subprocess.CompletedProcess(command, 0, output)


class ProjectFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "版本 01"
        self.entry = self.root / "board.eprj3"
        self.page = self.root / "sch" / "主图" / "P1.esch2"
        self.page.parent.mkdir(parents=True)
        self.page.write_bytes(b"page")
        self.entry.write_bytes(SECRET.encode())
        (self.root / "panel").mkdir()
        (self.root / "附录.bin").write_bytes(b"\0\xff")

    def error(self, code, function, *args):
        with self.assertRaises(ExportError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)
        message = caught.exception.message
        self.assertEqual(str(caught.exception), message)
        for private in (SECRET, self.tmp.name, "board.eprj3", "existing"):
            self.assertNotIn(private, message)


class ProjectTests(ProjectFixture):
    def test_digest_all_paths_and_bytes_without_mtime(self):
        original = project_digest(self.entry)
        self.assertRegex(original, r"^[0-9a-f]{64}$")
        os.utime(self.page, (1000000000, 1000000000))
        self.assertEqual(project_digest(self.entry), original)
        for item in (self.page, self.entry, self.root / "附录.bin"):
            old = item.read_bytes()
            item.write_bytes(old + b"!")
            self.assertNotEqual(project_digest(self.entry), original)
            item.write_bytes(old)
        self.page.rename(self.page.with_name("P2.esch2"))
        self.assertNotEqual(project_digest(self.entry), original)
        self.page.with_name("P2.esch2").rename(self.page)
        (self.root / "panel").rmdir()
        self.assertNotEqual(project_digest(self.entry), original)

    def test_dedicated_directory_and_resource_limits(self):
        self.error("PROJECT_BOUNDARY", project_digest, self.page)
        for extra in (self.root / "other.eprj3", self.page.parent / "nested.eprj", self.root / ".git"):
            extra.touch()
            self.error("PROJECT_BOUNDARY", project_digest, self.entry)
            extra.unlink()
        for limit in ("_MAX_ITEMS", "_MAX_SOURCE"):
            with patch.object(exporter, limit, 1):
                self.error("PROJECT_TOO_LARGE", project_digest, self.entry)
        self.page.unlink()
        self.error("PROJECT_BOUNDARY", project_digest, self.entry)
        self.error("PROJECT_IO", project_digest, self.root / "missing.eprj3")

    def test_reparse_points_and_links_include_ancestors(self):
        original = Path.lstat
        for target in (self.entry, self.page, self.root, self.root.parent, self.page.parent):
            for is_link in (False, True):
                def inspect(path):
                    if path == target:
                        return SimpleNamespace(st_mode=stat.S_IFLNK if is_link else stat.S_IFREG,
                                               st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    return original(path)
                with patch.object(Path, "lstat", inspect):
                    self.error("PROJECT_LINK", project_digest, self.entry)


class ExportTests(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.cli = FakeCli()
        mock = patch.object(exporter.subprocess, "run", self.cli)
        mock.start()
        self.addCleanup(mock.stop)
        self.exporter = EdaExporter(Path(self.tmp.name) / "example.exe")

    def assert_clean(self):
        self.assertEqual(set(self.cli.sessions), {"existing"})
        for copy in self.cli.copies:
            self.assertFalse(copy.parent.parent.exists())

    def test_lazy_identity_and_full_copy_round_trip(self):
        self.assertFalse(self.cli.calls)
        identity = self.exporter.identity()
        self.assertEqual(identity.count(VERSION), 2)
        self.assertIn("2.0.0", identity)
        self.assertNotIn(SECRET, identity)
        self.assertNotIn(self.tmp.name, identity)
        self.assertEqual(identity, self.exporter.identity())
        self.assertEqual(self.cli.calls, [["--help"], ["doctor"]])
        expected = project_digest(self.entry)

        def inspect(copy):
            self.assertNotEqual(copy, self.entry)
            self.assertFalse(copy.is_relative_to(self.root))
            self.assertEqual(copy.name, self.entry.name)
            self.assertEqual(project_digest(copy), expected)
            copy.write_bytes(b"editor changes the disposable copy")
            return payload()

        self.cli.invoke = inspect
        for self.cli.mode in ("HALF_OFFLINE", "OFFLINE"):
            self.assertEqual(self.exporter.export(self.entry), NETLIST)
            self.assertEqual(project_digest(self.entry), expected)
            self.assert_clean()
        self.assertNotEqual(*self.cli.copies)
        self.assertNotIn(SECRET, self.cli.script)
        self.assertNotIn(str(self.root), self.cli.script)
        actions = ["getCurrentProjectInfo", "waitForReady", "getAllSchematicsInfo", "openDocument",
                   "waitForDocumentReady", "activateDocument", "waitForAllDocsConsistent",
                   "getNetlistFile('snapshot', 'JLCEDA')"]
        positions = [self.cli.script.index(action) for action in actions]
        self.assertEqual(positions, sorted(positions))

    def test_reject_online_unknown_or_client_not_connected(self):
        for self.cli.mode in ("ONLINE", "unknown", None):
            self.error("EDA_MODE", self.exporter.export, self.entry)
        self.assertFalse(self.cli.copies)
        for field, val, code in (("connected", False, "EDA_CONNECT"), ("bridgeVersion", SECRET, "EDA_VERSION"),
                                 ("versionMatch", False, "EDA_VERSION")):
            with patch.dict(self.cli.doctor, {field: val}):
                self.error(code, EdaExporter("fake").identity)

    def test_refuse_unverified_or_existing_window(self):
        for self.cli.opened in ({"sessionId": "existing"}, {"headless": False}, {"path": SECRET},
                                {"origin": "user"}, {"sessionId": "--session"}):
            with self.subTest(opened=self.cli.opened):
                self.cli.sessions.pop("new", None)
                code = "EDA_CLEANUP" if self.cli.opened.get("sessionId") == "--session" else "EDA_SESSION"
                self.error(code, self.exporter.export, self.entry)
                self.assertNotIn("invoke", [args[0] for args in self.cli.calls])
                self.assertFalse(any(args[:2] == ["session", "close"] for args in self.cli.calls))
                self.assertFalse(self.cli.copies[-1].parent.parent.exists())

    def test_open_timeout_finds_only_own_copy(self):
        self.cli.open_timeout = True
        self.error("EDA_TIMEOUT", self.exporter.export, self.entry)
        self.assert_clean()

    def test_mode_change_while_opening_never_invokes(self):
        self.cli.mode_after_open = "ONLINE"
        self.error("EDA_MODE", self.exporter.export, self.entry)
        self.assertIsNone(self.cli.script)
        self.assert_clean()

    def test_only_retry_before_project_attachment_and_reuse_owned_window(self):
        missing = {"exported": False, "reason": "missing"}
        replies = iter([missing, missing, payload()])
        self.cli.invoke = lambda _: next(replies)
        self.assertEqual(self.exporter.export(self.entry), NETLIST)
        self.assertEqual(len(self.cli.copies), 1)
        calls = [args for args in self.cli.calls if args[0] == "invoke"]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(args[1:3] == ["--session", "new"] for args in calls))
        self.assertEqual(sum(args[:2] == ["session", "close"] for args in self.cli.calls), 1)
        self.assert_clean()

    def test_retries_bounded_and_never_replay_a_possible_export(self):
        for result, count, code in (
            ({"exported": False, "reason": "missing"}, 4, "EDA_READY"),
            ({"exported": False, "reason": "api"}, 1, "EDA_EXPORT"),
            ({"exported": False, "reason": "ready"}, 1, "EDA_READY"),
            ({"exported": True, "reason": "missing"}, 1, "ENET_FORMAT"),
            ({"reason": "missing"}, 1, "EDA_READY"),
        ):
            with self.subTest(reason=result):
                self.cli.calls.clear()
                self.cli.invoke = lambda _: result
                self.error(code, self.exporter.export, self.entry)
                self.assertEqual(sum(args[0] == "invoke" for args in self.cli.calls), count)
                self.assertEqual(sum(args[0] == "open" for args in self.cli.calls), 1)
                self.assert_clean()

    def test_temporary_space_cannot_be_inside_the_project(self):
        with patch.object(tempfile, "gettempdir", return_value=str(self.root / "panel")):
            self.error("PROJECT_BOUNDARY", self.exporter.export, self.entry)
        self.assertFalse(self.cli.copies)

    def test_keyboard_interrupt_also_cleans_up(self):
        def stop(_):
            raise KeyboardInterrupt
        self.cli.invoke = stop
        with self.assertRaises(KeyboardInterrupt):
            self.exporter.export(self.entry)
        self.assert_clean()

    def test_retries_failed_close_and_reports_persistent_failure(self):
        self.cli.close_errors = 1
        self.assertEqual(self.exporter.export(self.entry), NETLIST)
        self.assert_clean()
        self.cli.close_errors = 2
        self.error("EDA_CLEANUP", self.exporter.export, self.entry)
        self.assertFalse(self.cli.copies[-1].parent.parent.exists())

    def test_source_modified_by_another_editor(self):
        def modify(_):
            self.page.write_bytes(b"new source")
            return payload()
        self.cli.invoke = modify
        self.error("PROJECT_CHANGED", self.exporter.export, self.entry)
        self.assertEqual(self.page.read_bytes(), b"new source")
        self.assert_clean()

    def test_reject_bad_envelope_and_api_failures_and_clean_up(self):
        cases = [({"exported": False, "reason": r}, code) for r, code in (
            ("mode", "EDA_MODE"), ("focus", "EDA_FOCUS"), ("ready", "EDA_READY"),
            ("project", "EDA_READY"), ("missing", "EDA_READY"),
            ("page", "EDA_READY"), ("activate", "EDA_READY"),
            ("schematic", "EDA_SCHEMATIC"), ("size", "ENET_SIZE"), (SECRET, "EDA_EXPORT"))]
        cases += [(None, "EDA_PROTOCOL"), ({}, "EDA_EXPORT"), ({"exported": 1}, "EDA_EXPORT")]
        for result, code in cases:
            with self.subTest(code=code):
                self.cli.invoke = lambda _: result
                self.error(code, self.exporter.export, self.entry)
                self.assert_clean()

    def test_reject_invalid_files(self):
        for content in (b"", b"[]", b"\xff", b"not json", b'{"version":"1.0.0","components":{}}',
                        b'{"version":"2.0.0","components":[]}', b'{"version":"2.0.0","components":{},"n":NaN}',
                        b'{"version":"2.0.0","components":{},"components":{}}'):
            self.error("ENET_FORMAT", exporter._netlist, payload(content))
        for override in ({"size": True}, {"size": len(NETLIST) + 1}, {"base64": SECRET},
                         {"base64": "****", "size": 3}, {"size": exporter._MAX_NETLIST + 1}):
            self.error("ENET_FORMAT", exporter._netlist, {**payload(), **override})

    def test_client_exit_timeout_or_invalid_json_redacted(self):
        invalid = subprocess.CompletedProcess([], 0, SECRET.encode())
        failed = subprocess.CompletedProcess([], 2, SECRET.encode())
        other = subprocess.CompletedProcess([], 0, b'{"ok":true,"ok":true,"value":{}}')
        expired = json.dumps({"ok": False, "error": {"code": "REQUEST_TIMEOUT", "message": SECRET}}).encode()
        for result, code in ((invalid, "EDA_PROTOCOL"), (other, "EDA_PROTOCOL"), (failed, "EDA_COMMAND"),
                             (subprocess.CompletedProcess([], 0, expired), "EDA_TIMEOUT"),
                             (subprocess.CompletedProcess([], 1, expired), "EDA_TIMEOUT"),
                             (OSError(SECRET), "EDA_START"), (subprocess.TimeoutExpired(SECRET, 90), "EDA_TIMEOUT")):
            def broken(command, **kwargs):
                if command[1] != "invoke":
                    return self.cli(command, **kwargs)
                if isinstance(result, Exception):
                    raise result
                return result
            with patch.object(exporter.subprocess, "run", broken):
                self.error(code, self.exporter.export, self.entry)
                self.assert_clean()

    def test_invalid_configuration_or_header_never_reaches_open(self):
        for timeout in (-1, 0, float("nan"), float("inf"), 86401):
            self.error("EDA_START", EdaExporter("test", timeout).identity)
        for header in (b"", b"Another program", f"JLCEDA Pro {VERSION} {SECRET}".encode()):
            with patch.object(exporter.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, header)):
                self.error("EDA_PROTOCOL", self.exporter.identity)
        self.assertFalse(self.cli.copies)
