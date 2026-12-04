"""Offline legal-aid consultation recording review toolkit.

Modules
-------
dictionary        : controlled pronunciation dictionary (Chinese pinyin phone inventory)
wavio             : deterministic 16-bit PCM WAV reader/writer with embedded metadata chunk
phoneme_model     : parametric standard phoneme templates / synthetic speech model
channels          : telephone narrowband / desktop mic / compressed network channel simulation
sample_builder    : fixed-seed multi-channel batch constructor
features          : framing, MFCC, spectral centroid/rolloff/ZCR and channel-group CMN
embeddings        : fixed-dimension pooled L2-normalized speaker embeddings
reference_scorer  : independent uncompensated simplified cosine scorer
aligner           : Viterbi forced alignment with silence/pause/insertion states
phoneme_check     : template posterior scoring and substitution/omission/ambiguity detection
validate          : whole-batch input validation with locatable errors
report            : administrator report aggregation (JSON/Markdown/CSV + filters)
pipeline          : end-to-end orchestration
acceptance        : acceptance checks against embedded labels and anomaly fixtures
cli               : command line entry point
"""

__version__ = "1.0.0"

PLOSIVE_PHONES = frozenset({"b", "p", "d", "t", "g", "k"})

ERROR_KINDS = ("substitution", "omission", "ambiguous")
VERDICTS = ("accept", "manual_review", "reject")
