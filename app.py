"""Claude Photo Sorter — organize an exported iPhone camera roll.

Drop your exported photos into a folder named `camera_roll/`, then run:

    python app.py

Sorted copies are written to `sorted_photos/` split into:
Food / Trading / Screenshots / Documents / Travel / Duplicates / Unsorted

This version is 100% offline and uses heuristics (file metadata, image size,
brightness and colour) — no internet, no accounts, no AI. Heuristics are good
at duplicates, screenshots and documents, and take a reasonable guess at the
rest. Anything it can't confidently place lands in Unsorted/ for you to review.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from shutil import copy2, move

from PIL import Image, ExifTags

try:
    import imagehash
except ImportError:
    sys.exit("Missing dependency. Run: pip install pillow imagehash")

# Optional: lets Pillow open native iPhone .heic / .heif files.
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pillow_heif = None


# ----------------------------- Configuration -----------------------------

INPUT_DIR = Path("camera_roll")
OUTPUT_DIR = Path("sorted_photos")

# Copy (non-destructive, keeps originals) or move files out of camera_roll.
COPY_FILES = True

CATEGORIES = [
    "Food",
    "Trading",
    "Screenshots",
    "Documents",
    "Travel",
    "Duplicates",
    "Unsorted",
]

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif",
    ".gif", ".bmp", ".tiff", ".tif", ".webp",
}

# Two photos are treated as the same shot when their perceptual hashes differ
# by <= this many bits AND their average colours are close. The colour check
# stops low-detail images (blank scans, flat screenshots) from colliding, since
# perceptual hashes of near-flat images all look alike.
DUPLICATE_DISTANCE = 6
DUPLICATE_COLOUR_DISTANCE = 28  # max average-RGB difference (0-255 per channel)

# Known iPhone screen pixel sizes (portrait W x H). Screenshots match one of
# these exactly; we also check the rotated (landscape) variant.
IPHONE_SCREEN_SIZES = {
    (640, 1136), (750, 1334), (828, 1792), (1080, 1920),
    (1125, 2436), (1170, 2532), (1179, 2556), (1206, 2622),
    (1242, 2208), (1242, 2688), (1284, 2778), (1290, 2796),
    (1320, 2868),
}

# Pixels smaller than this on the long edge are analysed at full size;
# larger images are downscaled to this for fast colour analysis.
ANALYSIS_SIZE = 96


# ------------------------------ EXIF helpers ------------------------------

_EXIF_TAGS = {v: k for k, v in ExifTags.TAGS.items()}
_MAKE_TAG = _EXIF_TAGS.get("Make")
_MODEL_TAG = _EXIF_TAGS.get("Model")
_GPS_TAG = _EXIF_TAGS.get("GPSInfo")


def read_exif(img: Image.Image) -> dict:
    try:
        exif = img.getexif()
    except Exception:
        return {}
    return dict(exif) if exif else {}


def has_camera_metadata(exif: dict) -> bool:
    """True when the file carries camera make/model — real photos do, but
    screenshots and saved/downloaded images usually don't."""
    make = str(exif.get(_MAKE_TAG, "")).strip()
    model = str(exif.get(_MODEL_TAG, "")).strip()
    return bool(make or model)


def has_gps(exif: dict) -> bool:
    gps = exif.get(_GPS_TAG)
    return bool(gps)


# --------------------------- Colour analysis ------------------------------

def colour_stats(img: Image.Image) -> dict:
    """Summarise an image's brightness and colour mix from a small HSV sample."""
    sample = img.convert("RGB").copy()
    sample.thumbnail((ANALYSIS_SIZE, ANALYSIS_SIZE))
    hsv = sample.convert("HSV")
    w, h_px = hsv.size
    px = hsv.load()
    pixels = (px[x, y] for y in range(h_px) for x in range(w))
    total = (w * h_px) or 1

    bright_sum = sat_sum = 0
    dark = white = warm = green = red = blue = 0

    for h, s, v in pixels:
        bright_sum += v
        sat_sum += s

        if v < 55:
            dark += 1
        if v > 205 and s < 35:
            white += 1

        # Hue in PIL is 0-255 mapping to 0-360 degrees.
        if s > 60 and v > 60:
            if h <= 32 or h >= 245:          # red / orange
                red += 1
            if h <= 45 or h >= 235:          # warm: red, orange, yellow
                warm += 1
            if 50 <= h <= 120:               # green
                green += 1
            if 140 <= h <= 175:              # blue (sky / water)
                blue += 1

    return {
        "brightness": bright_sum / total / 255,
        "saturation": sat_sum / total / 255,
        "dark_frac": dark / total,
        "white_frac": white / total,
        "warm_frac": warm / total,
        "green_frac": green / total,
        "red_frac": red / total,
        "blue_frac": blue / total,
    }


# ----------------------------- Classifiers --------------------------------

