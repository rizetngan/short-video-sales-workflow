"""Launch the sibling SenseVoice Gradio app without opening a browser."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def load_config(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    required = {"sensevoice_root", "server_name", "server_port", "mode"}
    missing = required - set(value)
    if missing:
        raise ValueError("service config missing: " + ",".join(sorted(missing)))
    if value["mode"] not in {"Gpu", "Cpu"}:
        raise ValueError("mode must be Gpu or Cpu")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pinned_model_directories() -> dict[str, Path]:
    spec = json.loads((ROOT / "workflow_spec.json").read_text(encoding="utf-8-sig"))
    contracts = spec["environment"]["sensevoice"]["models"]
    bases: list[Path] = []
    if os.environ.get("MODELSCOPE_CACHE"):
        configured = Path(os.environ["MODELSCOPE_CACHE"])
        if not configured.is_absolute():
            raise ValueError("MODELSCOPE_CACHE must be absolute")
        bases.append(configured)
    bases.append(Path.home() / ".cache" / "modelscope")
    result: dict[str, Path] = {}
    for model_id, contract in contracts.items():
        for base in bases:
            for cache_root in (base, base / "hub", base / "hub" / "models"):
                model_dir = cache_root / Path(*model_id.split("/"))
                marker = model_dir / contract["marker"]
                if marker.is_file() and marker.stat().st_size == contract["bytes"] and sha256(marker) == contract["sha256"]:
                    result[model_id] = model_dir
                    break
            if model_id in result:
                break
        if model_id not in result:
            raise RuntimeError(f"Pinned SenseVoice model is missing or corrupt: {model_id}")
    return result


def install_pinned_loader(app: Any, mode: str, model_dirs: dict[str, Path]) -> None:
    def load_model(enable_diarization: bool = False):
        if app.GLOBAL_MODEL is not None and app.GLOBAL_DIARIZATION == enable_diarization:
            return app.GLOBAL_MODEL
        kwargs: dict[str, Any] = {
            "model": str(model_dirs["iic/SenseVoiceSmall"]),
            "vad_model": str(model_dirs["iic/speech_fsmn_vad_zh-cn-16k-common-pytorch"]),
            "vad_kwargs": {"max_single_segment_time": 30000},
            "device": "cuda:0" if mode == "Gpu" else "cpu",
            "disable_update": True,
        }
        if enable_diarization:
            kwargs["spk_model"] = "cam++"
        model = app.AutoModel(**kwargs)
        app.GLOBAL_MODEL = model
        app.GLOBAL_DIARIZATION = enable_diarization
        return model

    app.load_model = load_model


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = load_config(args.config.resolve())
    sense_root = Path(config["sensevoice_root"]).resolve()
    app_path = sense_root / "app.py"
    if not app_path.is_file():
        raise FileNotFoundError(app_path)
    os.chdir(sense_root)
    sys.path.insert(0, str(sense_root))
    model_dirs = pinned_model_directories()
    app = importlib.import_module("app")
    install_pinned_loader(app, config["mode"], model_dirs)
    app.load_model(False)
    print(
        json.dumps(
            {
                "status": "starting",
                "mode": config["mode"],
                "server_name": config["server_name"],
                "server_port": int(config["server_port"]),
                "python": sys.executable,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        flush=True,
    )
    app.demo.launch(
        inbrowser=False,
        server_name=str(config["server_name"]),
        server_port=int(config["server_port"]),
    )


if __name__ == "__main__":
    main()
