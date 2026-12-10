#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def histogram_intersection(left: Image.Image, right: Image.Image) -> float:
    left_hist = left.convert("RGB").histogram()
    right_hist = right.convert("RGB").histogram()
    total = 0
    for channel in range(3):
        lh = left_hist[channel * 256:(channel + 1) * 256]
        rh = right_hist[channel * 256:(channel + 1) * 256]
        total += sum(min(a, b) for a, b in zip(lh, rh))
    pixels = left.width * left.height
    return total / max(1, pixels * 3)


def mean_abs_distance(left: Image.Image, right: Image.Image) -> float:
    left_rgb = left.convert("RGB").resize(right.size, Image.Resampling.BILINEAR)
    right_rgb = right.convert("RGB")
    lp = list(left_rgb.getdata())
    rp = list(right_rgb.getdata())
    total = 0
    for (lr, lg, lb), (rr, rg, rb) in zip(lp, rp):
        total += abs(lr - rr) + abs(lg - rg) + abs(lb - rb)
    return total / max(1, len(lp) * 3 * 255)


def red_glyph_metrics(crop: Image.Image) -> dict:
    rgb = crop.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    red_pixels = 0
    min_x, min_y = width, height
    max_x = max_y = -1
    for y in range(height):
        for x in range(width):
            r, g, b = pixels[x, y]
            if r > 125 and r - g > 45 and r - b > 35 and g < 135 and b < 135:
                red_pixels += 1
                min_x = min(min_x, x)
                max_x = max(max_x, x)
                min_y = min(min_y, y)
                max_y = max(max_y, y)
    ratio = red_pixels / max(1, width * height)
    span_x = (max_x - min_x + 1) / max(1, width) if red_pixels else 0
    span_y = (max_y - min_y + 1) / max(1, height) if red_pixels else 0
    return {"redPixels": red_pixels, "redRatio": round(ratio, 5), "spanX": round(span_x, 3), "spanY": round(span_y, 3)}


def crop_rect(image: Image.Image, rect: dict, pad: int = 2) -> Image.Image:
    left = max(0, int(round(rect["x"])) - pad)
    top = max(0, int(round(rect["y"])) - pad)
    right = min(image.width, int(round(rect["x"] + rect["width"])) + pad)
    bottom = min(image.height, int(round(rect["y"] + rect["height"])) + pad)
    return image.crop((left, top, right, bottom))


def analyze_card(frame: Image.Image, card: dict, frame_ms: float) -> dict:
    image_crop = crop_rect(frame, card["imageRect"])
    expected_path = Path(card["assetPath"])
    expected = Image.open(expected_path).convert("RGB")
    expected_resized = expected.resize(image_crop.size, Image.Resampling.LANCZOS)
    mad = mean_abs_distance(image_crop, expected_resized)
    hist = histogram_intersection(image_crop, expected_resized)
    pixels = image_crop.convert("RGB").getdata()
    saturated = 0
    for r, g, b in pixels:
        if max(r, g, b) - min(r, g, b) > 28 and not (r > 215 and g > 205 and b > 190):
            saturated += 1
    saturation_ratio = saturated / max(1, image_crop.width * image_crop.height)
    image_ready = mad <= 0.12 and hist >= 0.55 and saturation_ratio >= 0.12

    price_crop = crop_rect(frame, card["priceRect"], pad=4)
    price = red_glyph_metrics(price_crop)
    price_ready = price["redPixels"] >= 70 and price["spanX"] >= 0.30 and price["spanY"] >= 0.34 and price["redRatio"] >= 0.018
    return {
        "frameMs": round(frame_ms, 1),
        "imageMad": round(mad, 4),
        "imageHistIntersection": round(hist, 4),
        "saturationRatio": round(saturation_ratio, 4),
        "imageReady": image_ready,
        "priceReady": price_ready,
        **{f"price_{key}": value for key, value in price.items()},
    }


