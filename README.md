# Claude Photo Sorter

This Python assistant helps organize your iPhone camera roll automatically.

## Features
- Detects duplicates
- Sorts screenshots
- Organizes food photos
- Separates trading charts
- Handles travel and documents
- Creates clean folders automatically

## Folder Setup

Create a folder named:

    camera_roll

Place your exported iPhone photos inside.

Then run:

    python app.py

## Output

The assistant creates:

    sorted_photos/
        Food/
        Trading/
        Screenshots/
        Documents/
        Travel/
        Duplicates/
        Unsorted/

By default your originals are **copied** (not moved), so `camera_roll/` is left
untouched. To move files instead, set `COPY_FILES = False` near the top of
`app.py`.

## Install Requirements

    pip install pillow imagehash

iPhone photos are often in HEIC format. To let the sorter read those directly,
also install:

    pip install pillow-heif

## How it sorts (and its limits)

This version runs fully offline with no AI. It decides categories from file
metadata, image size, brightness and colour:

- **Duplicates** — near-identical shots found via perceptual hashing.
- **Screenshots** — phone-screen-sized images with no camera metadata.
- **Documents** — bright, low-colour, upright images (receipts, scans).
- **Trading** — dark charts with red/green candles.
- **Food** — warm, saturated close-ups.
- **Travel** — geotagged images, or scenery with sky/greenery.
- **Unsorted** — anything it can't place confidently. Check here first.

Because there's no image recognition yet, Food vs. Travel vs. Unsorted is a
best guess. Duplicates, Screenshots and Documents are the most reliable.

## Future Upgrades
- AI image recognition
- Face grouping
- OCR receipt sorting
- Restaurant inspiration tagging
- GPS-based captioning
- iCloud sync
