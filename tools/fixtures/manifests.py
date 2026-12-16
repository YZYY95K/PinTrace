"""Map the public demo manifests to the matching private project copies."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).absolute().parents[2]


def make(base: Path):
    base = base.absolute()
    if not (base / "projects").is_dir():
        raise ValueError("找不到独立生成的 projects 目录。")
    for letter in ("A", "B", "C", "D", "control"):
        name = letter if letter != "control" else "B"
        spec = json.loads((ROOT / "examples" / f"{name}.json").read_bytes())
        if letter == "control":
            spec["title"] = "补充对照　只移除 JP1 和 JP2，保留 R4"
            spec["snapshots"] = [spec["snapshots"][0],
                                 {"id": "B00_control", "enet": "inputs/B00_control.enet",
                                  "note": "保留辅助电阻 R4，仅移除两只跳线。"}]
            spec["replay"]["to"] = "B00_control"
        for row in spec["snapshots"]:
            key = Path(row["enet"]).stem
            if key == "intentionally_missing":
                continue
            projects = list((base / "projects" / key).glob("*/*.eprj3"))
            if len(projects) != 1 or projects[0].stem != projects[0].parent.name:
                raise ValueError(f"{key} 需要且只能有一份完整工程。")
            row.pop("enet")
            row["project"] = projects[0].relative_to(base).as_posix()
        dest = base / f"project-{letter}.json"
        data = (json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode()
        if dest.exists():
            if dest.read_bytes() != data:
                raise ValueError("同名清单存在且内容不同，请先检查。")
        else:
            with dest.open("xb") as f:
                f.write(data)
        print(dest.name)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="为已生成的完整演示工程创建相对路径清单。")
    p.add_argument("run", type=Path, help="生成器创建的 run-… 目录")
    make(p.parse_args().run)