def make_contact_sheet(frames: list[dict], records_by_seq: dict[int, dict], output: Path, scenario: str) -> Path:
    selected = []
    if frames:
        count = min(12, len(frames))
        indexes = [round(i * (len(frames) - 1) / max(1, count - 1)) for i in range(count)]
        selected = [frames[i] for i in sorted(set(indexes))]
    thumb_w = 280
    thumb_h = 500
    label_h = 54
    columns = 4
    rows = max(1, (len(selected) + columns - 1) // columns)
    sheet = Image.new("RGB", (columns * thumb_w, rows * (thumb_h + label_h)), (248, 244, 236))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
        small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
    except Exception:
        font = ImageFont.load_default()
        small = font
    for index, frame_meta in enumerate(selected):
        seq = frame_meta["seq"]
        record = records_by_seq.get(seq, {})
        image = Image.open(frame_meta["file"]).convert("RGB")
        image.thumbnail((thumb_w - 12, thumb_h - 12), Image.Resampling.LANCZOS)
        x = (index % columns) * thumb_w + 6
        y = (index // columns) * (thumb_h + label_h) + 6
        sheet.paste(image, (x + (thumb_w - image.width) // 2, y))
        status = "READY" if record.get("allReady") else "PENDING"
        color = (23, 63, 53) if record.get("allReady") else (150, 70, 50)
        draw.text((x + 4, y + thumb_h + 4), f"{scenario} #{seq} {frame_meta.get('captureMs', 0):.0f}ms", fill=(30, 30, 30), font=small)
        draw.text((x + 4, y + thumb_h + 26), status, fill=color, font=font)
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, "JPEG", quality=82)
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames-meta", required=True)
    parser.add_argument("--layout", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--contact-sheet", required=True)
    parser.add_argument("--key-frame-dir", required=True)
    args = parser.parse_args()

    meta = json.loads(Path(args.frames_meta).read_text(encoding="utf-8"))
    layout = json.loads(Path(args.layout).read_text(encoding="utf-8"))
    frames = meta["frames"]
    nav_node_ms = float(meta.get("navNodeMs", 0))
    card_results: dict[str, dict] = {}
    frame_records: dict[int, dict] = {}

    for frame in frames:
        frame_path = Path(frame["file"])
        with Image.open(frame_path) as opened:
            frame_image = opened.convert("RGB")
        capture_ms = (float(frame.get("nodeBeforeMs", 0)) + float(frame.get("nodeAfterMs", 0))) / 2 - nav_node_ms
        frame["captureMs"] = max(0, capture_ms)
        frame_ready_count = 0
        for card in layout["cards"]:
            result = analyze_card(frame_image, card, frame["captureMs"])
            card_id = card["id"]
            bucket = card_results.setdefault(card_id, {"frames": [], "imageFirst": None, "priceFirst": None})
            bucket["frames"].append({"seq": frame["seq"], **result})
            if result["imageReady"] and bucket["imageFirst"] is None:
                bucket["imageFirst"] = {"seq": frame["seq"], "ms": round(frame["captureMs"], 1), **{k: result[k] for k in ("imageMad", "imageHistIntersection", "saturationRatio")}}
            if result["priceReady"] and bucket["priceFirst"] is None:
                bucket["priceFirst"] = {"seq": frame["seq"], "ms": round(frame["captureMs"], 1), "redPixels": result["price_redPixels"], "redRatio": result["price_redRatio"]}
            if result["imageReady"] and result["priceReady"]:
                frame_ready_count += 1
        frame_records[frame["seq"]] = {"allReady": frame_ready_count == len(layout["cards"]), "readyCards": frame_ready_count}

    summary_cards = {}
    earliest_visible_seq = None
    for card_id, bucket in card_results.items():
        image_ms = bucket["imageFirst"]["ms"] if bucket["imageFirst"] else None
        price_ms = bucket["priceFirst"]["ms"] if bucket["priceFirst"] else None
        visible_ms = max(value for value in (image_ms, price_ms) if value is not None) if image_ms is not None and price_ms is not None else None
        summary_cards[card_id] = {
            "imageFirstVisible": bucket["imageFirst"],
            "priceFirstVisible": bucket["priceFirst"],
            "cardVisibleMs": visible_ms,
            "sampleScores": bucket["frames"][:24],
        }
        if visible_ms is not None and (earliest_visible_seq is None or visible_ms < summary_cards.get("_earliest", {}).get("ms", float("inf"))):
            earliest_visible_seq = next((f["seq"] for f in frames if abs(f["captureMs"] - visible_ms) < 80), None)

    all_visible_times = [card["cardVisibleMs"] for card in summary_cards.values() if card["cardVisibleMs"] is not None]
    all_cards_visible_ms = max(all_visible_times) if len(all_visible_times) == len(summary_cards) else None
    first_image_ms = max((card["imageFirstVisible"]["ms"] for card in summary_cards.values() if card["imageFirstVisible"]), default=None)
    first_price_ms = max((card["priceFirstVisible"]["ms"] for card in summary_cards.values() if card["priceFirstVisible"]), default=None)

    contact = make_contact_sheet(frames, frame_records, Path(args.contact_sheet), meta.get("scenario", "scenario"))
    key_dir = Path(args.key_frame_dir)
    key_dir.mkdir(parents=True, exist_ok=True)
    key_frame_path = None
    if all_cards_visible_ms is not None:
        candidates = [frame for frame in frames if frame["captureMs"] >= all_cards_visible_ms - 80]
        if candidates:
            chosen = candidates[0]
            key_frame_path = key_dir / f"{meta.get('scenario', 'scenario')}-visual-first.jpg"
            shutil.copy2(chosen["file"], key_frame_path)
    first_frame_path = key_dir / f"{meta.get('scenario', 'scenario')}-first-capture.jpg"
    if frames:
        shutil.copy2(frames[0]["file"], first_frame_path)

    output = {
        "scenario": meta.get("scenario"),
        "frameCount": len(frames),
        "allCardsVisibleMs": all_cards_visible_ms,
        "maxImageFirstVisibleMs": first_image_ms,
        "maxPriceFirstVisibleMs": first_price_ms,
        "detected": all_cards_visible_ms is not None,
        "cards": summary_cards,
        "contactSheet": str(contact),
        "keyFrame": str(key_frame_path) if key_frame_path else None,
        "firstCapture": str(first_frame_path),
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"scenario": output["scenario"], "detected": output["detected"], "allCardsVisibleMs": all_cards_visible_ms, "maxImage": first_image_ms, "maxPrice": first_price_ms}, ensure_ascii=False))


if __name__ == "__main__":
    main()
