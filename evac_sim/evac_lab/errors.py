"""Error codes returned by the kernel.

E_SCHEMA   - required field missing or wrong type
E_RANGE    - value out of legal range (non-finite, off-grid, illegal height)
E_CONFLICT - assignment cannot be arbitrated
"""


class SimError(Exception):
    code = "E_SIM"

    def __init__(self, field=None, detail="", contesting=None):
        self.field = field
        self.detail = detail
        self.contesting = list(contesting or [])
        msg = self.code
        if field:
            msg += f" field={field}"
        if detail:
            msg += f" {detail}"
        super().__init__(msg)


class SchemaError(SimError):
    code = "E_SCHEMA"


class RangeError(SimError):
    code = "E_RANGE"


class ConflictError(SimError):
    code = "E_CONFLICT"
