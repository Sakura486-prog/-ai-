"""Contextual safety, ordinary browsing and opt-in vision transport tests."""

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from screen_risk import assess
from daily import DailyReader, MAP
from scene import SHOP, Scene, BLOCKED, TRANSITION, np
from takeover import TAKEOVER, Takeover
from brain import LOCAL
from runner import Options
from acceptance import load, Fake
from deepseek_vision import DeepSeekVision, MODEL, URL


def synthetic(rows, im=None):
    def ocr(*args, **kw):
        return [([[x, y]] * 4, t, 0.99) for t, x, y in rows], None

    r = DailyReader(ocr)
    return r.see(im if im is not None else np.zeros((573, 960, 3), np.uint8), True)


def words(rows):
    return [(*r, 0.99) for r in rows]


HUB_FADE = [("关卡", 104, 67), ("主界面", 494, 538), ("扭蛋", 635, 534)]
SHOP_LABEL = [
    ("商店", 104, 66),
    ("主界面", 494, 538),
    ("强化·编成", 185, 534),
    ("扭蛋", 635, 534),
]


class Risk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = load()
        cls.rd = DailyReader()

    def test_real_stable_map_and_transitional_footer(self):
        self.assertEqual(self.rd.see(self.images["stage"], True).page, MAP)
        self.assertIsNone(assess(words(HUB_FADE)))
        stage = synthetic(HUB_FADE, self.images["stage"])
        self.assertEqual(stage.page, TRANSITION)
        self.assertFalse(stage.controls)

    def test_banners_and_task_requirement_not_spend(self):
        self.assertIsNone(assess(words([("扭蛋", 114, 163), ("主界面", 493, 538)])))
        self.assertIsNone(
            assess(
                words([("任务", 480, 65), ("累计消耗100AP", 380, 210)]), task_sheet=True
            )
        )
        self.assertIsNone(
            assess(words([("请选择关卡", 480, 65), ("主界面", 493, 538)]))
        )

    def test_actual_like_hard_scope_remains_blocked(self):
        cases = [
            ([("请输入验证码", 460, 173), ("主界面", 493, 538)], "account"),
            (
                HUB_FADE + [("购买确认", 480, 160), ("支付金额￥12", 485, 302)],
                "payment",
            ),
            (HUB_FADE + [("扭蛋", 480, 82), ("10连", 700, 399)], "payment"),
            (HUB_FADE + [("是否使用体力", 480, 175), ("确认", 590, 467)], "resource"),
            (HUB_FADE + [("取消", 386, 467), ("确定", 590, 467)], "confirm"),
        ]
        for rows, code in cases:
            with self.subTest(code=code):
                scene = synthetic(rows)
                self.assertEqual(scene.page, BLOCKED)
                self.assertEqual(scene.risk_code, code)
                self.assertFalse(scene.controls)

    def test_shop_browse_is_not_purchase(self):
        shelf = synthetic(SHOP_LABEL + [("价格￥12", 716, 190), ("购买", 721, 387)])
        self.assertEqual(shelf.page, SHOP)
        self.assertEqual(list(shelf.controls), ["H"])
        self.assertFalse(getattr(shelf, "ground_words", ()))
        for rows in (
            SHOP_LABEL + [("购买确认", 480, 156), ("支付￥12", 480, 259)],
            SHOP_LABEL + [("价格￥12", 484, 265), ("确定", 550, 420)],
        ):
            self.assertEqual(synthetic(rows).risk_code, "payment")

    def test_takeover_waits_for_ordinary_map_fade(self):
        scenes = (
            self.rd.see(self.images["home"], False),
            synthetic(HUB_FADE, self.images["stage"]),
            self.rd.see(self.images["stage"], False),
        )

        class Replay:
            kind = "回放"

            def __init__(self):
                self.i = 0
                self.sent = []

            def ready(self):
                return True

            def idle_token(self):
                return None

            def screen(self):
                s = scenes[self.i]
                if self.i == 1:
                    self.i = 2
                return s

            def tap(self, s, t, stop):
                self.sent.append(t.key)
                self.i = 1

        d = Replay()
        run = Takeover(
            d,
            Options(LOCAL, TAKEOVER, "打开关卡总览。", False, 7),
            log=lambda _: None,
            brain=Fake("V", "DONE"),
        )
        self.assertTrue(asyncio.run(run.run()))
        self.assertEqual(d.sent, ["V"])

    def test_verified_inert_popup_closes_then_replans(self):
        home = self.rd.see(self.images["home"], False)
        checked = Scene(
            self.images["receipt"].copy(), "说明弹窗", note="只包含普通说明"
        )
        checked.add("X", "关闭普通说明", (480, 468))
        stage = self.rd.see(self.images["stage"], False)

        class Popup:
            kind = "回放"

            def __init__(self):
                self.pos = 0
                self.sent = []

            def ready(self):
                return True

            def idle_token(self):
                return None

            def screen(self):
                return (home, checked, stage)[self.pos]

            def tap(self, _s, t, _stop):
                self.sent.append(t.key)
                self.pos += 1

        dev = Popup()
        model = Fake("V", "DONE")
        run = Takeover(
            dev,
            Options(LOCAL, TAKEOVER, "打开关卡总览。", False, 7),
            log=lambda _: None,
            brain=model,
        )
        self.assertTrue(asyncio.run(run.run()))
        self.assertEqual(dev.sent, ["V", "X"])
        self.assertEqual(len(model.menu), 2)


