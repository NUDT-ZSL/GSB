"""Business error codes (E_xxx) for the dental mesh pool workbench.

The task contract fixes two codes that the acceptance checks rely on:

* ``E_MESH``  - mesh / feature / config-input consistency failure
                (out-of-range face index, vertex-count or feature-dim mismatch).
* ``E_GRAD``  - gradient conservation residual exceeds the declared tolerance.

Additional codes keep the local workbench and CLI behaviour explicit.
"""


E_OK = "E_OK"
E_MESH = "E_MESH"
E_CONFIG = "E_CONFIG"
E_GRAD = "E_GRAD"
E_INPUT = "E_INPUT"
E_WRITE = "E_WRITE"


# Process exit codes kept distinct from the business code strings.
EXIT_CODES = {
    E_OK: 0,
    E_INPUT: 2,
    E_MESH: 3,
    E_CONFIG: 4,
    E_GRAD: 5,
    E_WRITE: 6,
}


CODE_SUMMARY = {
    E_OK: "pipeline ran and all checks passed",
    E_INPUT: "input manifest or data file missing / unreadable",
    E_MESH: "mesh vertices/faces/features inconsistent",
    E_CONFIG: "window or run configuration invalid",
    E_GRAD: "gradient conservation residual above tolerance",
    E_WRITE: "run record could not be written atomically",
}


class WorkbenchError(Exception):
    """Error carrying a stable business code and structured details."""

    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self):
        return {"code": self.code, "message": self.message, "details": self.details}


class MeshValidationError(WorkbenchError):
    def __init__(self, message, details=None):
        super().__init__(E_MESH, message, details)


class ConfigError(WorkbenchError):
    def __init__(self, message, details=None):
        super().__init__(E_CONFIG, message, details)


class GradientConservationError(WorkbenchError):
    def __init__(self, report):
        self.report = report
        violations = report.get("violations", [])
        first = violations[0] if violations else {}
        message = (
            "梯度守恒校验失败：{n} 个偏差窗口，最大残差 {res:.3e} "
            "(容差 {tol:.3e})；首个偏差窗口 W{wid} 池化类型 {pt}，"
            "实测残差 {resid:.3e}".format(
                n=len(violations),
                res=report.get("max_abs_residual", float("nan")),
                tol=report.get("tolerance", float("nan")),
                wid=first.get("window_id", "?"),
                pt=first.get("pool_type", "?"),
                resid=first.get("residual", float("nan")),
            )
        )
        super().__init__(E_GRAD, message, {"conservation": report})
