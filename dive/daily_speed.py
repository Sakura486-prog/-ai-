"""Observe changes cheaply, then ask OCR. Never click from this cache."""

import time
from scene import cv2, np


class Sampling:
    def __init__(self):
        self.captures = 0
        self.ocr = 0
        self.ocr_seconds = 0.0
        self.preview = None
        self.fingerprint = None
        self.image = None
        self.last_read = 0.0
        self.scene = None
        self.fresh = False

    def see(self, image, read, *, exact_fixture=False):
        self.captures += 1
        self.fresh = False
        if exact_fixture or not isinstance(image, np.ndarray):
            return read(image, True)
        # Exact duplicate frames (including the text layer) can skip OCR. Check a
        # thumbnail first so animated scenes don't require full-frame comparisons.
        now = time.perf_counter()
        f = cv2.resize(image[38:550, 7:953], (80, 44), interpolation=cv2.INTER_AREA)
        if (
            self.scene is not None
            and now - self.last_read < 1.5
            and np.array_equal(f, self.fingerprint)
            and np.array_equal(image, self.image)
        ):
            return self.scene
        t = time.perf_counter()
        s = read(image, True)
        self.ocr_seconds += time.perf_counter() - t
        self.ocr += 1
        self.fresh = True
        self.scene, self.image, self.fingerprint, self.last_read = s, image, f, now
        return s

    def stats(self):
        return {
            "captures": self.captures,
            "ocr": self.ocr,
            "ocr_seconds": round(self.ocr_seconds, 3),
        }
