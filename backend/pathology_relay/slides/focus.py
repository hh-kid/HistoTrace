"""Score original-resolution tiles using tissue-interior pixels."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import FocusConfig


@dataclass
class FocusResult:
    checked_mask: np.ndarray
    suspected_mask: np.ndarray
    tiles: list[dict]


def tile_starts(length: int, window: int, stride: int) -> list[int]:
    rightmost = length - window
    positions = list(range(0, rightmost + 1, stride))
    if positions[-1] != rightmost:
        positions.append(rightmost)
    return positions


def detect_focus(bgr: np.ndarray, tissue: np.ndarray, config: FocusConfig) -> FocusResult:
    height, width = tissue.shape
    tile_width, tile_height = min(config.tile_size_px, width), min(config.tile_size_px, height)
    margin_size = 2 * config.boundary_margin_px + 1
    margin_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (margin_size, margin_size))
    interior = cv2.erode(
        tissue.astype(np.uint8), margin_kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0,
    ).astype(bool)
    grey = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # Derivatives are computed once on the original image, so tile edges introduce no padding.
    laplacian = cv2.Laplacian(grey, cv2.CV_32F, ksize=1)
    grad_x = cv2.Sobel(grey, cv2.CV_32F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(grey, cv2.CV_32F, 0, 1, ksize=3)
    np.square(grad_x, out=grad_x)
    np.square(grad_y, out=grad_y)
    grad_x += grad_y
    del grad_y

    checked_votes = np.zeros(tissue.shape, dtype=np.uint32)
    suspected_votes = np.zeros_like(checked_votes)
    tiles = []
    for y in tile_starts(height, tile_height, config.stride_px):
        for x in tile_starts(width, tile_width, config.stride_px):
            window = np.s_[y:y + tile_height, x:x + tile_width]
            fraction = float(tissue[window].mean())
            interior_pixels = int(interior[window].sum())
            tile = {
                "bbox": [x, y, tile_width, tile_height],
                "tissue_fraction": fraction,
                "interior_tissue_pixels": interior_pixels,
                "eligible": False,
                "laplacian": None,
                "tenengrad": None,
                "suspected": None,
            }
            tiles.append(tile)
            if fraction < config.tile_min_tissue_fraction or interior_pixels < config.tile_min_interior_px:
                continue
            selected = interior[window]
            scores = {
                "laplacian": float(laplacian[window][selected].var(dtype=np.float64)),
                "tenengrad": float(grad_x[window][selected].mean(dtype=np.float64)),
            }
            suspected = scores[config.metric] < config.threshold
            tile.update(scores, eligible=True, suspected=suspected)
            checked_votes[window] += 1
            if suspected:
                suspected_votes[window] += 1

    checked = interior & (checked_votes > 0)
    suspected = checked & (suspected_votes >= config.suspect_vote_fraction * checked_votes)
    return FocusResult(checked_mask=checked, suspected_mask=suspected, tiles=tiles)


def merged_focus_regions(mask: np.ndarray, gap: int) -> list[dict]:
    if not mask.any():
        return []
    clustering_mask = mask.astype(np.uint8)
    if gap:
        radius = (gap + 1) // 2
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
        clustering_mask = cv2.dilate(clustering_mask, kernel)
    count, labels = cv2.connectedComponents(clustering_mask, connectivity=8)
    y, x = np.nonzero(mask)
    groups = labels[y, x]
    pixels = np.bincount(groups, minlength=count)
    left = np.full(count, mask.shape[1], dtype=np.int32)
    top = np.full(count, mask.shape[0], dtype=np.int32)
    right = np.zeros(count, dtype=np.int32)
    bottom = np.zeros(count, dtype=np.int32)
    # Measure the undilated pixels. Dilation only connects nearby regions in the list.
    np.minimum.at(left, groups, x)
    np.minimum.at(top, groups, y)
    np.maximum.at(right, groups, x)
    np.maximum.at(bottom, groups, y)
    return [
        {
            "bbox": [int(left[i]), int(top[i]), int(right[i] - left[i] + 1), int(bottom[i] - top[i] + 1)],
            "pixels": int(pixels[i]),
        }
        for i in np.flatnonzero(pixels)
    ]
