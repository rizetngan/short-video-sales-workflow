# Short Video Sales Workflow v5.2.0

First public release of a local-first AI-assisted e-commerce short-video workflow.

## Highlights

- Source-aligned Hook / Product / CTA decomposition with subtitle evidence.
- Semantic relationship graph and controllable bridge-copy recomposition.
- Reusable product asset library with historical core-overlap filtering.
- Editable Word review checkpoint before final media assembly.
- Deterministic FFmpeg manifest, BGM mixing and resumable execution.
- Project-local terminology rules and independent media workspaces.
- Windows + NVIDIA GPU installation contract, locked dependencies and environment doctor.
- Chinese and English documentation, architecture diagram and Windows CI tests.

## Acceptance

Production hardware acceptance has been confirmed by the project maintainer. The repository also includes the Controller regression results and a reproducible synthetic-media slicing / mixing / resume smoke receipt.

## Platform

Windows 10/11 x64 with NVIDIA GPU. Python 3.11, FFmpeg/FFprobe and authenticated Codex CLI are required. See [Installation](docs/INSTALLATION.md).

## Data and licensing

No user media, model weights, private runtime environments or business-specific product dictionaries are included. Third-party dependencies and model weights retain their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
