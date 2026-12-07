"""Offline room-acoustics inspection analysis components.

Pipeline stages:
  generator          -> fixed-seed synthetic acoustic survey maps (req 8)
  registration       -> array-to-plan registration + 2D acoustic maps (req 1)
  detection          -> defect candidate regions on the maps (req 2)
  matching           -> region-to-component candidate matching (req 3)
  cause_ranking      -> cause ranking + retest suggestions (req 4)
  evaluation         -> ground-truth verification (req 5)
  reference_locator  -> independent cross-check locator (req 6)
  storage            -> SQLite persistence and readback (req 7)
"""

__version__ = "0.1.0"
