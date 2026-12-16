"""Load a local manifest and its read-only snapshots, with verified export reuse."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .exporter import EdaExporter, ExportError, project_digest
from .graph import Rules
from .model import Board, InputError, parse_enet, read_json, ref, require, text


_MANIFEST = 4 * 1024 * 1024
_NETLIST = 64 * 1024 * 1024
_FIELDS = {"schema", "title", "source", "target", "identity", "empty_net",
           "bridges", "snapshots", "replay"}
_DEVICE = re.compile(r"(CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|CLOCK\$|(?:COM|LPT)[0-9¹²³])", re.I)
_PATH_ERROR = "请使用本地路径，避免上级目录、网络地址、保留设备名和特殊路径。"
_IO_ERROR = "无法读取本地输入。请检查文件类型和访问权限。"
_LINK_ERROR = "请使用本地普通文件和目录，移除路径上的链接或重解析点。"
_OVERLAP = "输出不能覆盖清单、网表或写入源工程目录。请改选独立目录。"


def _local(path: Path) -> Path:
    """Keep lexical components so links can be rejected before opening anything."""
    path = Path(path)
    require(not str(path).replace("\\", "/").startswith("//")
            and (not path.anchor or path.is_absolute()), "bad_path", _PATH_ERROR)
    result = path.absolute()
    require(not result.anchor.replace("\\", "/").startswith("//"), "bad_path", _PATH_ERROR)
    for part in result.parts[1:]:
        require(part and part[-1] not in " ."
                and not any(c in '<>:"|?*\\' or ord(c) < 32 for c in part)
                and not _DEVICE.fullmatch(part.partition(".")[0].rstrip()),
                "bad_path", _PATH_ERROR)
    if os.name == "nt":
        import ctypes
        # Reject mapped network drives as well as explicit UNC addresses.
        require(ctypes.windll.kernel32.GetDriveTypeW(result.anchor) != 4, "bad_path", _PATH_ERROR)
    return result


def _chain(path: Path) -> dict[Path, os.stat_result]:
    """Inspect each existing ancestor, from the drive root toward the leaf."""
    result = {}
    for entry in (*reversed(path.parents), path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            break
        except OSError:
            raise InputError("input_io", _IO_ERROR) from None
        require(not stat.S_ISLNK(info.st_mode)
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "path_link", _LINK_ERROR)
        require(stat.S_ISDIR(info.st_mode) or (entry == path and stat.S_ISREG(info.st_mode)),
                "input_type", _IO_ERROR)
        result[entry] = info
    return result


def _stamp(info: os.stat_result | None) -> tuple:
    if info is None:
        return ()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _read_file(path: Path, limit: int) -> bytes:
    info = _chain(path).get(path)
    require(info, "missing_input", "没有找到指定文件。请核对快照是否完整。")
    require(stat.S_ISREG(info.st_mode), "input_type", _IO_ERROR)
    require(0 < info.st_size <= limit, "input_size", "文件为空或超出大小限制。")
    changed = "读取期间文件发生变化。请先保存并暂停编辑。"
    with path.open("rb") as handle:
        require(_stamp(os.fstat(handle.fileno())) == _stamp(info), "input_changed", changed)
        raw = handle.read(info.st_size + 1)
        require(len(raw) == info.st_size and _stamp(os.fstat(handle.fileno())) == _stamp(info),
                "input_changed", changed)
    require(_stamp(_chain(path).get(path)) == _stamp(info), "input_changed", changed)
    return raw


@dataclass(frozen=True)
class Snapshot:
    id: str
    note: str
    kind: str
    path: Path
    aliases: dict[str, str]


@dataclass(frozen=True)
class Manifest:
    path: Path
    title: str
    rules: Rules
    snapshots: tuple[Snapshot, ...]
    replay: tuple[str, str] | None

    def validate_output(self, out: Path) -> None:
        """Check either an output folder or the exact file about to be written."""
        try:
            dest = _local(out)
            chain = _chain(dest)
            if dest in chain and stat.S_ISREG(chain[dest].st_mode):
                require(chain[dest].st_nlink == 1, "output_link", _LINK_ERROR)
            reserved = {self.path}
            reserved.update(s.path.parent if s.kind == "project" else s.path
                            for s in self.snapshots)
            for item in reserved:
                require(not dest.is_relative_to(item), "output_overlap", _OVERLAP)
                # Different spellings of an existing directory can name the same
                # location, e.g. Windows short paths or a case-insensitive volume.
                source = _chain(item).get(item)
                if source and source.st_ino:
                    require(not any(os.path.samestat(source, p) for p in chain.values()),
                            "output_overlap", _OVERLAP)
        except InputError:
            raise
        except (OSError, TypeError, ValueError):
            raise InputError("output_path", _PATH_ERROR) from None


def _snapshot(root: Path, row: dict) -> Snapshot:
    require(isinstance(row, dict) and set(row) <= {"id", "note", "aliases", "enet", "project"}
            and ("enet" in row) != ("project" in row), "bad_snapshot",
            "每条快照必须指定 enet 或 project 中的一种。请检查未知字段和拼写。")
    key = text(row.get("id"), 120)
    require(key, "bad_id", "快照编号不能为空。")
    kind = "enet" if "enet" in row else "project"
    rel = text(row[kind], 4096).replace("\\", "/")
    require(rel and not rel.startswith("/") and ":" not in rel and ".." not in rel.split("/")
            and not rel.endswith(("/", "/.")), "bad_path", _PATH_ERROR)
    path = _local(root / rel)
    require(path.is_relative_to(root) and path.suffix.lower() == (".enet" if kind == "enet" else ".eprj3"),
            "bad_path", "请使用相对于清单目录的 .enet 或 .eprj3 路径。")
    aliases = row.get("aliases", {})
    require(isinstance(aliases, dict), "bad_alias", "位号映射必须是对象。")
    for names in (aliases.keys(), aliases.values()):
        require(len({ref(name).casefold() for name in names}) == len(aliases),
                "bad_alias", "位号映射须一一对应，不能仅以大小写区分。")
    return Snapshot(key, text(row.get("note", ""), 1024), kind, path, aliases)


def load_manifest(path: Path) -> Manifest:
    try:
        path = _local(path)
        doc = read_json(_read_file(path, _MANIFEST), _MANIFEST)
        require(doc.get("schema") == "pintrace/1" and set(doc) <= _FIELDS,
                "bad_manifest", "清单版本应为 pintrace/1。请检查未知字段和拼写。")
        title = text(doc.get("title", "原理图改版连通性复核"))
        require(title, "bad_title", "标题不能为空。")
        rules = Rules.load(doc)
        rows = doc.get("snapshots")
        require(isinstance(rows, list) and rows, "no_snapshots", "清单至少需要一个快照。")
        snapshots = tuple(_snapshot(path.parent, row) for row in rows)
        order = {s.id: i for i, s in enumerate(snapshots)}
        require(len(order) == len(rows), "duplicate_id", "快照编号不能重复。")
        replay = None
        if "replay" in doc:
            interval = doc["replay"]
            require(isinstance(interval, dict) and set(interval) == {"from", "to"},
                    "bad_replay", "请给出重放起点 from 和终点 to。")
            first, last = text(interval["from"], 120), text(interval["to"], 120)
            require(first in order and last in order and order[first] < order[last],
                    "bad_replay", "重放必须按清单顺序选择两个不同的已有快照。")
            replay = first, last
        return Manifest(path, title, rules, snapshots, replay)
    except InputError:
        raise
    except (OSError, ValueError, TypeError):
        raise InputError("manifest_io", _IO_ERROR) from None


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(record: dict) -> bytes:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _atomic(path: Path, raw: bytes) -> None:
    """Write beside the destination so replace stays on the same volume."""
    _chain(path.parent)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    old = _chain(path).get(path)
    require(not old or (stat.S_ISREG(old.st_mode) and old.st_nlink == 1), "cache_link", _LINK_ERROR)
    fd, tmp = tempfile.mkstemp(prefix="pt-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@dataclass(frozen=True)
class _Entry:
    netlist: Path
    metadata: Path
    record: dict

    @classmethod
    def for_export(cls, cache: Path, source: str, exporter: str, rules: Rules, aliases: dict) -> _Entry:
        record = dict(schema="pintrace-cache/1", tool=__version__, source_sha256=source,
                      exporter=exporter, rules=rules.spec(), aliases=aliases)
        key = _hash(_json(record))
        return cls(cache / f"{key}.enet", cache / f"{key}.json", record)

    def load(self) -> Board | None:
        try:
            raw = _read_file(self.netlist, _NETLIST)
            expected = _json(dict(self.record, enet_sha256=_hash(raw)))
            if _read_file(self.metadata, len(expected)) == expected:
                return parse_enet(raw, self.record["aliases"])
        except InputError as exc:
            if exc.code == "path_link":
                raise
        except OSError:
            pass
        return None

    def store(self, raw: bytes) -> None:
        # Either file may be observed alone after interruption. load always
        # verifies the complete pair and parses the actual bytes again.
        _atomic(self.netlist, raw)
        _atomic(self.metadata, _json(dict(self.record, enet_sha256=_hash(raw))))


@dataclass(frozen=True)
class Reading:
    board: Board | None
    code: str
    reason: str
    fingerprint: str
    cache: str
    exports: int
    elapsed_ms: float


class Reader:
    def __init__(self, manifest: Manifest, *, exporter: EdaExporter | None = None,
                 cache: Path | None = None):
        self.manifest = manifest
        self._by_id = {s.id: s for s in manifest.snapshots}
        self.exporter = exporter
        self.cache = None
        if cache is not None:
            manifest.validate_output(cache)
            self.cache = _local(cache)
            require(not any(p.is_relative_to(self.cache)
                            for p in (manifest.path, *(s.path for s in manifest.snapshots))),
                    "cache_overlap", "请使用不含清单和输入文件的独立缓存目录。")
            info = _chain(self.cache).get(self.cache)
            require(not info or stat.S_ISDIR(info.st_mode), "cache_type", "缓存必须是目录。")

    def read(self, snapshot: Snapshot) -> Reading:
        start = time.perf_counter_ns()
        mode, exports, fingerprint = "none", 0, ""
        board, code, reason = None, "loaded", "已读取有效网表。"
        try:
            require(self._by_id.get(snapshot.id) == snapshot, "foreign_snapshot",
                    "当前清单没有这个快照。")
            if snapshot.kind == "enet":
                raw = _read_file(snapshot.path, _NETLIST)
                fingerprint = _hash(raw)
                board = parse_enet(raw, snapshot.aliases)
            else:
                mode = "off" if self.cache is None else "none"
                require(snapshot.path in _chain(snapshot.path), "missing_input",
                        "没有找到工程入口。请提供含原理图的完整快照。")
                require(self.exporter is not None, "eda_unavailable",
                        "未指定嘉立创 EDA 专业版客户端。可指定客户端或改用已导出的网表。")
                fingerprint = project_digest(snapshot.path)
                adapter = text(self.exporter.identity(), 1024)
                require(adapter, "eda_identity", "无法确认客户端和导出器版本。")
                entry = None
                if self.cache is not None:
                    entry = _Entry.for_export(self.cache, fingerprint, adapter,
                                              self.manifest.rules, snapshot.aliases)
                    board = entry.load()
                    if board is None:
                        mode = "miss"
                if board is None:
                    exports = 1
                    raw = self.exporter.export(snapshot.path)
                    board = parse_enet(raw, snapshot.aliases)
                require(project_digest(snapshot.path) == fingerprint, "PROJECT_CHANGED",
                        "读取期间源工程发生变化，已丢弃结果。请暂停编辑后重试。")
                if entry and not exports:
                    mode = "hit"
                elif entry:
                    try:
                        entry.store(raw)
                    except OSError:
                        mode = "off"
                        code, reason = "cache_write", "已读取有效网表，但未能写入缓存。"
        except (InputError, ExportError) as exc:
            board, code, reason = None, exc.code, exc.message
        except (OSError, ValueError, TypeError, RuntimeError):
            board, code, reason = None, "input_io", _IO_ERROR
        elapsed = round((time.perf_counter_ns() - start) / 1_000_000, 3)
        return Reading(board, code, reason, fingerprint, mode, exports, elapsed)
