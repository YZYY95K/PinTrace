"""Create a new PinTrace fixture via the public JLCEDA Pro CLI, then reopen a full copy."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1] / ".work" / "fixture-lab"
PREVIEW = b"\x89PNG\r\n\x1a\n"


# Each plan is applied to its own intact clone of B11, preserving surviving parts.
# The bit order in B** is JP1 then JP2. R4 is on the unrelated J3 circuit.
def plan(remove, move=None, left="SRC", right="DST"):
    return {"remove": remove.split(), "move": move or {}, "left": left, "right": right}


PLANS = {
    "A01": plan("JP2"),
    "A02": plan("JP2", {"JP1": 430}),
    "A03": plan("JP2", {"JP1": 430}, "SOURCE_A"),
    "A04": plan("JP2 R4", {"JP1": 430}, "SOURCE_A"),
    "A05": plan("JP2 R4", {"JP1": 430, "R3": 510}, "SOURCE_A", "SINK_B"),
    "A06": plan("JP1 JP2 R4", {"R3": 510}, "SOURCE_A", "SINK_B"),
    "A07": plan("JP1 JP2 R4", {"R3": 510, "J2": 690}, "INPUT", "SINK_B"),
    "A08": plan("JP1 JP2 R4", {"R3": 510, "J2": 690, "R1": 390}, "INPUT", "SINK_B"),
    "B10": plan("JP2"),
    "B01": plan("JP1"),
    "B00": plan("JP1 JP2 R4"),
    "B00_control": plan("JP1 JP2"),
}


class FixtureError(Exception):
    """Only controlled messages go to the terminal."""


def require(value, message):
    if not value:
        raise FixtureError(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 含重复键。")
    return obj


def request(cli, *args):
    result = subprocess.run(
        [str(cli), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=160, check=False, shell=False,
    )
    try:
        reply = json.loads(result.stdout, object_pairs_hook=unique)
    except ValueError:
        raise FixtureError("CLI 未返回有效 JSON。") from None
    if result.returncode or reply.get("ok") is not True:
        # Only our own fixed step names are safe to display.
        step = reply.get("error", {}).get("message")
        if isinstance(step, str) and re.fullmatch("[a-z-]{1,32}", step) and (
            '"' + step + '"' in (HERE / "draw.js").read_text("utf-8")
        ):
            raise FixtureError("客户端检查失败，步骤 " + step)
        raise FixtureError("CLI 执行失败，命令 " + args[0])
    value = reply.get("value")
    require(isinstance(value, dict), "CLI 返回值异常。")
    return value


def mode(cli, seed):
    current = request(cli, "mode", "query").get("mode")
    require(current in {"OFFLINE", "HALF_OFFLINE"}, "当前不在本地模式，未改动客户端。")
    require(not seed or current == "HALF_OFFLINE", "初建模板需在半离线模式下读取标准器件库。")


def editor(cli, name, action, entry=None, plan=None):
    """Use the session returned by our own open call. No session listing or global changes."""
    seed = action == "seed"
    require(seed == (entry is None), "工程入口不符合所选步骤。")
    mode(cli, seed)
    opened = request(cli, "open", "--headless", *([] if seed else ["--path", str(entry)]))
    sid = opened.get("sessionId")
    require(opened.get("headless") is True and isinstance(sid, str) and
            re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", sid), "无法确认刚创建的隐藏会话。")
    try:
        path = opened.get("path")
        require((not path if seed else isinstance(path, str) and Path(path) == entry),
                "打开的工程路径不匹配。")
        mode(cli, seed)
        return request(
            cli, "invoke", "--session", sid, "--timeout", "145000",
            "--code-file", str(HERE / "draw.js"),
            "--args", json.dumps({"name": name, "action": action, "plan": plan}),
        )
    finally:
        closed = request(cli, "session", "close", "--session", sid, "--destroy")
        require(closed.get("sessionId") == sid and closed.get("status") == "closed" and
                closed.get("headless") is True, "无法确认本次创建的隐藏会话已关闭。")


def checked_copy(entry, destination):
    """Keep .eprj3, sch/, pcb/, panel/ and companion files together."""
    source = entry.parent
    require(entry.is_file() and list(source.glob("*.eprj3")) == [entry] and
            len(list((source / "sch").rglob("*.esch2"))) == 1, "工程目录缺失或不完整。")
    for item in (source, *source.rglob("*")):
        require(not item.is_symlink() and not getattr(item, "is_junction", lambda: False)(),
                "工程中含重定向目录或链接。")
    copied = shutil.copytree(source, destination / source.name)
    return copied / entry.name


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8", newline="\n")


def record(folder, label, value):
    require(value["strict"] is True and value["drc"] is True and value["issues"] == 0,
            "原理图检查未通过。")
    enet = base64.b64decode(value["enet"], validate=True)
    png = base64.b64decode(value["png"], validate=True)
    require(len(enet) == value["bytes"] and len(png) == value["pngBytes"] and
            png.startswith(PREVIEW), "导出数据长度或 PNG 标志异常。")
    doc = json.loads(enet, object_pairs_hook=unique)
    require(doc["version"] == "2.0.0" and doc["components"], "未取得 JLCEDA 2.0.0 网表。")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (label + ".enet")).write_bytes(enet)
    (folder / (label + ".png")).write_bytes(png)
    meta = {key: value[key] for key in ("drc", "strict", "issues", "positions", "bytes", "pngBytes")}
    meta["sha256"] = hashlib.sha256(enet).hexdigest()
    meta["pngSha256"] = hashlib.sha256(png).hexdigest()
    dump(folder / (label + ".json"), meta)
    return doc


def compare(first, second, label):
    # A cloned folder can have a new top-level projectId.
    def without_project(doc):
        return {k: v for k, v in doc.items() if k != "projectId"}

    if without_project(first) == without_project(second):
        return
    # 4.1.128 can leave all IDs empty on the initial, same-invocation seed export.
    # Accept precisely this transition, checking every other property by designator.
    require(label == "B11" and all(part["props"]["Unique ID"] == ""
                                  for part in first["components"].values()),
            "重开后的网表有工程标识以外的差异。")
    require(all(uid and uid == part["props"]["Unique ID"]
                for uid, part in second["components"].items()), "重开后器件编号仍不完整。")

    def by_reference(doc):
        rows = {}
        for part in doc["components"].values():
            props = dict(part["props"])
            props.pop("Unique ID")
            ref = props["Designator"]
            require(ref and ref not in rows, "模板中的位号不唯一。")
            rows[ref] = {**part, "props": props}
        return {**without_project(doc), "components": rows}

    require(by_reference(first) == by_reference(second), "重开后存在器件编号以外的差异。")
    print("B11 首份网表的器件编号为空，重开后已补齐。按位号核对其余全部属性一致。", flush=True)


def verify_copy(cli, run, entry, label):
    clone = checked_copy(entry, run / "verify" / label / secrets.token_hex(3))
    first = json.loads((run / "before" / (label + ".enet")).read_bytes(), object_pairs_hook=unique)
    result = editor(cli, entry.stem, "verify", clone)
    second = record(run / "raw", label, result)
    compare(first, second, label)
    return second


def series(cli, run, template):
    """Only edit newly copied B11 projects. Resume skips verified records."""
    for label, spec in PLANS.items():
        project = run / "projects" / label / template.parent.name / template.name
        ready = run / "raw" / (label + ".ok")
        if ready.is_file() and project.is_file():
            print(label + " 已有重开记录。", flush=True)
            continue
        if not project.exists():
            clone = checked_copy(template, run / "edits" / label / secrets.token_hex(3))
            result = editor(cli, template.stem, "revise", clone, spec)
            record(run / "before", label, result)
            project = checked_copy(clone, run / "projects" / label)
        second = verify_copy(cli, run, project, label)
        remaining = 9 - len(spec["remove"])
        require(len(second["components"]) == remaining, "变更后元件数量不符。")
        ready.write_text("ok\n", encoding="ascii")
        print(f"{label} 已从副本重开，{remaining} 个器件，普通与严格 DRC 均通过。", flush=True)


def build(cli, projects, resume, include_series):
    require(cli.is_file() and projects.is_dir(), "请检查客户端和本地工程库目录。")
    require(resume is None or re.fullmatch("run-[a-f0-9]{12}", resume), "无效的本地记录目录名。")
    nonce = secrets.token_hex(6) if resume is None else resume[4:]
    name = "pintrace-lab-" + nonce
    run = LAB / ("run-" + nonce)
    home = projects / name
    print("本地记录位于 .work/fixture-lab/" + run.name, flush=True)
    if resume is None:
        require(not home.exists(), "新工程名已被占用。")
        run.mkdir(parents=True)
        record(run / "before", "B11", editor(cli, name, "seed"))
        entry = checked_copy(home / (name + ".eprj3"), run / "projects" / "B11")
    else:
        entry = run / "projects" / "B11" / name / (name + ".eprj3")
        require(entry.is_file() and (run / "before" / "B11.enet").is_file(),
                "缺少已成功保存的 B11 模板。")
    second = verify_copy(cli, run, entry, "B11")
    require(len(second["components"]) == 9, "模板元件数量异常。")
    print("B11 已保存并从完整副本重开，9 个器件，普通与严格 DRC 均通过。", flush=True)
    if include_series:
        series(cli, run, entry)


def main():
    parser = argparse.ArgumentParser(description="用嘉立创 EDA 专业版新建独立的 PinTrace 本地演示工程。")
    parser.add_argument("--cli", type=Path,
                        default=Path(os.getenv("LOCALAPPDATA", "")) / "Programs/lceda-pro/lceda-pro.exe")
    parser.add_argument("--projects", type=Path, default=Path.home() / "Documents/LCEDA-Pro/projects",
                        help="客户端当前使用的本地工程库目录，仅用于定位本次新建工程")
    parser.add_argument("--resume", metavar="run-xxxxxxxxxxxx",
                        help="从已成功保存的模板继续，只重开独立副本")
    parser.add_argument("--series", action="store_true", help="在完整副本上逐个制作并重开 A、B 的全部版本")
    args = parser.parse_args()
    build(args.cli.absolute(), args.projects.absolute(), args.resume, args.series)


if __name__ == "__main__":
    try:
        main()
    except FixtureError as error:
        sys.exit(str(error))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired) as error:
        sys.exit("生成已停止，未输出客户端原文。错误类型 " + type(error).__name__)
