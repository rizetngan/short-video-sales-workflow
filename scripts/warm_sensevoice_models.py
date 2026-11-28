"""Download/load the non-diarization SenseVoice model set without media."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_model(model_id: str, marker: str) -> Path | None:
    bases: list[Path] = []
    import os

    if os.environ.get("MODELSCOPE_CACHE"):
        configured = Path(os.environ["MODELSCOPE_CACHE"])
        if not configured.is_absolute():
            raise ValueError("MODELSCOPE_CACHE must be absolute")
        bases.append(configured)
    bases.append(Path.home() / ".cache" / "modelscope")
    for base in bases:
        for root in (base, base / "hub", base / "hub" / "models"):
            candidate = root / Path(*model_id.split("/")) / marker
            if candidate.is_file():
                return candidate
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("Gpu",), required=True)
    args = parser.parse_args()
    device = "cuda:0"
    try:
        spec = json.loads((ROOT / "workflow_spec.json").read_text(encoding="utf-8-sig"))
        models = spec["environment"]["sensevoice"]["models"]
        main_contract = models["iic/SenseVoiceSmall"]
        vad_contract = models["iic/speech_fsmn_vad_zh-cn-16k-common-pytorch"]
        from funasr import AutoModel

        model = AutoModel(
            model="iic/SenseVoiceSmall",
            model_revision=main_contract["revision"],
            vad_model="fsmn-vad",
            vad_model_revision=vad_contract["revision"],
            vad_kwargs={"max_single_segment_time": 30000},
            device=device,
        )
        del model
        verified = {}
        for model_id, contract in models.items():
            marker = find_model(model_id, contract["marker"])
            actual_bytes = marker.stat().st_size if marker else None
            actual_sha256 = sha256(marker) if marker else None
            ok = actual_bytes == contract["bytes"] and actual_sha256 == contract["sha256"]
            verified[model_id] = {"path": str(marker) if marker else "", "bytes": actual_bytes, "sha256": actual_sha256, "ready": ok}
            if not ok:
                raise RuntimeError(f"pinned model contract mismatch: {model_id}")
        result = {"schema_version": "1.0", "status": "passed", "mode": args.mode, "device": device, "models": verified}
        exit_code = 0
    except Exception as error:
        result = {
            "schema_version": "1.0",
            "status": "failed",
            "mode": args.mode,
            "device": device,
            "error": f"{type(error).__name__}:{error}",
        }
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
