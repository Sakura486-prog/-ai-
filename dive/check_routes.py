"""Recorded stage-hub graph. No live clicks and no model requests."""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brain import Answer, LOCAL
from daily import DailyReader
from runner import Driver, Options, DIRECT, Replay
from scene import Scene, cv2, np
from takeover import TAKEOVER, Takeover


def load(name):
    p = Path(__file__).with_name("samples") / name
    return cv2.imdecode(np.fromfile(p, np.uint8), 1)


class Graph(Replay):
    def __init__(self, rd):
        super().__init__()
        self.screens = {
            "home": rd.see(load("home.png")),
            "map": rd.see(load("stage_hub/before.png")),
        }

    def see(self, s, allow):
        return s

    def screen(self):
        return self.screens[self.page]

    def tap(self, s, t, stop):
        self.route.append(t.key)
        self.page = {
            ("home", "V"): "map",
            ("map", "H"): "home",
            ("home", "T"): "story",
            ("map", "F"): "story",
        }[(self.page, t.key)]


class BrainFixture:
    def __init__(self, choices):
        self.choices = iter(choices)
        self.totals = [0, 0, 0]
        self.seen = []

    async def start(self):
        pass

    async def close(self):
        pass

    async def choose(self, im, task, opts, history):
        self.seen.append((dict(opts), task, tuple(history)))
        return Answer(next(self.choices), 0.1, 0, 0)


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rd = DailyReader()

    def test_legacy_gets_real_forward_route(self):
        d = Graph(self.rd)
        d.screens["story"] = Scene(load("stage_hub/after.png"), "主线关卡目录")
        brain = BrainFixture(["V", "F", "DONE"])
        ctl = Driver(
            d,
            Options(LOCAL, DIRECT, "查看主线关卡，停在主线目录"),
            brain=brain,
            reader=d,
            log=lambda _: None,
        )
        d.screens["story"].add("B", "返回关卡", (85, 75), expected="关卡选择")
        self.assertTrue(asyncio.run(ctl.run()))
        self.assertEqual(d.route, ["V", "F"])
        self.assertIn("F", brain.seen[1][0])
        self.assertIn("model_roundtrip", ctl.diagnostics()["timings"])
        self.assertEqual(ctl.diagnostics()["timings"]["post_click_verify"]["calls"], 2)

    def test_backtrack_is_filtered_before_next_model_call(self):
        for mode, klass in ((DIRECT, Driver), (TAKEOVER, Takeover)):
            d = Graph(self.rd)
            brain = BrainFixture(["V", "H", "STOP"])
            ctl = klass(
                d,
                Options(LOCAL, mode, "查看主线关卡。"),
                brain=brain,
                reader=d,
                log=lambda _: None,
            )
            with self.assertRaises(RuntimeError):
                asyncio.run(ctl.run())
            self.assertEqual(d.route, ["V", "H"])
            opts, task, history = brain.seen[2]
            self.assertNotIn("V", opts)
            self.assertIn("无进展往返已锁", task)
            self.assertIn("关卡选择", history[0])
            self.assertEqual(ctl.diagnostics()["loop_blocks"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
