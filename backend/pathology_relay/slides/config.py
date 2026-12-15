"""Configuration for level-0 patch inspection."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from pathlib import Path


@dataclass(frozen=True)
class TissueConfig:
    # OpenCV 8-bit HSV and Lab ranges are 0–255. Neutral Lab a/b is 128.
    strong_saturation_min: int = 22
    strong_lightness_max: int = 240
    strong_lab_a_min: int = 136
    strong_lab_b_max: int = 121
    pale_saturation_min: int = 8
    pale_lightness_max: int = 249
    pale_lab_a_min: int = 132
    pale_lab_b_max: int = 122
    lab_a_floor: int = 129
    close_radius_px: int = 1
    min_pale_component_px: int = 22
    min_seeded_component_px: int = 8
    min_strong_pixels: int = 3
    background_lightness_min: int = 235
    background_saturation_max: int = 26
    background_lab_tolerance: int = 5
    background_local_range_max: int = 6
    background_texture_radius_px: int = 2
    background_min_support: float = 0.60

    def __post_init__(self) -> None:
        for name in (
            "strong_saturation_min", "strong_lightness_max", "strong_lab_a_min", "strong_lab_b_max",
            "pale_saturation_min", "pale_lightness_max", "pale_lab_a_min", "pale_lab_b_max", "lab_a_floor",
            "background_lightness_min", "background_saturation_max", "background_lab_tolerance",
            "background_local_range_max",
        ):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= 255:
                raise ValueError(f"Invalid tissue parameter: {name}")
        for name in (
            "close_radius_px", "min_pale_component_px", "min_seeded_component_px", "min_strong_pixels",
            "background_texture_radius_px",
        ):
            value = getattr(self, name)
            if type(value) is not int or value < int(name != "close_radius_px"):
                raise ValueError(f"Invalid tissue parameter: {name}")
        if not 0 < self.background_min_support <= 1:
            raise ValueError("background_min_support must be in (0, 1]")


@dataclass(frozen=True)
class FocusConfig:
    metric: str = "laplacian"
    tile_size_px: int = 128
    stride_px: int = 64
    tile_min_tissue_fraction: float = 0.20
    tile_min_interior_px: int = 768
    boundary_margin_px: int = 3
    laplacian_threshold: float = 45.0
    tenengrad_threshold: float = 2200.0
    suspect_vote_fraction: float = 0.50
    min_checked_px: int = 2048
    min_checked_tissue_fraction: float = 0.20
    merge_gap_px: int = 8

    def __post_init__(self) -> None:
        if self.metric not in {"laplacian", "tenengrad"}:
            raise ValueError("metric must be laplacian or tenengrad")
        for name in (
            "tile_size_px", "stride_px", "tile_min_interior_px", "boundary_margin_px",
            "min_checked_px", "merge_gap_px",
        ):
            value = getattr(self, name)
            minimum = 0 if name == "merge_gap_px" else 1
            if type(value) is not int or value < minimum:
                raise ValueError(f"Invalid focus parameter: {name}")
        if self.tile_size_px < 3 or self.stride_px > self.tile_size_px:
            raise ValueError("tile_size_px must be at least 3 and stride_px must not exceed it")
        if self.tile_min_interior_px > self.tile_size_px**2:
            raise ValueError("tile_min_interior_px must fit within a tile")
        for name in ("tile_min_tissue_fraction", "suspect_vote_fraction", "min_checked_tissue_fraction"):
            if not 0 < getattr(self, name) <= 1:
                raise ValueError(f"{name} must be in (0, 1]")
        for name in ("laplacian_threshold", "tenengrad_threshold"):
            if not 0 < getattr(self, name) < float("inf"):
                raise ValueError(f"{name} must be positive and finite")

    @property
    def threshold(self) -> float:
        return self.laplacian_threshold if self.metric == "laplacian" else self.tenengrad_threshold


@dataclass(frozen=True)
class QualityConfig:
    parameter_version: str = "brca-patch-v1.1"
    min_image_side_px: int = 256
    max_image_pixels: int = 16_777_216
    max_file_bytes: int = 32 * 1024**2
    blank_max_tissue_fraction: float = 0.006
    coverage_min_tissue_fraction: float = 0.12
    tissue: TissueConfig = field(default_factory=TissueConfig)
    focus: FocusConfig = field(default_factory=FocusConfig)

    def __post_init__(self) -> None:
        if not isinstance(self.parameter_version, str) or not self.parameter_version.strip():
            raise ValueError("parameter_version must be a non-empty string")
        if any(type(value) is not int or value <= 0 for value in (
            self.min_image_side_px, self.max_image_pixels, self.max_file_bytes,
        )):
            raise ValueError("Image limits must be positive integer values")
        if not 0 <= self.blank_max_tissue_fraction < self.coverage_min_tissue_fraction <= 1:
            raise ValueError("Tissue fractions must be increasing and in [0, 1]")

    @classmethod
    def from_json(cls, path: str | Path) -> QualityConfig:
        values = json.loads(Path(path).read_text(encoding="utf-8"))
        tissue = TissueConfig(**values.pop("tissue", {}))
        focus = FocusConfig(**values.pop("focus", {}))
        return cls(**values, tissue=tissue, focus=focus)

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), allow_nan=False)
        return sha256(canonical.encode("utf-8")).hexdigest()
