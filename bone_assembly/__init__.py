"""Offline bone-fragment reassembly analysis kernel.

Public modules:
    config   - configuration loading and defaults
    errors   - business error codes
    geometry - arc-length resampling, curvature, shape context, image contour
    texture  - surface texture signature
    features - per-fragment representation extraction and input validation
    matching - pairwise score fusion and candidate ranking
    fracture - fracture-edge alignment and geometric consistency validation
    templates- bone-part reference template matching
    grouping - assembly groups and low-confidence review
    store    - SQLite versioned local storage and retrieval
    pipeline - full / incremental run orchestration
    incremental - delta planning and incremental-vs-full consistency
    evaluate - acceptance metrics against human truth
    synth    - fixed-seed synthetic fixture generation
    cli      - local entry command
"""

__version__ = "1.0.0"