class Body:
    def __init__(self, raw):
        self.raw = raw

    async def iter_chunked(self, k):
        yield self.raw


class Reply:
    def __init__(self, status, raw):
        self.status = status
        self.content = Body(raw)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class FakeSession:
    def __init__(self, status=200, raw=None):
        self.raw = (
            raw
            or json.dumps(
                {
                    "choices": [{"message": {"content": '{"choice":"G"}'}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 3},
                }
            ).encode()
        )
        self.status = status
        self.requests = []
        self.closed = False

    def post(self, url, **params):
        self.requests.append((url, params))
        return Reply(self.status, self.raw)

    async def close(self):
        self.closed = True


class Provider(unittest.TestCase):
    def test_opt_in_payload_and_session_disposal(self):
        key = "fake_test_secret_abcd"
        with self.assertRaises(RuntimeError):
            DeepSeekVision(key)
        mock = FakeSession()

        async def go():
            v = DeepSeekVision(key, approved=True, session_factory=lambda **_: mock)
            await v.start()
            self.assertEqual(mock.requests, [])
            self.assertEqual(
                await v.ask(
                    "data:image/jpeg;base64,AAAA", "mock goal", "mock prompt", {}
                ),
                ('{"choice":"G"}', 12, 3),
            )
            await v.close()
            self.assertIsNone(v._key)

        asyncio.run(go())
        url, p = mock.requests[0]
        self.assertEqual(url, URL)
        self.assertEqual(p["json"]["model"], MODEL)
        self.assertFalse(p["allow_redirects"])
        self.assertIn("image_url", p["json"]["messages"][-1]["content"][0])
        self.assertNotIn(key, json.dumps(p["json"]))
        self.assertTrue(mock.closed)

    def test_error_never_retries_or_switches(self):
        for mock in (FakeSession(429), FakeSession(raw=b"not json")):

            async def go():
                v = DeepSeekVision(
                    "fake_test_secret_abcd",
                    approved=True,
                    session_factory=lambda **_: mock,
                )
                await v.start()
                try:
                    with self.assertRaises(RuntimeError):
                        await v.ask(
                            "data:image/jpeg;base64,AAAA",
                            "mock goal",
                            "mock prompt",
                            {},
                        )
                finally:
                    await v.close()

            asyncio.run(go())
            self.assertEqual(len(mock.requests), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
