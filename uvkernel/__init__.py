"""UVKernel: local, reproducible underwater training-video analysis kernel.

Pipeline stages (all offline, NumPy + stdlib only):

1. ``generator``  - fixed-seed synthetic underwater sequence + analytic truth
2. ``flow``        - deterministic dense integer optical flow + confidence
3. ``layers``      - flow-consistency / texture clustering into 3 motion layers
4. ``trajectories``- mask-constrained hand / torso joint tracking
5. ``gesture``     - gesture phase segmentation + activity timeline
6. ``metrics``     - AEPE, layer agreement, over-threshold frame list
7. ``records``     - readable result records with readback verification
8. ``pipeline``    - one-call orchestration and CLI entry point
"""

__version__ = "1.0.0"

LAYER_BACKGROUND = 0
LAYER_PARTICLE = 1
LAYER_DIVER = 2

LAYER_IDS = {
    "background": LAYER_BACKGROUND,
    "particle": LAYER_PARTICLE,
    "diver": LAYER_DIVER,
}

LAYER_NAMES = {v: k for k, v in LAYER_IDS.items()}
