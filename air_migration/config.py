from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


LABELS = ("good", "light", "heavy")
LABEL_CN = {"good": "优良", "light": "轻度", "heavy": "重度"}
LABEL_CODE = {name: index for index, name in enumerate(LABELS)}
CODE_LABEL = {index: name for name, index in LABEL_CODE.items()}
HEAVY = LABEL_CODE["heavy"]

POLLUTANT_FEATURES = (
    "pm25",
    "pm10",
    "so2",
    "no2",
    "co",
    "o3",
    "nox",
)

METEOROLOGY_FEATURES = (
    "temperature",
    "humidity",
    "wind_speed",
    "wind_direction",
    "pressure",
    "precipitation",
    "visibility",
    "rain_flag",
)

COMMON_CALIBRATION_FEATURES = (
    "calib_gain",
    "calib_offset",
    "calib_drift",
    "calib_residual",
)

COMMON_FEATURES = (
    *POLLUTANT_FEATURES,
    *METEOROLOGY_FEATURES,
    *COMMON_CALIBRATION_FEATURES,
)

FEATURE_GROUP = {}
for name in POLLUTANT_FEATURES:
    FEATURE_GROUP[name] = "pollutant"
for name in METEOROLOGY_FEATURES:
    FEATURE_GROUP[name] = "meteorology"
for name in COMMON_CALIBRATION_FEATURES:
    FEATURE_GROUP[name] = "common_calibration"

DECLARED_DRIFT_HARD_CAP = 0.25
DECLARED_DRIFT_MODERATE_CAP = 0.12

STRICT = {
    "heavy_recall": 0.78,
    "macro_f1": 0.72,
    "min_class_recall": 0.55,
    "source_macro_f1": 0.75,
    "source_target_macro_gap": 0.10,
}

DIRECT = {
    "macro_f1": 0.72,
    "heavy_recall": 0.75,
}

SPARSE = {
    "heavy_recall": 0.70,
    "macro_f1": 0.65,
    "train_n_min": 100,
    "train_n_max": 200,
    "missing_rate": 0.20,
}

SUFFICIENT = {
    "n_min": 600,
    "n_max": 800,
    "heavy_recall": 0.78,
    "macro_f1": 0.72,
    "source_target_macro_gap": 0.07,
}

RESOURCE = {
    "strict_elapsed_seconds": 720.0,
    "strict_rss_mib": 700.0,
    "relaxed_elapsed_seconds": 1200.0,
    "relaxed_rss_mib": 520.0,
}


@dataclass(frozen=True)
class StationSpec:
    station_id: str
    station_type: str
    n_labeled_total: int
    n_train: int
    n_holdout: int
    n_unlabeled: int
    shift_profile: str
    extra_columns: tuple[str, ...] = ()
    seed: int = 20261212


STATION_SPECS: tuple[StationSpec, ...] = (
    StationSpec(
        "URB-A",
        "city",
        760,
        570,
        190,
        42000,
        "city_stable",
        (),
        17501,
    ),
    StationSpec(
        "IND-B",
        "industrial",
        680,
        510,
        170,
        36000,
        "industrial_moderate_calibration",
        (
            "indb_zero_adj",
            "indb_span_gain",
            "indb_linearity",
            "indb_temp_coef",
        ),
        17502,
    ),
    StationSpec(
        "IND-C",
        "industrial",
        280,
        210,
        70,
        24000,
        "industrial_severe_calibration",
        (
            "indc_zero_adj",
            "indc_span_gain",
            "indc_linearity",
            "indc_humidity_coef",
        ),
        17503,
    ),
    StationSpec(
        "IND-D",
        "industrial",
        120,
        100,
        20,
        20000,
        "industrial_unavailable_small",
        (
            "indd_zero_adj",
            "indd_span_gain",
            "indd_linearity",
            "indd_humidity_coef",
        ),
        17504,
    ),
)

SOURCE_STATION_SPECS: tuple[dict[str, object], ...] = (
    {"station_id": "SRC-CITY-01", "station_type": "city", "n": 34000, "shift": "source_city"},
    {"station_id": "SRC-CITY-02", "station_type": "city", "n": 28000, "shift": "source_city"},
    {"station_id": "SRC-IND-01", "station_type": "industrial", "n": 26000, "shift": "source_industrial_mild"},
    {"station_id": "SRC-IND-02", "station_type": "industrial", "n": 20000, "shift": "source_industrial_mild"},
    {"station_id": "SRC-MIX-03", "station_type": "mixed", "n": 12000, "shift": "source_mixed"},
)

SOURCE_TOTAL = sum(int(item["n"]) for item in SOURCE_STATION_SPECS)
SOURCE_HOLDOUT_FRACTION = 0.20


@dataclass
class Paths:
    root: Path
    data_dir: Path = field(default_factory=lambda: Path("data"))
    output_dir: Path = field(default_factory=lambda: Path("artifacts/air_migration"))
    model_dir: Path = field(default_factory=lambda: Path("artifacts/air_migration/models"))
    prediction_dir: Path = field(default_factory=lambda: Path("artifacts/air_migration/predictions"))
    db_path: Path | None = None
    registry_path: Path | None = None

    @classmethod
    def from_root(cls, root: Path | str | None = None) -> "Paths":
        root_path = Path(root or Path.cwd()).resolve()
        paths = cls(root=root_path)
        paths.data_dir = root_path / "data"
        paths.output_dir = root_path / "artifacts" / "air_migration"
        paths.model_dir = paths.output_dir / "models"
        paths.prediction_dir = paths.output_dir / "predictions"
        paths.db_path = paths.data_dir / "air_monitoring.sqlite3"
        paths.registry_path = paths.model_dir / "model_registry.sqlite3"
        return paths

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.prediction_dir.mkdir(parents=True, exist_ok=True)
