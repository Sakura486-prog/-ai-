"""Recorded home/daily/normal; other OCR layouts are synthetic, not a device test."""

from pathlib import Path
from daily import Daily, DailyReader, JOB, SWEEP, PHASES, daily_view, localized_ocr
from scene import BLOCKED, UNKNOWN, Screen, Scene, cv2, np


def synthetic(lines):
    im = np.zeros((573, 960, 3), np.uint8)
    for txt, x, y in lines:
        im[max(34, y - 12) : y + 13, max(1, x - 55) : x + 56] = (50, 75, 230)

    def ocr(*args, **kwargs):
        return [([[x, y]] * 4, t, 0.995) for t, x, y in lines], None

    return daily_view(im, Screen(im, localized_ocr(ocr)))


class Harness:
    kind = "回放"

    def __init__(self, entry, scenes, route):
        self.pos = entry
        self.scenes = scenes
        self.route = route
        self.used = []

    def ready(self):
        return True

    def idle_token(self):
        return None

    def screen(self):
        return self.scenes[self.pos]

    def see(self, s, allow):
        return s

    def tap(self, s, t, stop):
        self.used.append((self.pos, t.key))
        self.pos = self.route[self.pos, t.key]


def run_fixtures(log=print, show=None):
    rd = DailyReader()

    def recorded(name):
        path = Path(__file__).with_name("samples") / (name + ".png")
        return rd.see(cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR))

    home = recorded("home")
    daily = recorded("daily")
    normal = recorded("normal")
    receipt = recorded("receipt")
    task_ready = recorded("daily_ready")
    title = recorded("title")
    # Add explicit simulated dispatch to this copy: retail home sample has none.
    home.add("J", "派遣", (730, 350), expected=JOB)

    def gen(*rows):
        return synthetic(list(rows))

    # Select the limit tab exactly as the retail UI does (yellow active tab).
    def tab_scene():
        lines = [
            ("任务", 480, 67),
            ("日常", 125, 151),
            ("普通", 125, 220),
            ("限时", 125, 289),
            ("关闭", 340, 510),
        ]
        im = np.zeros((573, 960, 3), np.uint8)
        im[276:303, 87:167] = (25, 195, 232)
        im[496:525, 290:390] = 195

        def ocr(*args, **kw):
            return [([[x, y]] * 4, t, 0.995) for t, x, y in lines], None

        return daily_view(im, Screen(im, ocr))

    limited = tab_scene()
    gifts = gen(("礼物", 480, 68), ("关闭", 345, 510), ("一键领取", 650, 509))
    empty = gen(("礼物", 480, 68), ("关闭", 345, 510))
    job = gen(
        ("派遣", 140, 68),
        ("空闲", 480, 214),
        ("再次派遣", 693, 467),
        ("主界面", 480, 532),
    )
    sent = gen(("派遣成功", 480, 112), ("已派遣", 480, 260), ("确定", 480, 480))
    job_done = gen(("派遣", 140, 68), ("进行中", 480, 214), ("主界面", 480, 532))
    menu = gen(("关卡", 140, 65), ("强化关卡", 620, 305), ("主界面", 480, 532))
    levels = gen(
        ("强化关卡", 145, 68),
        ("1-1", 312, 205),
        ("已通关", 470, 205),
        ("主界面", 480, 532),
    )
    stage = gen(
        ("关卡详情", 480, 91),
        ("已通关", 380, 217),
        ("扫荡", 705, 473),
        ("主界面", 480, 532),
    )
    cost = [
        ("扫荡确认", 480, 100),
        ("当前AP：25/20", 425, 190),
        ("消耗AP：10", 430, 232),
        ("扫荡次数：1", 460, 278),
        ("确认扫荡", 604, 466),
    ]
    gift_receipt = gen(
        ("获得奖励", 480, 72), ("已获得以下奖励", 481, 110), ("OK", 478, 465)
    )
    sweep = gen(*cost)
    result = gen(("扫荡完成", 480, 90), ("获得奖励", 480, 218), ("关闭", 480, 470))
    scenes = locals().copy()
    route = {
        ("home", "T"): "task_ready",
        ("task_ready", "R"): "receipt",
        ("receipt", "K"): "title",
        ("title", "K"): "daily",
        ("daily", "N"): "normal",
        ("normal", "L"): "limited",
        ("limited", "X"): "home",
        ("daily", "X"): "home",
        ("home", "G"): "gifts",
        ("gifts", "R"): "gift_receipt",
        ("gift_receipt", "K"): "empty",
        ("empty", "X"): "home",
        ("home", "J"): "job",
        ("job", "E"): "sent",
        ("sent", "K"): "job_done",
        ("job_done", "H"): "home",
        ("home", "V"): "menu",
        ("menu", "M"): "levels",
        ("levels", "C"): "stage",
        ("stage", "Q"): "sweep",
        ("sweep", "A"): "result",
        ("result", "K"): "stage",
        ("stage", "H"): "home",
    }
    h = Harness("home", scenes, route)
    d = Daily(h, h, log=log, show=show)
    assert d.run() and d.sweep_count == d.job_count == 1 and h.pos == "home"
    assert (
        h.used.count(("task_ready", "R")) == 2
        and d.outcomes["收尾领奖"] == "已验证补领"
    )
    from devices import ActionStale

    class BeforeClaimStale(Harness):
        failed = False

        def tap(self, s, t, stop):
            if self.pos == "task_ready" and t.key == "R" and not self.failed:
                self.failed = True
                raise ActionStale("fixture: resource button changed before any input")
            return super().tap(s, t, stop)

    trial = BeforeClaimStale("home", scenes, route)
    recovered = Daily(trial, trial, log=lambda _: None)
    assert recovered.run() and trial.failed
    assert recovered.pending is None and trial.used.count(("task_ready", "R")) == 2
    log("领奖前画面变化：丢掉未发送动作，重读后每阶段只发送 1 次。")
    split = [
        ("掃蕩確認", 480, 100),
        ("當前AP", 370, 190),
        ("25/20", 470, 190),
        ("消耗AP", 370, 230),
        ("10", 470, 230),
        ("掃蕩次數：1", 460, 278),
        ("確認掃蕩", 604, 466),
    ]
    s = gen(*split)
    assert s.page == SWEEP and (s.ap, s.cost) == (25, 10)
    assert "A" not in gen(*(split + [("12", 490, 230)])).controls
    for case in (
        cost + [("消耗回珠", 500, 330)],
        [t for t in cost if "当前AP" not in t[0]],
        [("当前AP：5/20", x, y) if "当前AP" in t else (t, x, y) for t, x, y in cost],
        [("扫荡次数：2", x, y) if "次数" in t else (t, x, y) for t, x, y in cost],
    ):
        assert "A" not in synthetic(case).controls
    # Reapply only after a named stage and a fresh confirmation with the expected subtraction.
    named = gen(
        ("关卡详情", 480, 91),
        ("1-1", 243, 115),
        ("已通关", 380, 217),
        ("扫荡", 705, 473),
        ("主界面", 480, 532),
    )
    second = gen(
        *[("当前AP：15/20", x, y) if "当前AP" in t else (t, x, y) for t, x, y in cost]
    )
    scenes.update(stage=named, again=named, second=second, end_result=result)
    r2 = dict(route)
    r2[("result", "K")] = "again"
    r2[("again", "Q")] = "second"
    r2[("second", "A")] = "end_result"
    r2[("end_result", "K")] = "stage"
    h = Harness("home", scenes, r2)
    d = Daily(h, h, log=lambda _: None)
    assert d.run() and d.sweep_count == 2 and h.pos == "home"
    log("连续扫荡：同一关卡，25 → 15 AP 复核成功；两次结算，余量不足后自动收尾。")
    scenes["second"] = sweep
    h = Harness("home", scenes, r2)
    d = Daily(h, h, log=lambda _: None)
    try:
        d.run()
    except RuntimeError as e:
        assert (
            "未对上" in str(e) and d.sweep_count == 1 and ("second", "A") not in h.used
        )
    else:
        raise AssertionError("AP 未变化却继续扫荡")
    # Simulate process loss immediately after the AP input. Restart the *normal*
    # run loop from its write-ahead progress, with the result still open.
    from daily_state import Ledger
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix="phantom-daily-") as tmp:
        ledger = Ledger(tmp, "fixture")

        class Interrupted(Harness):
            def tap(self, s, t, stop):
                super().tap(s, t, stop)
                if t.key == "A":
                    raise RuntimeError("fixture: crash immediately after tap")

        h = Interrupted("home", scenes, route)
        with ledger.acquire():
            d = Daily(h, h, ledger=ledger, log=lambda _: None)
            try:
                d.run()
            except RuntimeError as err:
                assert "fixture: crash" in str(err)
            else:
                raise AssertionError("missing injected interruption")
            assert ledger.load()["pending"]["key"] == "A"
        h2 = Harness(h.pos, scenes, route)
        with ledger.acquire():
            d = Daily(h2, h2, ledger=ledger, log=lambda _: None)
            assert (
                d.run() and h2.pos == "home" and not any(k == "A" for _, k in h2.used)
            )
            assert "跳过" in d.outcomes[PHASES[3]] and ledger.load() == {}
        log("断点恢复：扣 AP 输入后中断，再开只收尾，未重复扫荡。")
    original_scenes = dict(scenes, stage=stage)
    # Real home sample has no explicit dispatch; incomplete/unproven stages are skipped.
    nojob = recorded("home")
    locked = gen(
        ("强化关卡", 145, 68),
        ("1-1", 312, 205),
        ("未通关", 470, 205),
        ("主界面", 480, 532),
    )
    scenes.update(home=nojob, levels=locked)
    route[("levels", "H")] = "home"
    h = Harness("home", scenes, route)
    d = Daily(h, h, log=lambda _: None)
    assert d.run()
    assert (
        ("sweep", "A") not in h.used
        and not d.job_count
        and not d.sweep_count
        and h.pos == "home"
    )
    assert daily.dispatch_state == "disabled" and "未启用" in d.outcomes["派遣"]
    # Deliberately constructed contrast, not a retail unlock: transplant the *enabled*
    # challenge button from the normal-task screenshot into the dispatch row of daily.
    bright = daily.im.copy()
    bright[316:354, 766:873] = normal.im[316:354, 766:873]
    linked = rd.see(bright, True)
    assert linked.dispatch_state == "enabled" and linked.controls["J"].xy[1] > 300

    class ViaTask(Harness):
        def tap(self, s, t, stop):
            if (
                self.pos == "home"
                and t.key == "T"
                and self.used.count(("home", "T")) == 1
            ):
                self.used.append(("home", "T"))
                self.pos = "linked"
                return
            return super().tap(s, t, stop)

    scenes.update(daily=linked, linked=linked)
    r3 = dict(route)
    r3[("linked", "J")] = "job"
    h = ViaTask("home", scenes, r3)
    d = Daily(h, h, log=lambda _: None)
    assert d.run() and d.job_count == 1 and ("linked", "J") in h.used
    log(
        "派遣备用入口：真实历史图识别到禁用；合成启用对照只点派遣同行的挑战，再次核实派遣页。"
    )
    # Model is fully injected: one real loop recovery, plus refusals for a
    # low-confidence diagnosis, an extra coordinate field, and a stale button.
    from daily_vision import SecondaryVision, visual_exit
    import threading

    class FakeVision:
        async def start(self):
            pass

        async def close(self):
            pass

        async def daily_scene(self, img):
            assert img.size == (740, 460)
            return {"page": "NOTICE", "confidence": 0.98, "evidence": ["说明", "关闭"]}

    popup = gen(("教程", 740, 190), ("关闭", 660, 478))
    assert popup.page == UNKNOWN and popup.exits == {"关闭": (660, 478)}
    replay = Harness(
        "popup", dict(original_scenes, popup=popup), route | {("popup", "X"): "home"}
    )
    v = SecondaryVision(
        "Qwen3-VL-4B", 1, threading.Event(), lambda _: None, brain=FakeVision()
    )
    d = Daily(replay, replay, log=lambda _: None, vision=v)
    assert d.run() and v.calls == 1 and replay.used[0] == ("popup", "X")
    raw = {"page": "NOTICE", "confidence": 0.98, "evidence": ["说明", "关闭"]}
    assert visual_exit(popup, popup, dict(raw, confidence=0.59)) is None
    stale = Scene(popup.im, UNKNOWN, exits={"关闭": (667, 478)})
    assert visual_exit(stale, popup, raw) is None
    assert visual_exit(Scene(popup.im, BLOCKED), popup, raw) is None
    try:
        visual_exit(popup, popup, dict(raw, x=660))
    except ValueError:
        pass
    else:
        raise AssertionError("model coordinates accepted")
    log(
        "OpenSkydive 视觉流程：模拟识别说明并点已复核关闭；低置信、坐标输出、按钮变化、敏感页均不通过。"
    )
    log(
        "回放通过：真实旧图的主页和任务识别、合成派遣/扫荡链、无入口跳过、四类资源保护。没有实机点击或模型调用。"
    )
    return 0
