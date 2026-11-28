# Installation

Supported target: Windows 10/11 x64, NVIDIA GPU, compatible CUDA driver, approximately 36 GiB free for a fresh environment and cache (excluding input/output media). Use a local disk checkout.

Install prerequisites from their official sources:

- [Python 3.11 x64](https://www.python.org/downloads/windows/) (include Python launcher if offered)
- [FFmpeg](https://ffmpeg.org/download.html) (ffmpeg and ffprobe on PATH; libx264 and aac encoders)
- [Codex CLI](https://developers.openai.com/codex/cli/) and a configured model account; verify `codex --version` and sign in using its supported flow
- NVIDIA driver; `nvidia-smi` must report the GPU

From the clone directory run:

```powershell
.\scripts\install.ps1 -PythonLauncher "C:\Path\To\Python311\python.exe"
```

If the official Python launcher can locate Python 3.11 or the approved portable runtime is present, the explicit path may be omitted. The installer creates isolated environments with pinned hashes, warms the configured models, starts the local API, and runs the GPU doctor. Installation is complete only after the current-host receipt passes. Initial model and dependency downloads require internet. No CPU fallback is advertised. Consult the provider terms before using externally downloaded models.

See [项目接入指令.txt](../项目接入指令.txt) for the detailed current setup/doctor contract. Use a separate media folder for each product.
