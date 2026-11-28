"""Machine-readable probes for project Python environments.

This script is intentionally stdlib-only at import time. Run it with the
Python executable that belongs to the environment being inspected.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata as metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import hashlib
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
NAME_SEPARATORS = re.compile(r"[-_.]+")
BOOTSTRAP_DISTRIBUTIONS = {"pip"}
PINNED_REQUIREMENT = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9,._-]+\])?"
    r"\s*==\s*(?P<version>[^\s;]+)$"
)
HASH_OPTION = re.compile(r"(?<!\S)--hash(?:=|\s+)(?P<value>\S+)")
HASH_OPTION_START = re.compile(r"(?<!\S)--hash(?==|\s)")
SHA256_VALUE = re.compile(r"sha256:[0-9a-f]{64}")


def load_spec(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def distribution_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def python_311() -> bool:
    return sys.version_info[:2] == (3, 11)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_distribution_name(name: str) -> str:
    return NAME_SEPARATORS.sub("-", name).lower()


def installed_distribution_versions() -> dict[str, str]:
    installed: dict[str, str] = {}
    for distribution in metadata.distributions():
        name = distribution.metadata.get("Name")
        if name:
            installed[canonical_distribution_name(name)] = distribution.version
    return installed


def split_unquoted(value: str, delimiter: str) -> tuple[str, str]:
    quote = ""
    escaped = False
    for index, character in enumerate(value):
        if escaped:
            escaped = False
        elif character == "\\" and quote:
            escaped = True
        elif character in "'\"":
            quote = "" if quote == character else character if not quote else quote
        elif character == delimiter and not quote:
            return value[:index], value[index + 1 :]
    return value, ""


def logical_lock_lines(text: str) -> list[str]:
    logical: list[str] = []
    pending = ""
    for physical in text.splitlines():
        stripped = physical.rstrip()
        continued = stripped.endswith("\\")
        part = stripped[:-1].rstrip() if continued else stripped
        pending = f"{pending} {part.strip()}".strip()
        if not continued:
            logical.append(pending)
            pending = ""
    if pending:
        raise ValueError("unterminated line continuation")
    return logical


def parse_lock_file(path: Path) -> tuple[dict[str, str], list[dict[str, Any]]]:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"lock file is missing: {resolved}")
    requirements: dict[str, str] = {}
    hash_count = 0
    text = resolved.read_text(encoding="utf-8-sig")
    for number, raw in enumerate(logical_lock_lines(text), 1):
        content, _comment = split_unquoted(raw, "#")
        line = content.strip()
        if not line:
            continue
        if re.fullmatch(r"(?:-r\s*|--requirement(?:=|\s+))(.+)", line):
            raise ValueError(f"line {number} uses a forbidden lock include")
        if re.match(r"^--(?:extra-)?index-url(?:=|\s+)", line):
            raise ValueError(f"line {number} uses a forbidden lock index option")
        hash_starts = list(HASH_OPTION_START.finditer(line))
        hash_options = list(HASH_OPTION.finditer(line))
        if len(hash_starts) != len(hash_options):
            raise ValueError(f"line {number} contains a malformed --hash option")
        hashes = [match.group("value") for match in hash_options]
        line = HASH_OPTION.sub("", line).strip()
        requirement, _marker = split_unquoted(line, ";")
        if requirement != line:
            raise ValueError(f"line {number} uses a forbidden environment marker")
        match = PINNED_REQUIREMENT.fullmatch(requirement.strip())
        if not match:
            raise ValueError(f"line {number} is not an exact name==version pin: {raw.strip()}")
        if not hashes:
            raise ValueError(f"line {number} has no artifact sha256 hash")
        if any(SHA256_VALUE.fullmatch(value) is None for value in hashes):
            raise ValueError(f"line {number} contains a non-canonical sha256 hash")
        if len(set(hashes)) != len(hashes):
            raise ValueError(f"line {number} contains a duplicate artifact hash")
        name = canonical_distribution_name(match.group("name"))
        version = match.group("version")
        if name in requirements:
            raise ValueError(f"duplicate distribution pin for {name}")
        requirements[name] = version
        hash_count += len(hashes)
    if not requirements:
        raise ValueError(f"lock file has no effective requirements: {resolved}")
    file_detail: dict[str, Any] = {
        "path": str(resolved),
        "sha256": file_sha256(resolved),
        "required_count": len(requirements),
        "hashed_requirements": len(requirements),
        "hash_count": hash_count,
        "all_requirements_hashed": True,
    }
    return requirements, [file_detail]


def lock_version_matches(found: str | None, wanted: str) -> bool:
    if found is None:
        return False
    if found == wanted:
        return True
    return "+" not in wanted and "+" in found and found.split("+", 1)[0] == wanted


def validate_lock(
    path: Path, *, check_installed: bool = True
) -> tuple[dict[str, Any], list[str]]:
    resolved = path if path.is_absolute() else ROOT / path
    resolved = resolved.resolve()
    detail: dict[str, Any] = {
        "path": str(resolved),
        "sha256": file_sha256(resolved) if resolved.is_file() else "",
        "required_count": 0,
        "hashed_requirements": 0,
        "hash_count": 0,
        "all_requirements_hashed": False,
        "included_files": [],
        "mismatches": [],
    }
    try:
        requirements, files = parse_lock_file(resolved)
        detail.update(files[0])
        detail["included_files"] = files[1:]
        if check_installed:
            installed = installed_distribution_versions()
            for name, wanted in sorted(requirements.items()):
                found = installed.get(name)
                if not lock_version_matches(found, wanted):
                    detail["mismatches"].append({
                        "name": name,
                        "expected": wanted,
                        "actual": found,
                        "reason": "missing" if found is None else "version_mismatch",
                    })
            allowed = set(requirements) | BOOTSTRAP_DISTRIBUTIONS
            for name in sorted(set(installed) - allowed):
                detail["mismatches"].append({
                    "name": name,
                    "expected": None,
                    "actual": installed[name],
                    "reason": "unexpected_installed_distribution",
                })
    except Exception as error:
        message = f"{type(error).__name__}:{error}"
        detail["mismatches"].append({"reason": "invalid_lock", "detail": message})
    errors = [
        "lock_validation:" + json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        for item in detail["mismatches"]
    ]
    return detail, errors


def package_check(
    expected: dict[str, str], *, prefix_names: set[str] | None = None
) -> tuple[dict[str, str | None], list[str]]:
    prefix_names = prefix_names or set()
    actual: dict[str, str | None] = {}
    errors: list[str] = []
    for name, wanted in expected.items():
        found = distribution_version(name)
        actual[name] = found
        matches = found is not None and (
            found.split("+", 1)[0] == wanted if name in prefix_names else found == wanted
        )
        if not matches:
            errors.append(f"package_version:{name}:expected={wanted}:actual={found}")
    return actual, errors


def compile_source(path: Path) -> str | None:
    try:
        source = path.read_text(encoding="utf-8-sig")
        compile(source, str(path), "exec")
        return None
    except Exception as error:  # syntax and decoding errors are both relevant
        return f"app_source:{type(error).__name__}:{error}"


def controller_probe(spec: dict[str, Any], read_only: bool) -> dict[str, Any]:
    packages, errors = package_check(spec["environment"]["core_packages"])
    imports: dict[str, str] = {}
    for module_name in ("docx", "gradio_client"):
        if read_only:
            if importlib.util.find_spec(module_name) is None:
                imports[module_name] = "missing"
                errors.append(f"module_missing:{module_name}")
            else:
                imports[module_name] = "deferred_read_only"
            continue
        try:
            importlib.import_module(module_name)
            imports[module_name] = "passed"
        except Exception as error:
            imports[module_name] = f"{type(error).__name__}:{error}"
            errors.append(f"module_import:{module_name}:{imports[module_name]}")
    return {"packages": packages, "imports": imports, "errors": errors}


def sensevoice_probe(
    spec: dict[str, Any], mode: str, app_path: Path | None, allow_missing_model: bool,
    read_only: bool,
) -> dict[str, Any]:
    expected = spec["environment"]["sensevoice"]["packages"]
    packages, errors = package_check(expected, prefix_names={"torch", "torchaudio"})
    required_modules = (
        "funasr",
        "gradio",
        "gradio_client",
        "librosa",
        "modelscope",
        "sentencepiece",
        "soundfile",
        "torch",
        "torchaudio",
    )
    missing_modules = [name for name in required_modules if importlib.util.find_spec(name) is None]
    errors.extend(f"module_missing:{name}" for name in missing_modules)
    imports: dict[str, str] = {}
    for module_name in required_modules:
        if module_name in missing_modules or module_name == "torch":
            continue
        if read_only:
            imports[module_name] = "deferred_read_only"
            continue
        try:
            importlib.import_module(module_name)
            imports[module_name] = "passed"
        except Exception as error:
            imports[module_name] = f"{type(error).__name__}:{error}"
            errors.append(f"module_import:{module_name}:{imports[module_name]}")

    cuda_available: bool | None = None if read_only else False
    torch_cuda: str | None = None
    if "torch" not in missing_modules and not read_only:
        try:
            import torch

            cuda_available = bool(torch.cuda.is_available())
            torch_cuda = torch.version.cuda
        except Exception as error:
            errors.append(f"torch_probe:{type(error).__name__}:{error}")
    actual_mode = "unknown" if read_only else ("gpu" if cuda_available else "cpu")
    if mode == "Gpu" and not read_only and not cuda_available:
        errors.append("gpu_requested_but_cuda_unavailable")

    if app_path is not None:
        if not app_path.is_file():
            errors.append(f"app_missing:{app_path}")
        else:
            source_error = compile_source(app_path)
            if source_error:
                errors.append(source_error)

    cache_bases: list[Path] = []
    if os.environ.get("MODELSCOPE_CACHE"):
        configured_cache = Path(os.environ["MODELSCOPE_CACHE"])
        if not configured_cache.is_absolute():
            errors.append("modelscope_cache_must_be_absolute")
        else:
            cache_bases.append(configured_cache)
    default_cache = Path.home() / ".cache" / "modelscope"
    cache_bases.append(default_cache)
    cache_candidates: list[Path] = []
    for cache_base in cache_bases:
        cache_candidates.extend((cache_base, cache_base / "hub", cache_base / "hub" / "models"))
    model_details: dict[str, dict[str, Any]] = {}
    for model_id, contract in spec["environment"]["sensevoice"]["models"].items():
        marker = str(contract["marker"])
        model_path = None
        actual_bytes = None
        actual_sha256 = None
        for cache_root in cache_candidates:
            candidate = cache_root / Path(*model_id.split("/"))
            marker_path = candidate / marker
            if not marker_path.is_file():
                continue
            actual_bytes = marker_path.stat().st_size
            actual_sha256 = file_sha256(marker_path)
            if actual_bytes == int(contract["bytes"]) and actual_sha256 == contract["sha256"]:
                model_path = candidate
                break
        model_details[model_id] = {
            "ready": model_path is not None,
            "path": str(model_path) if model_path else "",
            "marker": marker,
            "revision": contract["revision"],
            "expected_bytes": contract["bytes"],
            "actual_bytes": actual_bytes,
            "expected_sha256": contract["sha256"],
            "actual_sha256": actual_sha256,
        }
    model_ready = all(item["ready"] for item in model_details.values())
    if not model_ready and not allow_missing_model:
        errors.append("sensevoice_models_missing")

    return {
        "packages": packages,
        "missing_modules": missing_modules,
        "imports": imports,
        "requested_mode": mode,
        "actual_mode": actual_mode,
        "cuda_available": cuda_available,
        "torch_cuda": torch_cuda,
        "deferred_checks": ["module_imports", "torch_cuda"] if read_only else [],
        "app_path": str(app_path) if app_path else "",
        "model_ready": model_ready,
        "models": model_details,
        "errors": errors,
    }


def bgm_probe(
    spec: dict[str, Any], kind: str, allow_missing_model: bool, read_only: bool,
    load_model: bool,
) -> dict[str, Any]:
    key = "bgm_gpu" if kind == "bgm-gpu" else "bgm_cpu"
    packages, errors = package_check(spec["environment"][key])
    providers: list[str] = []
    cuda_available: bool | None = None if read_only else False
    torch_cuda: str | None = None
    model_cache = ""
    model_ready = False
    model_loaded = False

    if not read_only:
        try:
            import onnxruntime as ort

            providers = list(ort.get_available_providers())
        except Exception as error:
            errors.append(f"onnxruntime_probe:{type(error).__name__}:{error}")

        try:
            import torch

            cuda_available = bool(torch.cuda.is_available())
            torch_cuda = torch.version.cuda
        except Exception as error:
            errors.append(f"torch_probe:{type(error).__name__}:{error}")

    try:
        configured_model_dir = os.environ.get(
            "AUDIO_SEPARATOR_MODEL_DIR", spec["environment"]["bgm_model_cache_default"]
        )
        configured_path = Path(configured_model_dir).expanduser()
        if os.environ.get("AUDIO_SEPARATOR_MODEL_DIR") and not configured_path.is_absolute():
            raise ValueError("AUDIO_SEPARATOR_MODEL_DIR must be absolute")
        model_dir = (configured_path if configured_path.is_absolute() else ROOT / configured_path).resolve()
        separator = None
        if not read_only:
            from audio_separator.separator import Separator

            separator = Separator(log_level=50, model_file_dir=str(model_dir), output_dir=str(ROOT))
        model_cache = str(model_dir)
        model_path = model_dir / spec["environment"]["bgm_model"]
        model_bytes = model_path.stat().st_size if model_path.is_file() else None
        model_sha256 = file_sha256(model_path) if model_path.is_file() else None
        model_ready = (
            model_bytes == int(spec["environment"]["bgm_model_bytes"])
            and model_sha256 == spec["environment"]["bgm_model_sha256"]
        )
        if load_model and not read_only and model_ready and separator is not None:
            separator.load_model(model_filename=spec["environment"]["bgm_model"])
            model_loaded = True
    except Exception as error:
        model_bytes = None
        model_sha256 = None
        errors.append(f"audio_separator_probe:{type(error).__name__}:{error}")

    if kind == "bgm-gpu" and not read_only:
        if "CUDAExecutionProvider" not in providers:
            errors.append("cuda_execution_provider_unavailable")
        if not cuda_available:
            errors.append("torch_cuda_unavailable")
    elif kind == "bgm-cpu" and not read_only and "CPUExecutionProvider" not in providers:
        errors.append("cpu_execution_provider_unavailable")
    if not model_ready and not allow_missing_model:
        errors.append("fixed_model_missing")

    return {
        "packages": packages,
        "providers": providers,
        "cuda_available": cuda_available,
        "torch_cuda": torch_cuda,
        "model_cache": model_cache,
        "model_ready": model_ready,
        "model_load_requested": bool(load_model),
        "model_loaded": model_loaded,
        "model_bytes": model_bytes,
        "model_sha256": model_sha256,
        "expected_model_bytes": spec["environment"]["bgm_model_bytes"],
        "expected_model_sha256": spec["environment"]["bgm_model_sha256"],
        "deferred_checks": ["onnxruntime_providers", "torch_cuda", "separator_constructor"] if read_only else [],
        "errors": errors,
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    spec = load_spec(args.spec)
    portable_profile = os.environ.get("PORTABLE_GPU_PROFILE") == "1"
    if getattr(args, "validate_lock_only", False):
        if getattr(args, "lock", None) is None:
            raise ValueError("--validate-lock-only requires --lock")
        lock_detail, lock_errors = validate_lock(args.lock, check_installed=False)
        return {
            "schema_version": "1.0",
            "status": "failed" if lock_errors else "passed",
            "kind": "lock",
            "python_executable": str(Path(sys.executable).resolve()),
            "python_version": sys.version.split()[0],
            "read_only": True,
            "data": {"lock": lock_detail},
            "errors": lock_errors,
        }
    common_errors: list[str] = []
    lock_detail: dict[str, Any] | None = None
    if getattr(args, "lock", None) is not None and not portable_profile:
        lock_detail, lock_errors = validate_lock(args.lock)
        common_errors.extend(lock_errors)
    if not python_311():
        common_errors.append(f"python_version:expected=3.11.x:actual={sys.version.split()[0]}")
    pip_version = distribution_version("pip")
    if pip_version != spec["environment"]["pip_version"] and not portable_profile:
        common_errors.append(f"pip_version:expected={spec['environment']['pip_version']}:actual={pip_version}")
    try:
        pip_environment = os.environ.copy()
        pip_environment["PYTHONDONTWRITEBYTECODE"] = "1"
        pip_check = subprocess.run(
            [sys.executable, "-B", "-m", "pip", "check"],
            text=True,
            capture_output=True,
            timeout=60,
            env=pip_environment,
        )
        pip_check_output = (pip_check.stdout or pip_check.stderr).strip()
        if pip_check.returncode != 0:
            common_errors.append(f"pip_check_failed:{pip_check_output}")
    except Exception as error:
        pip_check = None
        pip_check_output = f"{type(error).__name__}:{error}"
        common_errors.append(f"pip_check_exception:{pip_check_output}")

    if args.kind == "controller":
        detail = controller_probe(spec, args.read_only)
    elif args.kind == "sensevoice":
        detail = sensevoice_probe(spec, args.mode, args.app, args.allow_missing_model, args.read_only)
    else:
        detail = bgm_probe(spec, args.kind, args.allow_missing_model, args.read_only, args.load_model)
    errors = common_errors + list(detail.pop("errors"))
    status = "failed" if errors else ("provisional" if args.read_only else "passed")
    result = {
        "schema_version": "1.0",
        "status": status,
        "kind": args.kind,
        "python_executable": str(Path(sys.executable).resolve()),
        "python_version": sys.version.split()[0],
        "pip_version": pip_version,
        "pip_check_exit_code": pip_check.returncode if pip_check is not None else None,
        "pip_check_output": pip_check_output,
        "read_only": bool(args.read_only),
        **detail,
        "errors": errors,
    }
    if lock_detail is not None:
        result["lock"] = lock_detail
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--kind",
        required=True,
        choices=("controller", "sensevoice", "bgm-gpu", "bgm-cpu"),
    )
    parser.add_argument("--spec", type=Path, default=ROOT / "workflow_spec.json")
    parser.add_argument(
        "--lock",
        type=Path,
        help="Explicit full lock file (absolute path or path relative to the repository root).",
    )
    parser.add_argument(
        "--validate-lock-only",
        action="store_true",
        help="Validate exact pins and artifact hashes without inspecting installed packages.",
    )
    parser.add_argument("--app", type=Path)
    parser.add_argument("--mode", choices=("Any", "Gpu", "Cpu"), default="Any")
    parser.add_argument("--allow-missing-model", action="store_true")
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--load-model", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args)
    except Exception as error:
        result = {
            "schema_version": "1.0",
            "status": "failed",
            "kind": args.kind,
            "python_executable": sys.executable,
            "errors": [f"probe_exception:{type(error).__name__}:{error}"],
        }
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(0 if result["status"] == "passed" else (2 if result["status"] == "provisional" else 1))


if __name__ == "__main__":
    main()
