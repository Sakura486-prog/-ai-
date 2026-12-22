"""Reproducible no-click benchmark: use recorded screens & duplicate polls."""

import statistics
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from daily import DailyReader
from daily_speed import Sampling
from scene import cv2, np


def bench():
    rd = DailyReader()
    root = Path(__file__).with_name("samples")
    frames = [
        cv2.imdecode(np.fromfile(f, np.uint8), 1) for f in sorted(root.glob("*.png"))
    ]
    rd.see(frames[0])
    # Model duplicates from a UI awaiting response, not 24 distinct live views.
    stream = [im for im in frames for _ in range(4)]

    def measure(fn):
        timings = []
        sig = []
        for im in stream:
            t = time.perf_counter()
            sig.append(fn(im).signature())
            timings.append(time.perf_counter() - t)
        return sum(timings), statistics.median(timings), sig

    cached = Sampling()
    before, med_before, s1 = measure(rd.see)
    after, med_after, s2 = measure(lambda im: cached.see(im, rd.see))
    assert s1 == s2 and cached.ocr == len(frames)
    print(f"重复帧回放 {len(stream)} 帧（{len(frames)} 个不同前台画面）")
    print(
        f"每帧都 OCR: {before:.3f}s / {len(stream)} 次 OCR / 中位 {med_before * 1000:.0f}ms"
    )
    print(
        f"变化驱动:  {after:.3f}s / {cached.ocr} 次 OCR / 中位 {med_after * 1000:.1f}ms"
    )
    print(
        f"OCR 路径耗时减少 {(1 - after / before) * 100:.1f}%；不含真实输入、网络响应和模型启动。"
    )


if __name__ == "__main__":
    bench()
