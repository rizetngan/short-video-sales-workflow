"""Validate the complete public SenseVoice Gradio API contract without media."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from sensevoice_url import normalize_url


def fetch_json(url: str, timeout: float) -> tuple[dict[str, Any], str]:
    with urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8")), response.geturl()


def canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def url_origin(value: str) -> tuple[str, str, int]:
    parsed = urlparse(value)
    default_port = 443 if parsed.scheme == "https" else 80
    return parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port or default_port


def probe(api_url: str, spec_path: Path, timeout: float = 5.0) -> dict[str, Any]:
    api_url = normalize_url(api_url)
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    sense = spec["environment"]["sensevoice"]
    expected = sense["api_contract"]
    api_name = sense["api_name"]
    try:
        config, config_final_url = fetch_json(f"{api_url}/config", timeout)
        api_prefix = str(config.get("api_prefix") or "/gradio_api").rstrip("/")
        info, info_final_url = fetch_json(f"{api_url}{api_prefix}/info", timeout)
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
        return {
            "schema_version": "1.0",
            "status": "failed",
            "error_code": "connection_error",
            "api_url": api_url,
            "error": f"{type(error).__name__}:{error}",
        }
    expected_origin = url_origin(api_url)
    redirect_origins = {url_origin(config_final_url), url_origin(info_final_url)}
    if redirect_origins != {expected_origin}:
        return {
            "schema_version": "1.0",
            "status": "failed",
            "error_code": "redirect_origin_mismatch",
            "api_url": api_url,
            "final_urls": [config_final_url, info_final_url],
            "error": "API probe was redirected to a different origin",
        }

    endpoint = (info.get("named_endpoints") or {}).get(api_name)
    if not isinstance(endpoint, dict):
        return {
            "schema_version": "1.0",
            "status": "failed",
            "error_code": "contract_mismatch",
            "api_url": api_url,
            "error": f"missing_endpoint:{api_name}",
        }

    parameters = endpoint.get("parameters") or []
    returns = endpoint.get("returns") or []
    actual_defaults = {
        str(item.get("parameter_name")): item.get("parameter_default")
        for item in parameters
        if item.get("parameter_has_default")
    }
    parameters_by_name = {str(item.get("parameter_name")): item for item in parameters}
    language_type = (parameters_by_name.get("language") or {}).get("type") or {}
    export_type = (parameters_by_name.get("export_formats") or {}).get("type") or {}
    export_choices = ((export_type.get("items") or {}).get("enum") or [])
    required_exports_supported = [
        item for item in sense["exports"]
        if item in export_choices and item in (actual_defaults.get("export_formats") or [])
    ]
    actual = {
        "gradio_version": str(config.get("version") or ""),
        "api_name": api_name,
        "parameter_names": [str(item.get("parameter_name")) for item in parameters],
        "parameter_components": [str(item.get("component")) for item in parameters],
        "required_parameters": [str(item.get("parameter_name")) for item in parameters if not item.get("parameter_has_default")],
        "parameter_defaults": {
            name: actual_defaults.get(name) for name in expected["parameter_defaults"]
        },
        "language_choices": list(language_type.get("enum") or []),
        "export_format_choices": list(export_choices),
        "required_exports_supported": required_exports_supported,
        "return_components": [str(item.get("component")) for item in returns],
        "return_labels": [str(item.get("label")) for item in returns],
        "return_python_types": [str((item.get("python_type") or {}).get("type")) for item in returns],
        "api_visibility": str(endpoint.get("api_visibility") or ""),
    }
    wanted = {
        "gradio_version": expected["gradio_version"],
        "api_name": api_name,
        "parameter_names": expected["parameter_names"],
        "parameter_components": expected["parameter_components"],
        "required_parameters": expected["required_parameters"],
        "parameter_defaults": expected["parameter_defaults"],
        "language_choices": expected["language_choices"],
        "export_format_choices": expected["export_format_choices"],
        "required_exports_supported": sense["exports"],
        "return_components": expected["return_components"],
        "return_labels": expected["return_labels"],
        "return_python_types": expected["return_python_types"],
        "api_visibility": expected["api_visibility"],
    }
    mismatches = [key for key in wanted if actual.get(key) != wanted.get(key)]
    return {
        "schema_version": "1.0",
        "status": "passed" if not mismatches else "failed",
        "error_code": "" if not mismatches else "contract_mismatch",
        "api_url": api_url,
        "api_name": api_name,
        "gradio_version": actual["gradio_version"],
        "contract_sha256": canonical_hash(actual),
        "expected_contract_sha256": canonical_hash(wanted),
        "parameter_count": len(parameters),
        "return_count": len(returns),
        "required_exports": sense["exports"],
        "mismatches": mismatches,
        "actual_contract": actual,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--spec", type=Path, default=ROOT / "workflow_spec.json")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()
    try:
        result = probe(args.url, args.spec, args.timeout)
    except Exception as error:
        result = {
            "schema_version": "1.0",
            "status": "failed",
            "error_code": "invalid_request",
            "api_url": args.url,
            "error": f"{type(error).__name__}:{error}",
        }
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(0 if result["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
