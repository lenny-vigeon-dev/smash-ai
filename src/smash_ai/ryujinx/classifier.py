"""Generic nearest-neighbor image classifier for recognizing fixed UI states
(which menu screen we're on, which ruleset entry is highlighted) from a
screenshot or crop.

This is deliberately simple: each label has one or more reference images
(captured once, during calibration or from known-good screenshots), and a
query image is classified by its best normalized-cross-correlation match
against any reference, across all labels -- a 1-nearest-neighbor classifier.
Chosen over OCR because the game renders text in a stylized pixel font that
generic OCR engines read as garbage; comparing the rendered pixels directly
sidesteps that entirely, and works well here because the UI is a
deterministic pixel-exact render, not noisy real-world imagery.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def prep(img: np.ndarray, size: tuple[int, int] = (160, 90)) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return cv2.resize(gray, size, interpolation=cv2.INTER_AREA)


def score(a: np.ndarray, b: np.ndarray) -> float:
    """Normalized cross-correlation between two same-size grayscale images."""
    # Flat images (e.g. a black loading screen) have zero variance, which makes
    # normalized correlation degenerate (OpenCV reports 1.0 against anything).
    flat_a, flat_b = float(a.std()) < 1.0, float(b.std()) < 1.0
    if flat_a or flat_b:
        if flat_a and flat_b:
            return 1.0 - min(1.0, abs(float(a.mean()) - float(b.mean())) / 32.0)
        return 0.0
    res = cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)
    return float(res[0, 0])


class ImageLibrary:
    """A set of labeled reference images, classified by nearest neighbor."""

    def __init__(self) -> None:
        self._refs: dict[str, list[np.ndarray]] = {}

    def add_example(self, label: str, image_bgr: np.ndarray) -> None:
        self._refs.setdefault(label, []).append(prep(image_bgr))

    def labels(self) -> list[str]:
        return list(self._refs)

    def classify(self, query_bgr: np.ndarray, threshold: float = 0.6) -> tuple[str, float] | None:
        q = prep(query_bgr)
        best_label, bestscore = None, -1.0
        for label, refs in self._refs.items():
            for ref in refs:
                s = score(q, ref)
                if s > bestscore:
                    best_label, bestscore = label, s
        if best_label is None or bestscore < threshold:
            return None
        return best_label, bestscore

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for label, refs in self._refs.items():
            label_dir = directory / label
            label_dir.mkdir(parents=True, exist_ok=True)
            for i, ref in enumerate(refs):
                cv2.imwrite(str(label_dir / f"{i:03d}.png"), ref)

    @classmethod
    def load(cls, directory: Path) -> "ImageLibrary":
        lib = cls()
        if not directory.exists():
            return lib
        for label_dir in sorted(directory.iterdir()):
            if not label_dir.is_dir():
                continue
            for png in sorted(label_dir.glob("*.png")):
                img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
                if img is not None:
                    lib._refs.setdefault(label_dir.name, []).append(img)
        return lib
