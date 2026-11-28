# Release validation

Local Windows x64 controller validation: 158 cases executed, 156 passed, 0 failures, 2 skipped due to environment-specific fixtures. The strict Controller Python dependency probe passed, and all five wheelhouse artifacts matched the manifest SHA-256. The Windows PID liveness regression checks that the controller never uses a signal to probe Windows processes.

Synthetic media smoke: three source-bound Hook/Product/CTA clips, FFmpeg assembly, BGM mixing and idempotent resume passed. Final MP4: 1080 x 1920, H.264/AAC, 9.04 seconds, 2,573,581 bytes. The local receipt is outputs/synthetic-release-smoke/receipt.json. Generated media and receipts are excluded from version control.

GPU setup, actual SenseVoice ASR, GPU separation and Codex semantic worker execution remain separate release gates; the deterministic smoke does not establish model-powered end-to-end acceptance. The CI job is for Controller contracts and does not claim GPU acceptance. GitHub CI has not yet been executed.
