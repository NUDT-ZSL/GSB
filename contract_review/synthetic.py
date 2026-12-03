"""Deterministic synthetic contract-page generation.

Each page is a fixed-resolution grayscale image containing body-text line
distractors, a signature frame / horizontal line and a circular seal block.
Seal placement has random jitter, offset and edge-crossing variants; the
signature block may be absent.  Ground-truth boxes, page margins and seal
size priors are recorded alongside the page and are intended for verification
only (never consumed by training or detection).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import Box, Config

SEED_DEFAULT = 20261204

SCENARIO_NORMAL = "normal"
SCENARIO_SEAL_OFFSET = "seal_offset"
SCENARIO_SEAL_OOB = "seal_oob"
SCENARIO_SEAL_OVERTEXT = "seal_overtext"
SCENARIO_SIGNATURE_MISSING = "signature_missing"
SCENARIO_SEAL_MISSING = "seal_missing"

ALL_SCENARIOS = (
    SCENARIO_NORMAL,
    SCENARIO_SEAL_OFFSET,
    SCENARIO_SEAL_OOB,
    SCENARIO_SEAL_OVERTEXT,
    SCENARIO_SIGNATURE_MISSING,
    SCENARIO_SEAL_MISSING,
)

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_TEXT_WORDS = (
    "party", "agrees", "contract", "terms", "conditions", "payment", "delivery",
    "obligations", "rights", "liability", "quality", "schedule", "monthly",
    "invoice", "acceptance", "warranty", "confidential", "governing", "law",
    "signature", "representative", "company", "authorised", "determined",
    "hereby", "shall", "within", "working", "days", "amount", "refund",
    "project", "milestone", "support", "service", "maintenance", "review",
)


@dataclass
class GeneratedPage:
    page_id: str
    image: Image.Image
    meta: dict[str, Any]
    scenario: str


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES if bold else (_FONT_CANDIDATES[0],) + _FONT_CANDIDATES
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (OSError, RuntimeError):
            continue
    return ImageFont.load_default()


def _make_text_line(rng: np.random.Generator) -> str:
    word_count = int(rng.integers(8, 15))
    words = [_TEXT_WORDS[int(rng.integers(0, len(_TEXT_WORDS)))] for _ in range(word_count)]
    line = " ".join(words)
    if rng.random() < 0.35:
        line += f" {int(rng.integers(10, 99))}"
    return line


def _star_points(
    cx: float, cy: float, outer_r: float, inner_r: float, points: int = 5
) -> list[tuple[float, float]]:
    coords: list[tuple[float, float]] = []
    for i in range(points * 2):
        radius = outer_r if i % 2 == 0 else inner_r
        angle = -np.pi / 2 + i * np.pi / points
        coords.append((cx + radius * np.cos(angle), cy + radius * np.sin(angle)))
    return coords


def _draw_seal(
    image: Image.Image,
    cx: int,
    cy: int,
    radius: int,
    rng: np.random.Generator,
    *,
    alpha: int = 255,
) -> None:
    """Draw a circular seal block (outer ring, inner ring, star, tick marks)."""
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    ring_w = max(5, int(round(radius * 0.09)))
    dark = (38, 38, 38, alpha)
    mid = (64, 64, 64, alpha)
    draw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        outline=dark,
        width=ring_w,
    )
    inner_r = int(radius * 0.70)
    draw.ellipse(
        (cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r),
        outline=mid,
        width=2,
    )
    star_r = int(radius * 0.30)
    draw.polygon(
        _star_points(cx, cy, star_r, int(star_r * 0.42)),
        fill=(48, 48, 48, alpha),
    )
    for k in range(22):
        angle = 2.0 * np.pi * k / 22.0 + float(rng.uniform(-0.03, 0.03))
        tick_r = radius * float(rng.uniform(0.80, 0.90))
        tx = cx + tick_r * np.cos(angle)
        ty = cy + tick_r * np.sin(angle)
        dot = max(1, int(radius * 0.028))
        draw.ellipse((tx - dot, ty - dot, tx + dot, ty + dot), fill=(70, 70, 70, alpha))
    rgba = image.convert("RGBA")
    rgba.alpha_composite(overlay)
    image.paste(rgba.convert("L"))


def _draw_signature_block(
    image: Image.Image,
    ref: Box,
    rng: np.random.Generator,
) -> Box:
    """Draw the signature frame + baseline; returns the exact frame box."""
    draw = ImageDraw.Draw(image)
    jx = int(rng.integers(-5, 6))
    jy = int(rng.integers(-5, 6))
    frame = Box(ref.x0 + jx, ref.y0 + jy, ref.x1 + jx, ref.y1 + jy)
    draw.rectangle(frame.as_list(), outline=42, width=2)
    label_font = _load_font(15, bold=True)
    small_font = _load_font(13)
    draw.text((frame.x0 + 14, frame.y0 + 9), "SIGNATURE", fill=52, font=label_font)
    line_y = frame.y1 - 42
    line_x0 = frame.x0 + 46
    line_x1 = frame.x1 - 30
    draw.line((line_x0, line_y, line_x1, line_y), fill=32, width=3)
    draw.text((line_x0, line_y + 9), "Date:", fill=82, font=small_font)
    draw.line(
        (line_x0 + 44, line_y + 17, line_x0 + 150, line_y + 17),
        fill=96,
        width=1,
    )
    return frame


def _sample_seal_placement(
    scenario: str, rng: np.random.Generator, cfg: Config
) -> tuple[int, int, int, int] | None:
    """Return ``(cx, cy, radius, alpha)`` or ``None`` when seal absent."""
    if scenario == SCENARIO_SEAL_MISSING:
        return None

    template = cfg.template
    ref_cx, ref_cy = template.seal_reference.center
    radius = int(rng.integers(cfg.seal_diameter_range[0] // 2 - 8,
                              cfg.seal_diameter_range[1] // 2 + 1))
    radius = int(np.clip(radius, cfg.seal_diameter_range[0] // 2,
                         cfg.seal_diameter_range[1] // 2))
    mx, my = template.margin_x, template.margin_y
    safe = template.safe_rect()

    if scenario == SCENARIO_NORMAL:
        cx = int(ref_cx + rng.integers(-20, 21))
        cy = int(ref_cy + rng.integers(-18, 19))
        alpha = 255
    elif scenario == SCENARIO_SEAL_OFFSET:
        angle = float(rng.uniform(-np.pi * 0.92, -np.pi * 0.08))
        shift = int(rng.integers(74, 108))
        cx = int(ref_cx + shift * np.cos(angle))
        cy = int(ref_cy + shift * np.sin(angle))
        cx = int(np.clip(cx, safe.x0 + radius + 2, safe.x1 - radius - 2))
        cy = int(np.clip(cy, safe.y0 + radius + 2, safe.y1 - radius - 2))
        alpha = 255
    elif scenario == SCENARIO_SEAL_OOB:
        side = str(rng.choice(["left", "bottom"]))
        if side == "left":
            cx = int(mx + 0.35 * radius)
            cy = int(ref_cy + rng.integers(-10, 11))
        else:
            cx = int(ref_cx + rng.integers(-10, 11))
            cy = int(cfg.height - my - 0.35 * radius)
        alpha = 255
    elif scenario == SCENARIO_SEAL_OVERTEXT:
        cx = int(rng.integers(150, 760))
        cy = int(rng.integers(280, 680))
        alpha = 205
    else:  # pragma: no cover - defensive
        cx, cy, alpha = int(ref_cx), int(ref_cy), 255

    cx = int(np.clip(cx, radius + 2, cfg.width - radius - 2))
    cy = int(np.clip(cy, radius + 2, cfg.height - radius - 2))
    return cx, cy, radius, alpha


def render_page(
    page_id: str,
    scenario: str,
    cfg: Config | None = None,
    *,
    page_seed: int | None = None,
) -> GeneratedPage:
    """Render one page deterministically from ``page_seed``."""
    cfg = cfg or Config()
    if scenario not in ALL_SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    if page_seed is None:
        page_seed = (cfg.seed + abs(hash(page_id)) % 100_000) % (2**31)
    rng = np.random.default_rng(int(page_seed))

    image = Image.new("L", (cfg.width, cfg.height), 248)
    draw = ImageDraw.Draw(image)
    body_font = _load_font(17)

    # Body text-line distractors, kept inside the body band y in [205, 780].
    y = 205
    while y < 780:
        text = _make_text_line(rng)
        x = int(92 + rng.integers(0, 46))
        gray = int(rng.integers(58, 108))
        draw.text((x, y), text, fill=gray, font=body_font)
        y += int(rng.integers(27, 35))

    template = cfg.template
    signature_box: Box | None = None
    if scenario != SCENARIO_SIGNATURE_MISSING:
        signature_box = _draw_signature_block(image, template.signature_reference, rng)

    seal_info = _sample_seal_placement(scenario, rng, cfg)
    seal_box: Box | None = None
    if seal_info is not None:
        cx, cy, radius, alpha = seal_info
        _draw_seal(image, cx, cy, radius, rng, alpha=alpha)
        seal_box = Box(cx - radius, cy - radius, cx + radius, cy + radius)

    meta: dict[str, Any] = {
        "page_id": page_id,
        "width": cfg.width,
        "height": cfg.height,
        "mode": "L",
        "page_seed": int(page_seed),
        "seed": cfg.seed,
        "scenario": scenario,
        "labels": {
            "seal": int(seal_box is not None),
            "signature": int(signature_box is not None),
        },
        "ground_truth": {
            "seal": (
                {
                    "box": seal_box.as_list(),
                    "center": list(seal_box.center),
                    "radius": seal_box.width // 2,
                    "scenario": scenario,
                }
                if seal_box is not None
                else None
            ),
            "signature": (
                {
                    "box": signature_box.as_list(),
                    "center": list(signature_box.center),
                    "scenario": scenario,
                }
                if signature_box is not None
                else None
            ),
        },
        "priors": {
            "margin_x": template.margin_x,
            "margin_y": template.margin_y,
            "seal_diameter_range": list(cfg.seal_diameter_range),
            "seal_aspect_range": list(cfg.seal_aspect_range),
            "signature_aspect_range": list(cfg.signature_aspect_range),
        },
        "template_version": template.version,
    }
    return GeneratedPage(page_id=page_id, image=image, meta=meta, scenario=scenario)


def write_page_bundle(page_dir: str | Path, page: GeneratedPage) -> Path:
    page_dir = Path(page_dir)
    page_dir.mkdir(parents=True, exist_ok=True)
    image_path = page_dir / "page.png"
    page.image.save(image_path, format="PNG")
    (page_dir / "page.json").write_text(
        json.dumps(page.meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return page_dir


def iter_page_dirs(split_dir: str | Path) -> list[Path]:
    """Return ``pages/<page_id>`` directories under a split directory."""
    split_dir = Path(split_dir)
    pages_root = split_dir / "pages"
    if pages_root.is_dir():
        return sorted(p for p in pages_root.iterdir() if p.is_dir())
    return sorted(p for p in split_dir.iterdir() if p.is_dir() and (p / "page.json").exists())


def _train_scenario_schedule(n: int, rng: np.random.Generator) -> list[str]:
    weights = {
        SCENARIO_NORMAL: 30,
        SCENARIO_SEAL_OFFSET: 12,
        SCENARIO_SEAL_OOB: 12,
        SCENARIO_SEAL_OVERTEXT: 12,
        SCENARIO_SIGNATURE_MISSING: 15,
        SCENARIO_SEAL_MISSING: 15,
    }
    scenarios = list(weights.keys())
    probs = np.array([weights[s] for s in scenarios], dtype=float)
    probs /= probs.sum()
    return [scenarios[int(rng.choice(len(scenarios), p=probs))] for _ in range(n)]


def _batch_scenario_schedule(n: int) -> list[str]:
    """Stratified schedule guaranteeing every acceptance scenario appears."""
    base = [
        SCENARIO_NORMAL,
        SCENARIO_NORMAL,
        SCENARIO_NORMAL,
        SCENARIO_NORMAL,
        SCENARIO_SEAL_OFFSET,
        SCENARIO_SEAL_OFFSET,
        SCENARIO_SEAL_OOB,
        SCENARIO_SEAL_OOB,
        SCENARIO_SEAL_OVERTEXT,
        SCENARIO_SEAL_OVERTEXT,
        SCENARIO_SIGNATURE_MISSING,
        SCENARIO_SIGNATURE_MISSING,
        SCENARIO_SEAL_MISSING,
    ]
    schedule = [base[i % len(base)] for i in range(n)]
    return schedule


def generate_dataset(
    out_dir: str | Path,
    *,
    seed: int = SEED_DEFAULT,
    train_n: int = 64,
    batch_n: int = 36,
    incoming_n: int = 1,
    cfg: Config | None = None,
) -> dict[str, Any]:
    """Generate the full train/batch/incoming dataset tree."""
    cfg = cfg or Config(seed=seed)
    cfg = Config(**{**cfg.to_dict(), "seed": seed}) if cfg.seed != seed else cfg
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    master = np.random.default_rng(seed)
    train_schedule = _train_scenario_schedule(train_n, master)
    batch_schedule = _batch_scenario_schedule(batch_n)
    incoming_schedule = [SCENARIO_NORMAL for _ in range(incoming_n)]

    manifest: dict[str, Any] = {
        "seed": seed,
        "config": cfg.to_dict(),
        "splits": {"train": [], "batch": [], "incoming": []},
    }

    def _emit(split: str, index: int, scenario: str, code: int) -> str:
        page_id = f"P-{split.upper()}-{index:03d}"
        page_seed = int(np.random.SeedSequence([seed, code, index]).generate_state(1)[0]) % (2**31)
        page = render_page(page_id, scenario, cfg, page_seed=page_seed)
        page_dir = out / split / "pages" / page_id
        write_page_bundle(page_dir, page)
        manifest["splits"][split].append(page_id)
        return page_id

    for i, scenario in enumerate(train_schedule):
        _emit("train", i, scenario, 11)
    for i, scenario in enumerate(batch_schedule):
        _emit("batch", i, scenario, 23)
    for i, scenario in enumerate(incoming_schedule):
        _emit("incoming", i, scenario, 37)

    (out / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest
