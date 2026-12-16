"""Read a complete local JLCEDA project through a disposable editor copy."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path


_MAX_ITEMS = 10_000
_MAX_SOURCE = 512 * 1024 * 1024
_MAX_NETLIST = 32 * 1024 * 1024
_PROTOCOL = "pintrace-enet/1"


class ExportError(Exception):
    """A public diagnostic. Never include the client's original output."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _boundary() -> ExportError:
    return ExportError("PROJECT_BOUNDARY", "请指定独立工程目录中唯一的 .eprj3 文件，并保留 sch 目录及图页。")


def _changed() -> ExportError:
    return ExportError("PROJECT_CHANGED", "导出期间源工程发生变化。请使用已保存并停止编辑的完整快照。")


def _checked_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ExportError("PROJECT_LINK", "工程路径含符号链接或重解析点。请提供全部文件位于本地的独立目录。")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise _boundary()
    return info


def _manifest(project: Path) -> dict[Path, os.stat_result]:
    """Check the boundary and size before reading or copying any file contents."""
    root = project.parent
    location = Path(os.path.abspath(root))
    if (project.suffix.lower() != ".eprj3" or location == location.parent or location == Path.home()
            or root.drive.startswith("\\\\") or root.name == ".."):
        raise _boundary()
    for ancestor in reversed(project.parents):
        _checked_stat(ancestor)
    if not stat.S_ISREG(_checked_stat(project).st_mode):
        raise _boundary()

    pending = [root]
    items = {}
    total = 0
    has_page = False
    while pending:
        folder = pending.pop()
        if not stat.S_ISDIR(_checked_stat(folder).st_mode):
            raise _changed()
        with os.scandir(folder) as entries:
            for child in entries:
                file = Path(child.path)
                rel = file.relative_to(root)
                info = _checked_stat(file)
                if file.name.casefold() in {".git", ".hg", ".svn", "node_modules", ".venv"}:
                    raise _boundary()
                if file.suffix.lower() in {".eprj", ".eprj2", ".eprj3"} and file != project:
                    raise _boundary()
                if stat.S_ISDIR(info.st_mode):
                    pending.append(file)
                else:
                    total += info.st_size
                    if rel.parts[0].casefold() == "sch" and file.suffix.lower() == ".esch2":
                        has_page = True
                if len(items) >= _MAX_ITEMS or total > _MAX_SOURCE:
                    raise ExportError("PROJECT_TOO_LARGE", "工程超过 10,000 项或 512 MiB。请检查快照目录范围。")
                items[rel] = info
        if folder == root and not any(p.name.casefold() == "sch" for p in pending):
            raise _boundary()
    if not has_page or project.relative_to(root) not in items:
        raise _boundary()
    return items


