"""Home animation, actual navigation, and model replanning regression."""

import asyncio
import statistics
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brain import Answer, LOCAL
from devices import ActionStale, frame_check, safe_frame
from daily import DailyReader
from runner import Options, Replay
from scene import HOME, Scene, cv2, diff, np, signature_delta
from takeover import TAKEOVER, Takeover


def image(relative):
    return cv2.imdecode(
        np.fromfile(Path(__file__).with_name("samples") / relative, np.uint8), 1
    )


def home(im):
    s = Scene(im, HOME)
    for key, xy in dict(T=(909, 216), G=(910, 146), V=(756, 424)).items():
        s.add(key, key, xy)
    return s


class Fresh(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.warm = image("home_cycle/warm.png")
        cls.cyan = image("home_cycle/cyan.png")
        cls.s = home(cls.warm)

    def test_actual_home_rotation(self):
        t = self.s.controls["T"]
        self.assertGreater(diff(self.warm, self.cyan, *t.xy), 33)
        for a, b in ((self.warm, self.cyan), (self.cyan, self.warm)):
            s = home(a)
            for t in s.controls.values():
                self.assertTrue(safe_frame(s, b, t), t.key)

    def test_actual_menu(self):
        self.assertFalse(safe_frame(self.s, image("daily.png"), self.s.controls["T"]))

    def test_dimmed_modal(self):
        self.assertFalse(
            safe_frame(
                self.s, (self.warm * 0.64).astype(np.uint8), self.s.controls["T"]
            )
        )

    def test_hud_and_hitbox_separate(self):
        a = self.warm.copy()
        a[405:443, 716:795] = self.warm[
            414:452, 716:795
        ]  # shift the known V label by 9 px
        self.assertFalse(safe_frame(self.s, a, self.s.controls["V"]))
        b = self.warm.copy()
        b[195:237, 880:942] = 37  # opaque overlay covering the target
        self.assertFalse(safe_frame(self.s, b, self.s.controls["T"]))

    def test_real_popup(self):
        self.assertFalse(safe_frame(self.s, image("receipt.png"), self.s.controls["G"]))


class StageHub(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = image("stage_hub/before.png")
        cls.b = image("stage_hub/after.png")
        cls.s = DailyReader().see(cls.a, True)

    def test_current_game_map_moves_without_moving_its_buttons(self):
        self.assertGreater(signature_delta(self.a, self.b), 20)
        self.assertEqual(self.s.page, "关卡选择")
        self.assertEqual(set(self.s.controls), {"H", "F"})
        for t in self.s.controls.values():
            self.assertEqual(frame_check(self.s, self.b, t), (True, "stage-hub"))

    def test_map_toolbar_does_not_authorize_stale_target(self):
        b = self.a.copy()
        b[246:275, 526:655] = 0
        self.assertFalse(safe_frame(self.s, b, self.s.controls["F"]))
        self.assertFalse(safe_frame(self.s, image("receipt.png"), self.s.controls["F"]))
        self.assertFalse(
            safe_frame(self.s, (self.a * 0.60).astype(np.uint8), self.s.controls["H"])
        )


class DailyAnimation(unittest.TestCase):
    def test_task_panel_animates_outside_interactive_toolbar(self):
        a = image("daily.png")
        b = a.copy()
        b[160:453, 230:728] = 255 - np.flip(b[160:453, 230:728], axis=1)
        rd = DailyReader()
        s = rd.see(a, True)
        self.assertGreater(signature_delta(a, b), 10)
        self.assertTrue(safe_frame(s, b, s.controls["N"]))
        self.assertFalse(safe_frame(s, image("normal.png"), s.controls["N"]))


class Fake:
    def __init__(self, actions):
        self.actions = iter(actions)
        self.observed = []

    async def start(self):
        pass

    async def close(self):
        pass

    async def choose(self, img, task, opts, history):
        self.observed.append(task)
        return Answer(next(self.actions), 0, 0, 0)


class Changed(Replay):
    def __init__(self, move=True):
        super().__init__()
        self.move = move

    def tap(self, s, t, stop):
        if s.page == HOME:
            if self.move:
                self.page = "daily"  # user or game switched pages before submission
            raise ActionStale("fixture: before button down")
        return super().tap(s, t, stop)


class Replan(unittest.TestCase):
    def test_discard_only_stale_action(self):
        d = Changed()
        m = Fake(["T", "N", "DONE"])
        trace = []
        x = Takeover(
            d,
            Options(LOCAL, TAKEOVER, "查看普通任务。", False, 8),
            brain=m,
            log=trace.append,
        )
        self.assertTrue(asyncio.run(x.run()))
        self.assertEqual(d.route, ["N"])
        self.assertIn("日常", m.observed[1])
        self.assertTrue(any("重新看图" in t for t in trace))

    def test_stalled_caps_attempts_without_input(self):
        d = Changed(False)
        m = Fake(["T", "T", "T"])
        x = Takeover(
            d,
            Options(LOCAL, TAKEOVER, "查看任务。", False, 8),
            brain=m,
            log=lambda _: None,
        )
        with self.assertRaisesRegex(RuntimeError, "连续三次"):
            asyncio.run(x.run())
        self.assertEqual(d.route, [])


def bench():
    s = home(image("home_cycle/warm.png"))
    a = image("home_cycle/cyan.png")
    t = s.controls["T"]
    d = []
    for _ in range(200):
        n = time.perf_counter()
        ok = safe_frame(s, a, t)
        d.append(time.perf_counter() - n)
        assert ok
    print(f"主页复核 200 次：中位 {statistics.median(d) * 1000:.2f} ms")


if __name__ == "__main__":
    bench()
    unittest.main(verbosity=2)
