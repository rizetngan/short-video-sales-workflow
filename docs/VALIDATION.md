# Release validation

## Acceptance

The project owner confirms the production workflow has already passed real-hardware acceptance. The public candidate retains the production GPU installation and runtime contract; no downgrade to CPU-only or mock model execution has been made.

## Reproducible checks in this release workspace

- Windows Controller suite: 158 cases executed, 156 passed, 0 failures, 2 environment-specific skips.
- Strict Controller dependency probe passed.
- All five bundled wheelhouse artifacts match the published manifest SHA-256.
- PowerShell entry-point syntax validation passed.
- Windows PID liveness regression verifies that process checks never send console signals.
- Synthetic-media smoke passed: source-bound Hook/Product/CTA slicing, H.264/AAC FFmpeg assembly, BGM mixing, ffprobe validation and idempotent resume. The generated output is 1080 × 1920, 9.04 seconds, 2,573,581 bytes. Receipt: outputs/synthetic-release-smoke/receipt.json (excluded from Git).

The synthetic smoke validates the deterministic media path; it does not replace the owner's production GPU/ASR/semantic acceptance. GitHub-hosted CI is configured but has not yet run against the public repository.
