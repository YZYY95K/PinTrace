"""Command-line frontend. No client is launched without --eda."""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from . import __version__
from .exporter import EdaExporter, ExportError
from .inputs import load_manifest
from .model import InputError, require
from .run import analyze, validate_destination, write_report


def parser():
    p = argparse.ArgumentParser(prog="pintrace", description="逐版复核嘉立创 EDA 原理图中的一对引脚。")
    p.add_argument("--version", action="version", version="PinTrace " + __version__)
    p.add_argument("manifest", type=Path, help="本地 UTF-8 JSON 快照清单")
    p.add_argument("-o", "--out", type=Path, default=Path("pintrace-out"),
                   help="写入 report.html 和 report.json，默认 pintrace-out")
    p.add_argument("--eda", type=Path, help="嘉立创 EDA 专业版客户端完整路径，仅工程输入需要")
    p.add_argument("--timeout", type=float, default=90, help="客户端单次命令超时秒数，默认 90")
    c = p.add_mutually_exclusive_group()
    c.add_argument("--cache", type=Path, help="工程导出缓存目录，默认为输出下的 .cache")
    c.add_argument("--no-cache", action="store_true", help="不读取或保存工程导出缓存")
    p.add_argument("--trials", type=int, default=512, help="重放不同组合的核验上限，默认 512")
    p.add_argument("--gate", action="store_true", help="在持续集成中将断连和证据不足作为非零退出码")
    p.add_argument("--quiet", action="store_true", help="仅在出现输入或运行错误时输出")
    return p


def exit_code(report):
    if (report["metrics"]["unknown"]
            or (report["replay"] and report["replay"]["state"] != "verified")):
        return 4
    return 3 if report["metrics"]["fail"] else 0


def describe(report):
    counts = report["metrics"]
    summary = report["summary"]
    status = {"pass": "连通", "fail": "断开", "unknown": "未知"}
    for row in report["snapshots"]:
        print(f'{row["id"]}　{status[row["state"]]}　{row["event"]}　{row["reason"]}')
    print(f'首次观察到断开　{summary["first_fail"] or "无"}　'
          f'首次相邻确认断开　{summary["first_break"] or "无"}　'
          f'确认恢复　{"、".join(summary["restored"]) or "无"}')
    if report["replay"]:
        r = report["replay"]
        print(f'组合重放　{r["state"]}　{r["reason"]}')
        titles = [g["title"] for g in r["groups"] if g["id"] in r["kept"]]
        if titles:
            print(("保留组" if r["state"] == "verified" else "候选组") + "　" + "、".join(titles))
    print(f'{counts["snapshots"]} 版　{counts["exports"]} 次导出　{counts["cache_hits"]} 次缓存命中'
          f'　分析用时 {counts["elapsed_ms"]:.3f} ms')
    print("已在输出目录生成 report.html 和 report.json。")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        validate_destination(manifest, args.out)
        require(math.isfinite(args.timeout) and 0 < args.timeout <= 86400,
                "bad_timeout", "超时秒数须大于 0 且不超过 86400。")
        client = None
        if args.eda:
            require(args.eda.is_absolute() and not args.eda.as_posix().startswith("//"),
                    "bad_client", "请指定本机已安装的专业版客户端完整路径。")
            client = EdaExporter(args.eda, timeout=args.timeout)
        cache = None
        if not args.no_cache and any(s.kind == "project" for s in manifest.snapshots):
            cache = args.cache or (args.out / ".cache")

        def progress(i, n, key):
            if not args.quiet:
                print(f"[{i}/{n}] 读取 {key}", file=sys.stderr, flush=True)

        result = analyze(manifest, exporter=client, cache=cache, trial_limit=args.trials,
                         progress=progress)
        write_report(manifest, result, args.out)
        if not args.quiet:
            describe(result)
        return exit_code(result) if args.gate else 0
    except (InputError, ExportError) as exc:
        print(f"PinTrace　{exc.code}　{exc.message}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError):
        print("PinTrace　io　请检查文件读写权限、输出路径和字符编码。", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("PinTrace　已中止。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
