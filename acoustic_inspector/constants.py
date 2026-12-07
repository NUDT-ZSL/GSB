"""Shared numeric definitions for the acoustic inspection pipeline.

These constants are the single source of truth for the map grid, the
multi-scale response definition, the adjacency rule and the spectral
similarity scoring.  The independent reference locator imports the same
constants so both implementations compute comparable scores.
"""

THIRD_OCTAVE_BANDS_HZ = (
    50, 63, 80, 100, 125, 160, 200, 250, 315, 400,
    500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000,
)
N_BANDS = len(THIRD_OCTAVE_BANDS_HZ)

# Material resonance reference: centre frequency (Hz) of the narrowband
# resonance bump used as the material spectral reference.
MATERIAL_RESONANCE_HZ = {
    "glass": 250,
    "gypsum_board": 125,
    "wood_panel": 200,
    "steel_panel": 630,
    "concrete": 80,
}

# Registered acoustic map grid.
GRID_RESOLUTION_M = 0.1

# Local contrast normalisation: the room-scale background is estimated
# with a gaussian of this sigma (metres) and removed; the residual is
# scaled by the global MAD of the residual field.
BACKGROUND_SIGMA_M = 2.5
MAD_FLOOR = 0.05

# Multi-scale blob response sigmas (metres); the response at each scale
# is the difference of gaussians DoG(s) = G(s) - G(1.6 s).
MULTISCALE_SIGMAS_M = (0.15, 0.3, 0.6)
DOG_RATIO = 1.6

# Detection threshold on the normalised multi-scale response.
DETECTION_THRESHOLD = 0.7
MIN_REGION_PIXELS = 4

# Geometric adjacency rule: a component is a candidate when the region
# centre lies within ADJACENCY_MAX_DIST_M of the component polygon.
ADJACENCY_MAX_DIST_M = 1.0
GEO_SCORE_SCALE_M = 0.4
# Two candidates whose adjacency distances differ by less than this are
# treated as a boundary case with uncertain attribution.
BOUNDARY_DIST_EPS_M = 0.15

# Score = W_GEO * exp(-d / GEO_SCORE_SCALE_M) + W_SPEC * cos_sim.
W_GEO = 0.5
W_SPEC = 0.5

# Cause ranking confidence.
CONFIDENCE_THRESHOLD = 0.45
RANK_MARGIN = 0.08

# Evaluation: a plan location is covered when it lies within this distance
# of a measurement point; detections outside coverage are unverifiable.
COVERAGE_RADIUS_M = 0.9
MATCH_CENTER_TOL_M = 0.8


def material_reference_spectrum(material):
    """Unit-less narrowband reference vector for a material (length N_BANDS)."""
    import math

    centre = MATERIAL_RESONANCE_HZ[material]
    idx = min(range(N_BANDS), key=lambda i: abs(THIRD_OCTAVE_BANDS_HZ[i] - centre))
    return tuple(math.exp(-0.5 * ((b - idx) / 1.0) ** 2) for b in range(N_BANDS))
