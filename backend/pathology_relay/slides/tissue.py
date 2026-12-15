"""Detect H&E-coloured tissue with OpenCV and connected components."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import TissueConfig


@dataclass
class TissueResult:
    mask: np.ndarray
    regions: list[dict]


def _border(image: np.ndarray) -> np.ndarray:
    return np.concatenate((image[0], image[-1], image[1:-1, 0], image[1:-1, -1]))


def _coherent_background(
    lab: np.ndarray, saturation: np.ndarray, candidates: np.ndarray, config: TissueConfig,
) -> np.ndarray | None:
    """Find a dominant, smooth, near-white field connected to the image border."""
    support = config.background_min_support
    edge_lab = _border(lab)
    light_edge = (
        (edge_lab[:, 0] >= config.background_lightness_min)
        & (_border(saturation) <= config.background_saturation_max)
    )
    if light_edge.mean() < support:
        return None

    reference = np.median(edge_lab[light_edge], axis=0)
    tolerance = config.background_lab_tolerance
    lower = tuple(np.ceil(np.clip(reference - tolerance, 0, 255)).tolist())
    upper = tuple(np.floor(np.clip(reference + tolerance, 0, 255)).tolist())
    similar = (
        (cv2.inRange(lab, lower, upper) != 0)
        & (lab[:, :, 0] >= config.background_lightness_min)
        & (saturation <= config.background_saturation_max)
    )
    if _border(similar).mean() < support or similar.mean() < support or not np.any(similar & candidates):
        return None

    window = 2 * config.background_texture_radius_px + 1
    # Lightness range captures local texture. The a/b ranges protect colour boundaries.
    variation = cv2.morphologyEx(lab, cv2.MORPH_GRADIENT, np.ones((window, window), np.uint8))
    limit = (config.background_local_range_max,) * 3
    smooth = similar & (cv2.inRange(variation, (0, 0, 0), limit) != 0)
    count, labels = cv2.connectedComponents(smooth.astype(np.uint8), connectivity=8)
    reaches_edge = np.zeros(count, dtype=bool)
    reaches_edge[_border(labels)] = True
    reaches_edge[0] = False
    background = reaches_edge[labels]
    return background if background.mean() >= support else None


def segment_tissue(bgr: np.ndarray, config: TissueConfig) -> TissueResult:
    saturation = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[:, :, 1]
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    lightness, lab_a, lab_b = cv2.split(lab)
    red_bias = lab_a >= config.lab_a_floor
    strong = (
        (saturation >= config.strong_saturation_min)
        & (lightness <= config.strong_lightness_max)
        & ((lab_a >= config.strong_lab_a_min) | (red_bias & (lab_b <= config.strong_lab_b_max)))
    )
    pale = (
        (saturation >= config.pale_saturation_min)
        & (lightness <= config.pale_lightness_max)
        & ((lab_a >= config.pale_lab_a_min) | (red_bias & (lab_b <= config.pale_lab_b_max)))
    )
    candidates = (strong | pale).astype(np.uint8)
    background = _coherent_background(lab, saturation, candidates, config) if candidates.any() else None
    if background is not None:
        candidates[background] = 0
    if config.close_radius_px:
        size = 2 * config.close_radius_px + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        candidates = cv2.morphologyEx(candidates, cv2.MORPH_CLOSE, kernel)
        if background is not None:
            candidates[background] = 0

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(candidates, connectivity=8)
    areas = stats[:, cv2.CC_STAT_AREA]
    seeds = np.bincount(labels[strong], minlength=num_labels)
    keep = (areas >= config.min_pale_component_px) | (
        (areas >= config.min_seeded_component_px) & (seeds >= config.min_strong_pixels)
    )
    keep[0] = False
    regions = [
        {"bbox": stats[label, :4].tolist(), "pixels": int(areas[label])}
        for label in np.flatnonzero(keep)
    ]
    return TissueResult(mask=keep[labels], regions=regions)
