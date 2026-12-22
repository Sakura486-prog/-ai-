"""Bounded secondary game-screen classifier; inputs are masked game UI only."""

import asyncio
import math
from brain import Brain, DAILY_PAGE_LABELS, DAILY_EVIDENCE_LABELS, LOCAL
from scene import UNKNOWN, TRANSITION, pilot, Scene, signature_delta

NAMES = {
    "NOTICE": "说明弹窗",
    "LOCKED": "功能未解锁",
    "MAP": "关卡界面",
    "DISPATCH": "派遣界面",
    "RESULT": "结算界面",
    "LOADING": "加载中",
    "STOP": "需要人工辨认",
}


def verdict(raw):
    if not isinstance(raw, dict) or set(raw) != {"page", "confidence", "evidence"}:
        raise ValueError("视觉结果字段不符")
    p, c, e = raw["page"], raw["confidence"], raw["evidence"]
    if (
        not isinstance(p, str)
        or p not in DAILY_PAGE_LABELS
        or isinstance(c, bool)
        or not isinstance(c, (float, int))
        or not math.isfinite(c)
        or not 0 <= c <= 1
        or not isinstance(e, list)
        or not 1 <= len(e) <= 2
        or any(not isinstance(v, str) or v not in DAILY_EVIDENCE_LABELS for v in e)
    ):
        raise ValueError("视觉结果不在分类表")
    return p, c, set(e)


def masked(s):
    # Mask the client header, rank/account slots, balances, footer and floating
    # side panels. A small central crop retains dialog headers and buttons.
    from PIL import Image
    from scene import cv2

    im = s.im.copy()
    im[:65] = 0
    im[525:] = 0
    im[:, :110] = 0
    im[:, 850:] = 0
    return Image.fromarray(cv2.cvtColor(im[65:525, 110:850], cv2.COLOR_BGR2RGB))


def visual_exit(current, previous, raw):
    page, conf, e = verdict(raw)
    if (
        page not in ("NOTICE", "LOCKED")
        or conf < 0.86
        or current.page != UNKNOWN
        or previous.page != UNKNOWN
        or signature_delta(current.im, previous.im) > 2
    ):
        return None
    # Model decides whether this is an overlay. It can never nominate a raw
    # point. Only the exact same independently OCR-verified button is eligible.
    if page == "NOTICE" and not e.intersection(("公告", "说明", "提示")):
        return None
    if page == "LOCKED" and "未解锁" not in e:
        return None
    if (
        "关闭" not in e
        or set(current.exits) != {"关闭"}
        or current.exits != previous.exits
    ):
        return None
    s = Scene(current.im, "视觉确认说明", note=NAMES[page])
    s.add("X", "关闭已复核的说明", current.exits["关闭"])
    return s


def visual_navigation(current, previous, raw):
    p, c, e = verdict(raw)
    if (
        p not in ("MAP", "DISPATCH")
        or c < 0.90
        or current.page != UNKNOWN
        or previous.page != UNKNOWN
        or signature_delta(current.im, previous.im) > 2
        or not ({p == "MAP" and "关卡" or "派遣"} & e)
    ):
        return None
    local = getattr(current, "nav", {})
    if not local or local != getattr(previous, "nav", {}):
        return None
    s = Scene(current.im, "视觉核实导航", note=NAMES[p])
    for k, (space, label, xy, target) in local.items():
        if space in (p, "*"):
            s.add(k, label, xy, expected=target)
    if not any(k != "H" for k in s.controls):
        return None
    return s


class SecondaryVision:
    def __init__(self, model, limit, stop, log, *, cloud_allowed=False, brain=None):
        if model != LOCAL and not (model == "gpt-6-luna" and cloud_allowed):
            raise ValueError("日常视觉只可用本机或经明确同意的 Luna")
        self.brain = brain or Brain(model)
        self.brain.log = log
        self.limit = min(4, max(1, limit))
        self.calls = 0
        self.stop, self.log = stop, log
        self.loop = None
        self.ready = False

    def classify(self, s):
        if s.page not in (UNKNOWN, TRANSITION) or self.calls >= self.limit:
            return None
        self.calls += 1
        if not self.loop:
            self.loop = asyncio.new_event_loop()

        async def task():
            if not self.ready:
                await self.brain.start()
                self.ready = True
            return await self.brain.daily_scene(masked(s))

        async def guard():
            job = asyncio.create_task(task())
            try:
                while not job.done():
                    pilot.abort(self.stop)
                    await asyncio.wait([job], timeout=0.08)
                return job.result()
            finally:
                if not job.done():
                    job.cancel()
                    await asyncio.gather(job, return_exceptions=True)

        self.log("识别不到稳定控件 · 调用已选视觉诊断")
        return self.loop.run_until_complete(asyncio.wait_for(guard(), 45))

    def close(self):
        if self.loop:
            try:
                self.loop.run_until_complete(asyncio.wait_for(self.brain.close(), 8))
            except (RuntimeError, OSError, TimeoutError):
                self.log("视觉服务退出未确认")
            finally:
                self.loop.close()
