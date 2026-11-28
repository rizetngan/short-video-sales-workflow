"""Relink a copied Windows venv to the repository portable Python runtime."""
from __future__ import annotations

import argparse
from pathlib import Path


def repair(env_dir: Path, base_python: Path) -> dict[str, str]:
    env_dir = env_dir.resolve()
    base_python = base_python.resolve()
    cfg = env_dir / "pyvenv.cfg"
    python = env_dir / "Scripts" / "python.exe"
    if not cfg.is_file() or not python.is_file():
        raise FileNotFoundError(f"portable venv is incomplete: {env_dir}")
    lines = cfg.read_text(encoding="utf-8").splitlines()
    values = {
        "home": str(base_python.parent),
        "executable": str(base_python),
        "command": f"{base_python} -m venv {env_dir}",
    }
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        key, separator, _value = line.partition("=")
        key = key.strip()
        if separator and key in values:
            output.append(f"{key} = {values[key]}")
            seen.add(key)
        else:
            output.append(line)
    for key, value in values.items():
        if key not in seen:
            output.append(f"{key} = {value}")
    cfg.write_text("\n".join(output) + "\n", encoding="utf-8")
    return {"env": str(env_dir), "python": str(python), "base_python": str(base_python)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--base-python", type=Path, required=True)
    args = parser.parse_args()
    print(repair(args.env, args.base_python))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
