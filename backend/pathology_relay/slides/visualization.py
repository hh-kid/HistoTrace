"""Render native-size mask, overlay, and score PNGs."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .config import FocusConfig


def write_png(path: Path, pixels: np.ndarray) -> None:
    encoded, buffer = cv2.imencode(".png", pixels)
    if not encoded:
        raise OSError(f"Could not encode {path.name}")
    path.write_bytes(buffer.tobytes())


def mark_regions(bgr: np.ndarray, tissue: np.ndarray, suspicious: np.ndarray, regions: list[dict]) -> np.ndarray:
    marked = bgr.copy()
    contours, _ = cv2.findContours(tissue.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(marked, contours, -1, (165, 147, 22), 1)
    red = np.array((32, 39, 236), dtype=np.float32)
    marked[suspicious] = (0.52 * marked[suspicious] + 0.48 * red).astype(np.uint8)
    for region in regions:
        x, y, width, height = region["bbox"]
        cv2.rectangle(marked, (x, y), (x + width - 1, y + height - 1), (32, 39, 236), 2)
    return marked


def score_image(checked: np.ndarray, tiles: list[dict], config: FocusConfig) -> np.ndarray:
    score_sum = np.zeros(checked.shape, dtype=np.float32)
    count = np.zeros(checked.shape, dtype=np.uint32)
    for tile in tiles:
        if not tile["eligible"]:
            continue
        x, y, width, height = tile["bbox"]
        window = np.s_[y:y + height, x:x + width]
        score_sum[window] += tile[config.metric] / config.threshold
        count[window] += 1
    score_sum[checked] /= count[checked]
    # A threshold-normalized mean of 1 maps to the middle of the colour scale.
    scaled = (np.clip(score_sum, 0, 2) * 127.5).astype(np.uint8)
    image = cv2.applyColorMap(scaled, cv2.COLORMAP_VIRIDIS)
    image[~checked] = (48, 48, 48)
    return image