def _stamp(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns


def _snapshot(project: Path, destination: Path | None = None) -> str:
    """Use the exact same traversal for the cache key and the editor's copy."""
    try:
        project = Path(project).absolute()
        manifest = _manifest(project)
        digest = hashlib.sha256(b"pintrace-project-v1\0")
        if destination:
            destination.mkdir()
        for rel in sorted(manifest, key=lambda p: p.as_posix()):
            info = manifest[rel]
            folder = stat.S_ISDIR(info.st_mode)
            name = rel.as_posix().encode("utf-8")
            digest.update((b"D" if folder else b"F") + len(name).to_bytes(4, "big") + name)
            source = project.parent / rel
            if _stamp(_checked_stat(source)) != _stamp(info):
                raise _changed()
            if folder:
                if destination:
                    (destination / rel).mkdir()
                continue
            digest.update(info.st_size.to_bytes(8, "big"))
            target = (destination / rel).open("xb") if destination else nullcontext()
            with target as output, source.open("rb") as data:
                if _stamp(os.fstat(data.fileno())) != _stamp(info):
                    raise _changed()
                remaining = info.st_size
                while remaining:
                    block = data.read(min(1024 * 1024, remaining))
                    if not block:
                        raise _changed()
                    remaining -= len(block)
                    digest.update(block)
                    if output:
                        output.write(block)
                if data.read(1) or _stamp(os.fstat(data.fileno())) != _stamp(info):
                    raise _changed()
        after = _manifest(project)
        if after.keys() != manifest.keys() or any(_stamp(after[p]) != _stamp(v) for p, v in manifest.items()):
            raise _changed()
        return digest.hexdigest()
    except (OSError, ValueError, RuntimeError, TypeError):
        raise ExportError("PROJECT_IO", "无法读取工程或建立完整副本。请检查入口、读取权限和临时空间。") from None


def project_digest(project: Path) -> str:
    """SHA-256 over relative paths, directory entries and all file bytes."""
    return _snapshot(project)


# A fixed async function body, piped to the official CLI. No source from a
# project, user argument or neighbouring script is ever evaluated as code.
_EXPORT_JS = r"""
const { maxBytes, waitMs } = __CLI__.args;
const env = eda.sys_Environment;
const local = () => env.isClient() === true && env.isJLCEDAProEdition() === true &&
    env.isOnlineMode() === false && (env.isOfflineMode() === true || env.isHalfOfflineMode() === true);
const fail = reason => ({ exported: false, reason });
try {
    if (!local()) return fail("mode");
    const initial = await eda.dmt_Project.getCurrentProjectInfo();
    // The hidden editor may exist before its project tree is attached.
    let project;
    for (let attempt = 0; attempt < 2; attempt++) {
        if (!local()) return fail("mode");
        const ready = await eda.dmt_Project.waitForReady(undefined, waitMs);
        const active = await eda.dmt_Project.getCurrentProjectInfo();
        if (initial?.uuid && active?.uuid !== initial.uuid) return fail("focus");
        if (ready === true && active?.uuid) {
            project = active;
            break;
        }
    }
    if (!project && initial?.uuid) return fail("project");
    if (!project?.uuid) return fail("missing");
    const sheets = await eda.dmt_Schematic.getAllSchematicsInfo();
    if (!Array.isArray(sheets) || sheets.length !== 1) return fail("schematic");
    const sheet = sheets[0];
    if (!sheet?.uuid || sheet.parentProjectUuid !== project.uuid || sheet.itemType !== "Schematic" ||
        !Array.isArray(sheet.page) || !sheet.page.length) return fail("schematic");
    const editor = eda.dmt_EditorControl;
    let tab, pageId;
    const same = async () => {
        const current = await eda.dmt_Project.getCurrentProjectInfo();
        const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
        return local() && current?.uuid === project.uuid && doc?.parentProjectUuid === project.uuid &&
            doc.documentType === 1 && doc.uuid === pageId && doc.tabId === tab;
    };
    for (const page of sheet.page) {
        if (!page?.uuid || page.parentSchematicUuid !== sheet.uuid) return fail("schematic");
        pageId = page.uuid;
        tab = await editor.openDocument(pageId);
        if (!tab || await editor.waitForDocumentReady(tab, waitMs) !== true) return fail("page");
        if (await editor.activateDocument(tab) !== true) return fail("activate");
        if (!await same()) return fail("focus");
    }
    const state = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: waitMs });
    if (state?.ok !== true) return fail("ready");
    if (!await same()) return fail("focus");
    const file = await eda.sch_ManufactureData.getNetlistFile('snapshot', 'JLCEDA');
    if (!await same()) return fail("focus");
    if (!file || !Number.isSafeInteger(file.size) || file.size < 1 || file.size > maxBytes)
        return fail("size");
    // Encode complete triples in each chunk, preserving UTF-8 and any initial BOM.
    const data = new Uint8Array(await file.arrayBuffer());
    const pieces = [];
    const step = 3 * 4096;
    for (let pos = 0; pos < data.length; pos += step)
        pieces.push(btoa(String.fromCharCode(...data.subarray(pos, pos + step))));
    return { exported: true, size: file.size, base64: pieces.join("") };
} catch {
    return fail("api");
}
"""


def _unique_object(pairs: list) -> dict:
    value = dict(pairs)
    if len(pairs) != len(value):
        raise ValueError
    return value


def _reject_nonfinite(_: str) -> None:
    raise ValueError


def _netlist(value: dict) -> bytes:
    if value.get("exported") is not True:
        errors = {
            "mode": ("EDA_MODE", "仅支持本地全离线或半离线的嘉立创 EDA 专业版。"),
            "project": ("EDA_READY", "工程尚未就绪。请确认入口文件有效。"),
            "missing": ("EDA_READY", "隐藏编辑器未加载工程。请检查临时目录和工程入口。"),
            "page": ("EDA_READY", "图页尚未就绪。请确认快照完整。"),
            "activate": ("EDA_READY", "无法激活原理图图页。"),
            "ready": ("EDA_READY", "工程、图页或画布未就绪。请检查工程完整性或稍后重试。"),
            "focus": ("EDA_FOCUS", "导出期间活动工程或图页不一致，已丢弃结果。"),
            "schematic": ("EDA_SCHEMATIC", "需要一份可明确定位且至少含一张图页的原理图。"),
            "size": ("ENET_SIZE", "未取得网表，或网表超过 32 MiB。"),
        }
        reason = value.get("reason")
        if isinstance(reason, str) and reason in errors:
            raise ExportError(*errors[reason])
        raise ExportError("EDA_EXPORT", "客户端未能导出网表。请检查原理图和客户端 API。")
    try:
        size = value.get("size")
        raw = value.get("base64")
        if (type(size) is not int or not 0 < size <= _MAX_NETLIST
                or not isinstance(raw, str) or len(raw) != 4 * ((size + 2) // 3)):
            raise ValueError
        data = base64.b64decode(raw, validate=True)
        if len(data) != size:
            raise ValueError
        doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_object,
                         parse_constant=_reject_nonfinite)
        if (not isinstance(doc, dict) or doc.get("version") != "2.0.0"
                or not isinstance(doc.get("components"), dict)):
            raise ValueError
        return data
    except (ValueError, RecursionError):
        raise ExportError("ENET_FORMAT", "导出数据不完整或不符合 JLCEDA 网表 2.0.0 格式。") from None


def _protocol_error() -> ExportError:
    return ExportError("EDA_PROTOCOL", "无法确认客户端返回值。请核对专业版 CLI 版本与桥接状态。")


def _timeout() -> ExportError:
    return ExportError("EDA_TIMEOUT", "客户端命令超时。请检查客户端状态。")


def _is_timeout(response) -> bool:
    return (isinstance(response, dict) and response.get("ok") is False
            and isinstance(response.get("error"), dict)
            and response["error"].get("code") == "REQUEST_TIMEOUT")


def _session_id(value: dict) -> str:
    sid = value.get("sessionId")
    if isinstance(sid, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", sid):
        return sid
    if type(sid) is int and sid > 0:
        return str(sid)
    raise _protocol_error()


def _is_copy(info: dict, project: Path) -> bool:
    path = info.get("path")
    return (info.get("headless") is True and info.get("origin", "cli") == "cli"
            and isinstance(path, str) and Path(path) == project)


class EdaExporter:
    """Lazy local JLCEDA Pro adapter using only the public CLI."""

    def __init__(self, executable: str | Path, timeout: float = 90):
        self.executable = executable
        self.timeout = timeout
        self._identity: str | None = None

    def _run(self, *args: str, script: str = "") -> bytes:
        try:
            if not math.isfinite(self.timeout) or not 0 < self.timeout <= 86_400:
                raise ValueError
            result = subprocess.run(
                [os.fspath(self.executable), *args], input=script.encode("utf-8"),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=self.timeout,
                shell=False, check=False,
            )
        except subprocess.TimeoutExpired:
            raise _timeout() from None
        except (OSError, ValueError, TypeError, OverflowError):
            raise ExportError("EDA_START", "无法运行客户端命令。请核对专业版程序路径和超时设置。") from None
        if result.returncode:
            try:
                if _is_timeout(json.loads(result.stdout)):
                    raise _timeout()
            except (ValueError, RecursionError):
                pass
            raise ExportError("EDA_COMMAND", "客户端命令失败。请检查专业版运行状态及 CLI 支持。")
        return result.stdout

    def _request(self, *args: str, script: str = ""):
        try:
            response = json.loads(self._run(*args, script=script), object_pairs_hook=_unique_object,
                                  parse_constant=_reject_nonfinite)
        except (ValueError, RecursionError):
            raise _protocol_error() from None
        if _is_timeout(response):
            raise _timeout()
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise _protocol_error()
        value = response.get("value")
        if args[:2] == ("session", "list"):
            if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
                raise _protocol_error()
        elif args[:2] != ("session", "close") and not isinstance(value, dict):
            raise _protocol_error()
        return value

    def identity(self) -> str:
        """Return a cache identity with no local path or endpoint."""
        if self._identity is None:
            header = self._run("--help").decode("utf-8-sig", errors="replace").strip().splitlines()
            version = re.fullmatch(r"JLCEDA Pro ([0-9]+\.[0-9]+\.[0-9]+(?:\.[a-fA-F0-9]{1,32})?)",
                                   header[0].strip() if header else "")
            if not version:
                raise _protocol_error()
            doctor = self._request("doctor")
            if doctor.get("connected") is not True:
                raise ExportError("EDA_CONNECT", "未连接到专业版客户端。请启动本地客户端后重试。")
            if doctor.get("versionMatch") is not True or doctor.get("bridgeVersion") != version[1]:
                raise ExportError("EDA_VERSION", "客户端与桥接版本不一致。请确认二者使用同一版本。")
            self._identity = f"JLCEDA-Pro/{version[1]} bridge/{version[1]} {_PROTOCOL} JLCEDA/2.0.0"
        return self._identity

    def _close(self, sid: str, project: Path) -> None:
        for _ in range(2):
            try:
                value = self._request("session", "close", "--session", sid, "--destroy")
                if (isinstance(value, dict) and value.get("status") == "closed"
                        and value.get("headless") is True and _session_id(value) == sid):
                    return
            except ExportError:
                pass
            # The close may already have succeeded. Recheck ownership before retrying.
            item = next((s for s in self._request("session", "list") if _session_id(s) == sid), None)
            if item is None or item.get("status") == "closed":
                return
            if item.get("origin") != "cli" or not _is_copy(item, project):
                raise _protocol_error()
        raise _protocol_error()

    @contextmanager
    def _session(self, project: Path):
        before = {_session_id(item) for item in self._request("session", "list")}
        sid = None
        try:
            opened = self._request("open", "--headless", "--path", str(project))
            new = _session_id(opened)
            if new in before or not _is_copy(opened, project):
                raise ExportError("EDA_SESSION", "无法核实新建的隐藏编辑器与工程副本是否对应。")
            sid = new
            yield sid
        finally:
            try:
                if sid is None:
                    # The CLI can time out after the bridge has created the editor.
                    candidates = [_session_id(s) for s in self._request("session", "list")
                                  if s.get("origin") == "cli" and _is_copy(s, project)
                                  and _session_id(s) not in before]
                    if len(candidates) > 1:
                        raise _protocol_error()
                    sid = candidates[0] if candidates else None
                if sid is not None:
                    self._close(sid, project)
            except ExportError:
                raise ExportError("EDA_CLEANUP", "无法确认隐藏编辑器已关闭。请检查客户端状态。") from None

    def _check_mode(self) -> None:
        if self._request("mode", "query").get("mode") not in ("OFFLINE", "HALF_OFFLINE"):
            raise ExportError("EDA_MODE", "仅支持全离线或半离线模式。未更改客户端设置。")

    def _read_copy(self, project: Path) -> bytes:
        self._check_mode()
        with self._session(project) as sid:
            self._check_mode()
            budget = max(1, int(self.timeout * 1000) - 1000)
            params = {"maxBytes": _MAX_NETLIST, "waitMs": min(15_000, budget)}
            # With a newly attached renderer, waitForReady can return false
            # immediately while no project is selected. Re-enter only this
            # pre-export state. No API that builds a netlist has run yet.
            for _ in range(4):
                value = self._request("invoke", "--session", sid, "--code-file", "-",
                                      "--args", json.dumps(params), "--timeout", str(budget),
                                      script=_EXPORT_JS)
                if value.get("exported") is not False or value.get("reason") != "missing":
                    break
            return _netlist(value)

    def export(self, project: Path) -> bytes:
        """Return original .enet bytes only if the source stayed unchanged."""
        try:
            project = Path(project).absolute()
            before = project_digest(project)
            self.identity()
            temp = Path(tempfile.gettempdir()).resolve()
            if temp.is_relative_to(project.parent.resolve()):
                raise _boundary()
            with tempfile.TemporaryDirectory(prefix="pintrace-", dir=temp) as scratch:
                copy = Path(scratch) / project.parent.name
                if _snapshot(project, copy) != before or project_digest(copy / project.name) != before:
                    raise _changed()
                try:
                    return self._read_copy(copy / project.name)
                finally:
                    if project_digest(project) != before:
                        raise _changed()
        except (OSError, ValueError, TypeError, RuntimeError):
            raise ExportError("PROJECT_TEMP", "无法建立或清理隔离副本。请检查本地临时目录。") from None
