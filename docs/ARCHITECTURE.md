# Architecture

The controller owns state, validation and execution. Codex CLI workers produce only the requested semantic artifacts. SenseVoice performs local transcription and FFmpeg handles media operations.

```mermaid
flowchart TD
    A[Input videos] --> B[SenseVoice TXT and SRT]
    B --> C[Clean copy and extract pre-roll]
    C --> D[GPU vocal separation]
    D --> E[Agent: Hook / Product / CTA]
    E --> F[Source-bound clipping and asset library]
    F --> G[Agent: semantic graph and bridge candidates]
    G --> H[Controller: coverage, overlap and capacity]
    H --> I{Choose bridge count}
    I --> J[Editable Word and bridge list]
    J --> K{Prepare bridge footage and BGM}
    K --> L[Agent: final semantic review]
    L --> M[Controller: exact manifest and FFmpeg]
    M --> N[MP4 outputs and audit log]
```

Semantic graph relationships are direct, bridge or unrelated. The controller derives feasible ordered hook combinations, applies the existing 60% core-duration overlap threshold, and validates the final Word hash. Candidate selection is deterministic with limited local improvement; no claim of global mathematical optimality.
