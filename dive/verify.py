"""Offline regression suite. Does not load a game, open a device, or contact any model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asyncio
import threading
import unittest
from unittest.mock import MagicMock, patch

from brain import Answer, Brain, codex_executable
from devices import PC, Android, at_pixel, safe_frame
from runner import (
    CHECK,
    COLLECT,
    GIFT,
    HOME,
    HYBRID,
    RECEIPT,
    SINGLE,
    TITLE,
    Driver,
    Options,
    Reader,
    Replay,
)
from scene import (
    BLOCKED,
    BONUS,
    DOWNLOAD,
    OFFER,
    START,
    UNKNOWN,
    Scene,
    Screen,
    classify,
    cv2,
    np,
    pilot,
)


class Fake:
    def __init__(self, seq):
        self.seq = iter(seq)
        self.totals = [0, 0, 0]
        self.closed = False

    async def start(self):
        pass

    async def close(self):
        self.closed = True

    async def choose(self, im, task, opts, history):
        self.totals[0] += 1
        return Answer(next(self.seq), 0.01, 6, 2)

    async def diagnose(self, im, task):
        self.totals[0] += 1
        return Answer("关闭", 0.01, 5, 2), "说明弹窗"


class Lab:
    kind = "回放"

    def __init__(self, *scenes):
        self.scenes = iter(scenes)
        self.used = []

    def tap(self, s, t, stop):
        self.used.append(t.key)

    def screen(self):
        return next(self.scenes)

    def see(self, s, allow):
        return s

    def ready(self):
        return True

    def idle_token(self):
        return None


def simple(page, keys):
    s = Scene(np.zeros((573, 960, 3), np.uint8), page)
    for k in keys:
        s.add(k, k, (400, 250), k == "R")
    return s


def trial(dev, opts, seq, reader=None):
    model = Fake(seq)
    ctl = Driver(dev, opts, reader=reader or dev, brain=model, log=lambda x: None)
    try:
        return asyncio.run(ctl.run())
    finally:
        assert model.closed


class TestVisual(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rd = Reader()
        cls.screens = {}
        d = Replay()
        for name in ("home", "receipt", "daily", "normal", "title"):
            d.page = name
            cls.screens[name] = cls.rd.see(d.screen(), True)

    def test_home(self):
        s = self.screens["home"]
        self.assertEqual(s.page, HOME)
        self.assertGreater(s.controls["T"].xy[1], s.controls["G"].xy[1])

    def test_overlay(self):
        s = self.screens["title"]
        self.assertEqual(s.page, TITLE)
        self.assertEqual(list(s.controls), ["K"])
        self.assertLess(s.controls["K"].xy[1], 490)

    def test_disabled_claim_absent(self):
        self.assertNotIn("R", self.screens["daily"].controls)

    def test_receipt(self):
        self.assertEqual(self.screens["receipt"].page, RECEIPT)
        self.assertIn("AP×100", self.screens["receipt"].note)

    def test_tabs(self):
        self.assertEqual(self.screens["normal"].page, "普通")
        self.assertNotIn("N", self.screens["normal"].controls)

    def test_gate(self):
        s = self.screens["daily"]
        self.assertFalse(safe_frame(s, self.screens["receipt"].im, s.controls["N"]))
        self.assertTrue(safe_frame(s, s.im, s.controls["N"]))

    def test_android(self):
        src = self.screens["daily"].im[34:572, 2:958]
        image = cv2.resize(src, (1280, 720))
        tall = np.pad(image, ((40, 40), (0, 0), (0, 0)))
        restored, rect = Android.normalize(tall)
        self.assertEqual(rect, (0, 40, 1280, 720))
        self.assertEqual(restored.shape, (573, 960, 3))
        self.assertLess(abs(at_pixel((369, 518), 1280, 720)[0] - 490), 4)
        with self.assertRaises(RuntimeError):
            Android.normalize(tall + 128)
        with self.assertRaises(RuntimeError):
            at_pixel((15, 22), 1280, 720)

    def test_ordinary(self):
        dev = Replay()
        self.assertTrue(trial(dev, Options(), "TNX", self.rd))
        self.assertEqual(dev.route, list("TNX"))

    def test_pc_cursor_restore(self):
        from devices import p

        def simulate(move):
            q = PC.__new__(PC)
            q.cam = MagicMock()
            q.cam.h = 99
            q.rect = (0, 0, 1280, 720)
            q.origin = (0, 0)
            s = self.screens["daily"]
            q.cam.read.return_value = (0, 0, 0, 0, s.im)
            g = MagicMock()
            g.GetClientRect.return_value = q.rect
            g.ClientToScreen.side_effect = lambda h, pt: pt
            g.WindowFromPoint.return_value = 99
            g.GetForegroundWindow.return_value = 99
            g.IsIconic.return_value = False
            before = (45, 23)
            pos = at_pixel(s.controls["N"].xy, 1280, 720)
            g.GetCursorPos.side_effect = [before, before, pos, (33, 9) if move else pos]
            a = MagicMock()
            a.GetAsyncKeyState.return_value = 0
            with (
                patch.object(p, "gui", g),
                patch.object(p, "win32api", a),
                patch.object(p, "find", return_value=99),
            ):
                q.tap(s, s.controls["N"], threading.Event())
            return a.SetCursorPos.call_count

        self.assertEqual(simulate(False), 2)
        self.assertEqual(simulate(True), 1)


class TestPolicy(unittest.TestCase):
    def test_review(self):
        d = Lab(simple(HOME, "T"))
        trial(d, Options(mode=SINGLE), "T")
        self.assertFalse(d.used)

    def test_macro(self):
        d = Lab(
            simple(HOME, "TG"),
            simple(HOME, "TG"),
            simple("日常", "NLX"),
            simple("普通", "DLX"),
            simple("限时", "DNX"),
            simple(HOME, "TG"),
            simple(GIFT, "X"),
            simple(HOME, "TG"),
        )
        self.assertTrue(trial(d, Options(mode=HYBRID, goal=CHECK), "S"))
        self.assertEqual(d.used, list("TNLXGX"))

    def test_macro_interruption(self):
        d = Lab(
            simple("日常", "NRX"),
            simple("日常", "NRX"),
            simple(RECEIPT, "K"),
            simple("日常", "NX"),
            simple("普通", "LX"),
            simple("限时", "X"),
            simple(HOME, "G"),
            simple(GIFT, "X"),
            simple(HOME, "T"),
        )
        self.assertTrue(trial(d, Options(mode=HYBRID, goal=COLLECT, allow=True), "SK"))
        self.assertEqual(d.used, list("RKNLXGX"))

    def test_blocked(self):
        d = Lab(simple(BLOCKED, "X"))
        with self.assertRaises(RuntimeError):
            trial(d, Options(), "X")
        self.assertFalse(d.used)

    def test_claim_block(self):
        d = Lab(simple("日常", "RX"))
        with self.assertRaises(RuntimeError):
            trial(d, Options(goal="看看任务"), "R")
        self.assertFalse(d.used)

    def test_injection(self):
        d = Lab(simple(HOME, "T"))
        with self.assertRaises(RuntimeError):
            trial(d, Options(), ["powershell"])
        self.assertFalse(d.used)

    def test_unknown(self):
        d = Lab(simple(UNKNOWN, ""))
        with self.assertRaises(RuntimeError):
            trial(d, Options(), "")
        self.assertFalse(d.used)

    def test_safe_exit(self):
        s = simple(UNKNOWN, "")
        s.exits = {"关闭": (460, 470)}
        d = Lab(s, s, simple(HOME, "T"))
        self.assertTrue(trial(d, Options(goal="关闭说明"), ["DONE"]))
        self.assertEqual(d.used, ["Z"])

    def test_stop(self):
        d = Lab(simple(HOME, "T"))
        c = Driver(d, Options(), reader=d, brain=Fake(["T"]), log=lambda x: None)
        c.stop.set()
        with self.assertRaises(RuntimeError):
            asyncio.run(c.run())
        self.assertFalse(d.used)

    def test_repeated(self):
        d = Lab(simple("日常", "R"), simple(RECEIPT, "K"), simple("日常", "RX"))
        with self.assertRaises(RuntimeError):
            trial(d, Options(goal="领取", allow=True), "RKR")
        self.assertEqual(d.used, ["R", "K"])

    def test_limit(self):
        d = Lab(simple(HOME, "T"), simple("日常", "N"))
        with self.assertRaises(RuntimeError):
            trial(d, Options(limit=1), "TN")
        self.assertEqual(d.used, ["T"])


class TestLiveFixes(unittest.TestCase):
    def test_codex_path_without_shell(self):
        here = Path(__file__).resolve()
        with patch("brain.shutil.which", return_value=None), patch("brain.store_cli", return_value=here):
            self.assertEqual(codex_executable(), str(here))

    def test_home_goal_stops_without_clicking_anything_else(self):
        d = Lab(simple(START, "P"), simple(HOME, "TG"))
        self.assertTrue(trial(d, Options(goal="进入主界面"), "P"))
        self.assertEqual(d.used, ["P"])

    def test_distinct_bonus_pages(self):
        first = simple(BONUS, "Y")
        second = simple(BONUS, "Y")
        second.im[:] = 139
        d = Lab(first, second, simple(HOME, "TG"))
        self.assertTrue(trial(d, Options(goal="进入主界面"), "YY"))
        self.assertEqual(d.used, ["Y", "Y"])

    def test_unchanged_bonus_stops(self):
        d = Lab(simple(BONUS, "Y"), simple(BONUS, "Y"))
        with self.assertRaises(RuntimeError):
            trial(d, Options(goal="进入主界面"), "YY")
        self.assertEqual(d.used, ["Y"])

    def test_disconnect_only_retries_inference(self):
        b = Brain()
        b.proc = MagicMock()
        b.proc.poll.return_value = None
        b.provider = MagicMock()
        b.provider._payload.return_value = {"model": "test"}
        b._key = "test"
        with patch.object(
            b, "_post", side_effect=[ConnectionResetError(), ('{"choice":"T"}', 4, 2)]
        ) as post:
            sample = MagicMock(size=(956, 538))
            self.assertEqual(asyncio.run(b.choose(sample, "查看任务", {"T": "任务"})).choice, "T")
            self.assertEqual(post.call_count, 2)
            self.assertEqual(b.totals, [1, 4, 2])

    @staticmethod
    def screen(lines):
        # Only the center, label and confidence are consumed by the local parser.
        im = np.zeros((573, 960, 3), np.uint8)
        im[450:484, 410:550] = (69, 85, 227)
        im[493:543, 381:579] = cv2.cvtColor(pilot.anchors["testframe1"], cv2.COLOR_GRAY2BGR)

        def ocr(*args, **kw):
            return [([[x, y]] * 4, t, 0.99) for t, x, y in lines], None

        return classify(im, Screen(im, ocr), True)

    def test_download_time_not_purchase(self):
        lines = [
            ("数据下载", 480, 166),
            ("即将下载游戏所需的数据", 480, 205),
            ("下载数据大小", 310, 316),
            ("1.31GB", 434, 316),
            ("可用空间", 561, 316),
            ("205.06GB", 685, 316),
            ("可能需要花费一些时间", 477, 384),
            ("OK", 480, 468),
        ]
        good = self.screen(lines)
        self.assertEqual(good.page, DOWNLOAD)
        self.assertEqual(list(good.controls), ["U"])
        self.assertEqual(self.screen(lines + [("花费100回珠", 440, 344)]).page, BLOCKED)
        self.assertEqual(self.screen(lines + [("支付", 401, 467)]).page, BLOCKED)
        self.assertEqual(
            self.screen([("4GB" if t == "1.31GB" else t, x, y) for t, x, y in lines]).page, BLOCKED
        )

    def test_only_closing_promotional_panel(self):
        lines = [("连锁礼包", 480, 70), ("S$1.48", 480, 338), ("关闭", 482, 518)]
        promo = self.screen(lines)
        self.assertEqual(promo.page, OFFER)
        self.assertEqual(list(promo.controls), ["X"])
        self.assertFalse(promo.controls["X"].claim)
        self.assertEqual(self.screen(lines + [("确认购买", 480, 389)]).page, BLOCKED)


if __name__ == "__main__":
    unittest.main(verbosity=2)
