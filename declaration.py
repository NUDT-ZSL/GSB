"""Release declaration parsing and validation.

Invalid declarations are rejected with business code E_STAGE_DECL,
pointing at the offending stage (stage_id is None for declaration-level
errors).
"""

E_STAGE_DECL = "E_STAGE_DECL"

_REQUIRED_FIELDS = ("service", "from_version", "to_version", "protection_ratio", "stages")


class DeclarationError(Exception):
    """Invalid release declaration; carries business code and stage id."""

    def __init__(self, stage_id, message):
        self.code = E_STAGE_DECL
        self.stage_id = stage_id
        self.message = message
        super().__init__("%s stage=%s: %s" % (E_STAGE_DECL, stage_id, message))


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_declaration(decl):
    """Validate a release declaration and return a normalized copy.

    Rules:
    - required fields present;
    - protection_ratio within [0, 100];
    - stage ids unique, traffic_percent within (0, 100],
      min_stable_ticks a non-negative integer;
    - cumulative traffic_percent never exceeds 100 (reported at the
      stage where the overflow happens).
    """
    if not isinstance(decl, dict):
        raise DeclarationError(None, "declaration must be a JSON object")
    for field in _REQUIRED_FIELDS:
        if field not in decl:
            raise DeclarationError(None, "missing required field: %s" % field)

    protection = decl["protection_ratio"]
    if not _is_number(protection) or not 0 <= protection <= 100:
        raise DeclarationError(None, "protection_ratio %r out of range [0, 100]" % (protection,))

    stages = decl["stages"]
    if not isinstance(stages, list) or not stages:
        raise DeclarationError(None, "stages must be a non-empty list")

    seen_ids = set()
    cumulative = 0.0
    normalized = []
    for index, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise DeclarationError(None, "stage #%d must be an object" % index)
        stage_id = stage.get("id")
        if not isinstance(stage_id, str) or not stage_id:
            raise DeclarationError(None, "stage #%d missing id" % index)
        if stage_id in seen_ids:
            raise DeclarationError(stage_id, "duplicated stage id")
        seen_ids.add(stage_id)

        percent = stage.get("traffic_percent")
        if not _is_number(percent) or not 0 < percent <= 100:
            raise DeclarationError(stage_id, "traffic_percent %r out of range (0, 100]" % (percent,))

        min_stable = stage.get("min_stable_ticks")
        if not isinstance(min_stable, int) or isinstance(min_stable, bool) or min_stable < 0:
            raise DeclarationError(
                stage_id, "min_stable_ticks %r must be a non-negative integer" % (min_stable,)
            )

        cumulative += percent
        if cumulative > 100:
            raise DeclarationError(
                stage_id,
                "cumulative traffic_percent %.6g exceeds 100 at this stage" % cumulative,
            )
        normalized.append(
            {"id": stage_id, "traffic_percent": percent, "min_stable_ticks": min_stable}
        )

    result = dict(decl)
    result["stages"] = normalized
    result["cumulative_percent"] = cumulative
    return result