def is_screenshot(path: Path, size: tuple[int, int], exif: dict) -> bool:
    name = path.stem.lower()
    if "screenshot" in name or name.startswith("simulator screen"):
        return True
    w, h = size
    if (w, h) in IPHONE_SCREEN_SIZES or (h, w) in IPHONE_SCREEN_SIZES:
        # Screen-sized AND lacking camera metadata = almost certainly a capture.
        return not has_camera_metadata(exif)
    return False


def is_document(stats: dict, size: tuple[int, int]) -> bool:
    w, h = size
    portraitish = h >= w * 0.9  # receipts/scans are upright or square
    return (
        stats["brightness"] > 0.62
        and stats["saturation"] < 0.16
        and stats["white_frac"] > 0.30
        and portraitish
    )


def is_trading_chart(stats: dict) -> bool:
    # Trading apps use dark themes with red + green candles/lines.
    return (
        stats["dark_frac"] > 0.45
        and stats["saturation"] < 0.45
        and stats["green_frac"] > 0.015
        and stats["red_frac"] > 0.015
    )


def is_food(stats: dict) -> bool:
    return (
        stats["warm_frac"] > 0.28
        and stats["saturation"] > 0.30
        and stats["brightness"] > 0.30
        and stats["green_frac"] < stats["warm_frac"]
    )


def is_travel(stats: dict, exif: dict) -> bool:
    sky_or_scenery = (stats["blue_frac"] > 0.14 or stats["green_frac"] > 0.20)
    return has_gps(exif) or (sky_or_scenery and stats["brightness"] > 0.40)


def classify(path: Path, img: Image.Image, exif: dict) -> str:
    size = img.size
    if is_screenshot(path, size, exif):
        return "Screenshots"
    stats = colour_stats(img)
    if is_document(stats, size):
        return "Documents"
    if is_trading_chart(stats):
        return "Trading"
    if is_food(stats):
        return "Food"
    if is_travel(stats, exif):
        return "Travel"
    return "Unsorted"


# ------------------------------- Pipeline ---------------------------------

def average_colour(img: Image.Image) -> tuple[float, float, float]:
    tiny = img.convert("RGB").resize((1, 1))
    return tiny.getpixel((0, 0))


def find_duplicate(img: Image.Image, seen: list) -> bool:
    """Compare against already-seen fingerprints; record this one. Returns True
    if it's a near-duplicate of something we've already kept."""
    fingerprint = imagehash.phash(img)
    colour = average_colour(img)
    for existing_hash, existing_colour in seen:
        close_hash = fingerprint - existing_hash <= DUPLICATE_DISTANCE
        close_colour = max(abs(a - b) for a, b in zip(colour, existing_colour))
        if close_hash and close_colour <= DUPLICATE_COLOUR_DISTANCE:
            return True
    seen.append((fingerprint, colour))
    return False


def place(path: Path, category: str) -> None:
    destination = OUTPUT_DIR / category / path.name
    # Avoid clobbering files that share a name.
    counter = 1
    while destination.exists():
        destination = OUTPUT_DIR / category / f"{path.stem}_{counter}{path.suffix}"
        counter += 1
    if COPY_FILES:
        copy2(path, destination)
    else:
        move(str(path), str(destination))


def main() -> None:
    if not INPUT_DIR.is_dir():
        sys.exit(
            f"No '{INPUT_DIR}/' folder found.\n"
            f"Create it, drop your exported iPhone photos inside, then re-run."
        )

    for category in CATEGORIES:
        (OUTPUT_DIR / category).mkdir(parents=True, exist_ok=True)

    files = sorted(
        p for p in INPUT_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    )
    if not files:
        sys.exit(f"'{INPUT_DIR}/' has no recognised image files yet.")

    if pillow_heif is None and any(f.suffix.lower() in {".heic", ".heif"} for f in files):
        print("Note: .heic/.heif files found. Install support with: pip install pillow-heif\n")

    seen_hashes: list = []
    tally: Counter = Counter()
    skipped = 0

    print(f"Sorting {len(files)} file(s) from '{INPUT_DIR}/'...\n")

    for path in files:
        try:
            with Image.open(path) as img:
                img.load()
                exif = read_exif(img)
                if find_duplicate(img, seen_hashes):
                    category = "Duplicates"
                else:
                    category = classify(path, img, exif)
                place(path, category)
                tally[category] += 1
        except Exception as error:
            skipped += 1
            print(f"  ! Skipped {path.name}: {error}")

    verb = "Copied" if COPY_FILES else "Moved"
    print(f"\nDone. {verb} into '{OUTPUT_DIR}/':")
    for category in CATEGORIES:
        print(f"  {category:<12} {tally.get(category, 0)}")
    if skipped:
        print(f"  {'(skipped)':<12} {skipped}")


if __name__ == "__main__":
    main()
