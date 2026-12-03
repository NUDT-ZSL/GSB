"""Road inspection missing-frame completion workbench.

Modules:
    errors: business error codes and the BusinessError exception.
    config: filesystem paths and tunable completion parameters.
    imaging: deterministic image statistics and lightweight CV helpers.
    render: parametric deterministic road-scene renderer (generator + decoder).
    generator: deterministic video / mask / truth bundle generator.
    flow: pipeline optical flow (pyramid Lucas-Kanade).
    reference_flow: independent reference optical flow (full-search block match).
    detect: missing-segment boundary localization from diff + sharpness scores.
    features: appearance descriptors and reference motion extraction.
    fuse: condition latent fusion, step propagation and latent decoding.
    score: per-frame direction / texture scoring and verdict.
    store: dataset bundle and persistent JSON index.
    pipeline: end-to-end orchestration, reproducibility and cross-check.
    main: FastAPI business interface loaded by uvicorn.
"""

__version__ = "1.0.0"
