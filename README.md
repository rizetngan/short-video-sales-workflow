# Short Video Sales Workflow

**Turn authorized short-form sales footage into reusable, semantically coherent video variations.**

A local-first Windows GPU workflow for e-commerce teams: transcribe, decompose, reuse and recompose existing video material under a controller-managed Agent pipeline.

[中文说明](README.zh-CN.md) · [Architecture](docs/ARCHITECTURE.md) · [Installation](docs/INSTALLATION.md) · [Configuration](docs/CONFIGURATION.md)

> Public release candidate based on workflow 5.2.0. GPU installation and end-to-end acceptance must be verified before the stable release.

## Why this is different

- **Source-aligned clips:** each Hook, Product and CTA is tied to its own source and subtitle evidence, not guessed from time percentages.
- **Semantic recomposition:** a Codex CLI worker evaluates meaningful relationships and proposes minimal bridge copy.
- **Reusable product libraries:** accumulate assets across batches and filter historical core overlap before generating variants.
- **Human control:** select a bridge budget and edit the Word draft before mixing; footage and music are supplied by the user.
- **Deterministic execution:** the controller validates stage outputs, tracks state and uses an exact final manifest for FFmpeg.

## Workflow

```mermaid
flowchart LR
    A[Videos] --> B[TXT / SRT]
    B --> C[Semantic clips]
    C --> D[Asset library]
    D --> E[Semantic graph]
    E --> F[Bridge budget]
    F --> G[Editable Word]
    G --> H[Human review]
    H --> I[FFmpeg MP4]
```

## Quick start

Windows x64 + NVIDIA GPU, Python 3.11, FFmpeg/FFprobe and authenticated Codex CLI. Follow [installation](docs/INSTALLATION.md) or the detailed [项目接入指令.txt](项目接入指令.txt).

```powershell
.\scripts\install.ps1 -PythonLauncher "C:\Path\To\Python311\python.exe"
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A"
```

Prepare an existing dedicated folder with your own or licensed source footage:

```text
Product-A/
  输入/视频/
  copy-rules.json  # optional
```

The workflow creates its own workspace, material and log directories. At the first human checkpoint choose a bridge count; after editing the Word file and supplying the required bridge footage and BGM, continue:

```powershell
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A" -BridgeCount 2
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A" -Continue
```

Outputs: source-bound MP4/SRT clips, semantic graph, capacity table, editable DOCX, exact mix manifest and final MP4.

## Data and runtime

Media processing runs locally. Semantic stages use the configured Codex model service and may send source text or task context to that service; this is not an offline-only product. Never submit media or copy without the right to use it. Models and private data are not part of the Git source tree.

See [validation status](docs/VALIDATION.md), [third-party notices](THIRD_PARTY_NOTICES.md), and the license terms of the original models and dependencies.
