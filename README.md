# Short Video Sales Workflow

**Turn authorized short-form sales footage into reusable, semantically coherent video variations.**

A local-first Windows GPU workflow for e-commerce teams: transcribe, decompose, reuse and recompose existing video material under a controller-managed Agent pipeline.

[中文说明](README.zh-CN.md) · [![License: MPL-2.0](https://img.shields.io/badge/License-MPL--2.0-blue.svg)](LICENSE) · [Release v5.3.0](https://github.com/rizetngan/short-video-sales-workflow/releases/tag/v5.3.0) · [Architecture](docs/ARCHITECTURE.md) · [Installation](docs/INSTALLATION.md) · [Configuration](docs/CONFIGURATION.md)

![Short Video Sales Workflow architecture](docs/short-video-production-flow.svg)

> Release 5.3.0. The existing 5.2.0 execution contract is retained; see [prior hardware validation](docs/VALIDATION.md). No new manual acceptance was performed.


## Interactive demo

[**Live Demo**](https://rizetngan.github.io/short-video-sales-workflow/) · [Demo source](demo/index.html) · [Pages deployment](https://github.com/rizetngan/short-video-sales-workflow/actions/workflows/demo-pages.yml)

Explore source breakdown, script assembly and prepared cuts. Selecting a line seeks the cut and reveals the source file and its independent timecode. The intentionally silent example films, transcripts and timecodes are bundled. This guided demo reads that material, builds script variants using sample-batch compatibility rules, then assembles a downloadable MP4 from original source fragments in the browser. It does not run live transcription or accept arbitrary uploaded media. The local Controller and GPU workflow are unchanged.

Open `demo/index.html` locally after downloading the entire demo directory. The [legacy manual editor](demo/manual-en.html) remains available.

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

## Agent-assisted environment setup

Copy this task to a coding agent that can operate the Windows computer and access the cloned repository:

```text
Prepare the Short Video Sales Workflow v5.2.0 environment on this Windows x64 computer.

1. Read AGENTS.md, docs/INSTALLATION.md, docs/CONFIGURATION.md, docs/VALIDATION.md and 项目接入指令.txt before making changes.
2. Confirm Windows x64, NVIDIA GPU and driver, Python 3.11 x64, FFmpeg/FFprobe, and an authenticated Codex CLI. Do not substitute CPU or remote-service fallbacks.
3. Resolve all paths from the actual local repository root. Do not copy virtual environments, model caches, environment receipts or absolute paths from another computer.
4. Run the documented GPU setup using the approved Python 3.11 interpreter, then run scripts/doctor_gpu.ps1 with the same resolved paths.
5. Treat setup as complete only when the doctor returns status=passed and writes the current computer's environment receipt. A folder, venv or open port alone is not proof.
6. During environment setup, do not read, transcribe, split, mix or otherwise process any media. Preserve existing environments, caches, logs and outputs.
7. Report the doctor result, receipt path, Controller/SenseVoice/BGM Python paths and the next step. Wait for my instruction before starting a real media project.
```

The full path contract and recovery rules are in [项目接入指令.txt](项目接入指令.txt).

## Data and runtime

Media processing runs locally. Semantic stages use the configured Codex model service and may send source text or task context to that service; this is not an offline-only product. Never submit media or copy without the right to use it. Models and private data are not part of the Git source tree.

See [validation status](docs/VALIDATION.md), [third-party notices](THIRD_PARTY_NOTICES.md), and the license terms of the original models and dependencies.


## License

First-party source code, scripts, workflow definitions and configuration are licensed under [MPL-2.0](LICENSE). Original documentation text and explanatory diagrams are licensed under [CC BY 4.0](CONTENT-LICENSE). Third-party wheels, model weights, FFmpeg, Python runtime, source footage and music remain under their respective terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Release v5.2.0 and earlier tags retain their original Apache-2.0 terms.

## Workflow updates

The agent checks for new stable releases once at session start. Manual check: `python scripts/release_update.py --check`. After explicit approval, use `python scripts/release_update.py --apply vX.Y.Z` with the exact displayed tag. Official Git clones use fast-forward only; edited tracked files, forks, template copies, protected paths and divergent histories are not overwritten. If blocked, review the release separately. No project data, credentials or output is sent to GitHub. Python is optional for CommerceCopyFlow; when absent, check the release page directly.
