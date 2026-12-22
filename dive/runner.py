"""Bounded feedback loop. An optional short macro shares the same input gate as direct vision."""

import asyncio
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from brain import LOCAL, Brain
from screen_risk import blocked_text
from input_permissions import require_input
from devices import ActionStale
from daily_speed import Sampling
from route_memory import RouteMemory
from run_trace import Timing
from scene import (
    BLOCKED,
    BONUS,
    DOWNLOAD,
    GIFT,
    HOME,
    LOADING,
    OFFER,
    RECEIPT,
    START,
    TABS,
    TITLE,
    TRANSITION,
    UNKNOWN,
    WISH,
    Reader,
    cv2,
    pilot,
    signature_delta,
    wait,
)

ROOT = Path(__file__).resolve().parent
TOUR = "打开任务，切换到普通任务，查看后关闭任务回到主界面。"
COLLECT = "检查日常、普通、限时任务，领取可领的免费任务奖励，再看礼物并领取免费礼物，最后回到主页。"
CHECK = "查看日常、普通、限时任务，再查看礼物，最后返回主页。"
DIRECT = "模型逐步操作"
HYBRID = "模型调用巡检"
SINGLE = "只看一步"
HOME_GOALS = {
    "进入主界面",
    "进入游戏",
    "进入主页",
    "回到主界面",
    "返回主界面",
    "返回主页",
    "进入游戏主界面",
}


class Replay:
    kind = "回放"

    def __init__(self):
        self.page = "home"
        self.route = []

    def ready(self):
        return True

    def activate(self):
        pass

    def close(self):
        pass

    def idle_token(self):
        return None

    def screen(self):
        import numpy as np

        return cv2.imdecode(
            np.fromfile(ROOT / "samples" / (self.page + ".png"), np.uint8),
            cv2.IMREAD_COLOR,
        )

    def tap(self, s, t, stop):
        pilot.abort(stop)
        move = {
            ("home", "T"): "daily",
            ("daily", "N"): "normal",
            ("normal", "D"): "daily",
            ("daily", "X"): "home",
            ("normal", "X"): "home",
            ("receipt", "K"): "title",
            ("title", "K"): "daily",
        }
        new = move.get((self.page, t.key))
        if not new:
            raise RuntimeError("回放中没有这条分支，未发送真实点击")
        self.route.append(t.key)
        self.page = new


@dataclass
class Options:
    model: str = LOCAL
    mode: str = DIRECT
    goal: str = TOUR
    allow: bool = False
    limit: int | None = 8
    timeout: int = 180
    multiframe: bool = False


def match_expected(t, n):
    if n.page in (BLOCKED, UNKNOWN, TRANSITION):
        return False
    if t.claim:
        return n.page in (TITLE, RECEIPT, "信息回执") or (
            n.page in [*TABS, GIFT] and "R" not in n.controls
        )
    if n.page in (
        TITLE,
        RECEIPT,
        "信息回执",
        "说明弹窗",
        "新手介绍",
        WISH,
        OFFER,
        BONUS,
    ):
        return True
    if t.expected == "任务列表":
        return n.page in TABS
    if t.expected:
        return n.page == t.expected
    if t.key == "K":
        return n.page in (HOME, *TABS, GIFT, TITLE, RECEIPT, "信息回执", "新手任务")
    return True


class Driver:
    def __init__(
        self, device, opts, stop=None, log=print, show=None, reader=None, brain=None
    ):
        self.dev, self.o, self.log = device, opts, log
        self.stop = stop or threading.Event()
        self.show = show or (lambda s, k: None)
        self.reader = reader or Reader()
        self.brain = brain or Brain(opts.model)
        self.brain.log = log
        self.visits = []
        self.history = []
        self.sent = set()
        self.banners = []
        self.claims = set()
        self.decisions = 0
        self.taps = 0
        self.end = 0
        self.waits = 0
        self.started = False
        self.macro = False
        self.was_script = False
        self.report = []
        self.timing = Timing()
        self.motion_reads = Sampling()
        self.routes = RouteMemory()
        self.outcome_code = None
        self.last_preview = None

    def diagnostics(self):
        return dict(
            timings=self.timing.summary(),
            captures=self.motion_reads.stats(),
            loop_blocks=self.routes.events,
            reason=self.outcome_code,
            model_rounds=self.decisions,
            step_count=self.taps,
        )

    def verify(self):
        pilot.abort(self.stop)
        if time.monotonic() > self.end:
            raise RuntimeError("到达本轮时限")

    async def cancellable(self, coro):
        pending = asyncio.create_task(coro)
        try:
            while not pending.done():
                self.verify()
                await asyncio.wait([pending], timeout=0.1)
            return pending.result()
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    def read(self):
        self.verify()
        ts = time.perf_counter()
        im = self.dev.screen()
        self.timing.add("capture", time.perf_counter() - ts)

        def perceive(im, _):
            before = time.perf_counter()
            try:
                return self.reader.see(im, self.o.allow)
            finally:
                self.timing.add("ocr", time.perf_counter() - before)

        s = self.motion_reads.see(im, perceive, exact_fixture=not hasattr(im, "shape"))
        self.verify()
        if s.signature() != self.last_preview:
            self.last_preview = s.signature()
            self.show(s, "")
        if s.page == BLOCKED:
            self.outcome_code = getattr(s, "risk_code", None) or "blocked"
            raise RuntimeError(blocked_text(s))
        return s

    def next_view(self, old=None, t=None):
        replay = self.dev.kind == "回放"
        since = time.monotonic()
        same_title = 0
        home_seen = None
        seen_change = False
        until = time.monotonic() + (
            55 if t and t.key in ("P", "U") else 14 if t and t.claim else 7
        )
        delayed = None
        while True:
            self.verify()
            if self.o.mode != SINGLE and not self.dev.ready():
                raise RuntimeError("游戏不在前台，停止执行")
            s = self.read()
            if not replay and s.page == HOME and self.dev.kind == "PC":
                # Two consistent toolbar observations are sufficient. A longer
                # fixed wait belongs to the old low-confidence full-frame check.
                mark = tuple(
                    (k, s.controls[k].xy) for k in ("T", "G") if k in s.controls
                )
                early = len(mark) == 2
                previous = home_seen[1] if home_seen is not None else ()
                moved = len(previous) != len(mark) or any(
                    k != q or max(abs(x - u), abs(y - v)) > 3
                    for (k, (x, y)), (q, (u, v)) in zip(previous, mark)
                )
                if home_seen is None or moved:
                    if time.monotonic() - since > 5:
                        self.outcome_code = "home-toolbar-not-stable"
                        raise RuntimeError("主页菜单一直未稳定，未继续点击")
                    home_seen = (time.monotonic(), mark)
                    wait(self.stop, 0.15 if early else 0.40)
                    continue
                if time.monotonic() - home_seen[0] < (0.12 if early else 0.75):
                    wait(self.stop, 0.12)
                    continue
            else:
                home_seen = None
            unclear = s.page in (UNKNOWN, TRANSITION)
            if t and t.key == "U" and unclear and time.monotonic() - since >= 10:
                s.page = LOADING
                return s
            if t and t.key == "P" and not replay:
                if s.page != START:
                    seen_change = True
                if s.page == START and not seen_change:
                    same_title += 1
                    if same_title >= 4 and time.monotonic() - since >= 8:
                        self.log("标题页仍显示 Tap To Start，已复核，补点一次")
                        self.dev.tap(s, s.controls["P"], self.stop)
                        self.taps += 1
                        seen_change = True
                        wait(self.stop, 0.8)
                        continue
                if time.monotonic() - since > 12 and s.page == START and seen_change:
                    raise RuntimeError("仍停在标题页，请核对连接或登录状态")
            if not unclear:
                if old is None:
                    return s
                if (
                    old.page == BONUS
                    and s.page == BONUS
                    and signature_delta(old.im, s.im) > 32
                ):
                    return s
                if s.page != old.page and match_expected(t, s):
                    return s
                if (
                    t.key in ("F", "M")
                    and old.page == s.page
                    and s.signature() != old.signature()
                ):
                    return s
                if (
                    t.claim
                    and s.page == old.page
                    and "R" not in s.controls
                    and signature_delta(old.im, s.im) > 4
                ):
                    if delayed is not None and time.monotonic() - delayed > 1.8:
                        return s
                    delayed = delayed or time.monotonic()
            if time.monotonic() > until or replay:
                if s.page == UNKNOWN and (not t or not t.claim):
                    return s
                if unclear and self.o.mode == SINGLE:
                    return s
                raise RuntimeError(
                    ("页面未识别" if unclear else "未验证到目标页面")
                    + "，保留现场，不重试点击"
                )
            wait(self.stop, 0.32)

    def objective(self, s):
        if s.page == OFFER:
            return "当前是广告。只点击底部白色关闭按钮，返回主页，不碰任何礼包或价格。"
        if s.page in (WISH, "说明弹窗"):
            return "当前是遮住主页的活动展示，先点右上角关闭按钮。不要选择、购买或兑换任何物品。"
        if s.page == BONUS:
            return "这是登录后奖励的展示页，选择跳过展示进入主界面。"
        if s.page == DOWNLOAD:
            return "进入游戏前有必要的游戏数据更新，已核实容量和可用空间。仅确认当前免费资源下载。"
        if s.page == START:
            return "当前是游戏标题页，点击 Tap To Start 进入游戏，不切换账号或区服。"
        if s.page in (TITLE, RECEIPT, "信息回执") and self.o.goal in (
            CHECK,
            COLLECT,
            TOUR,
        ):
            return (
                "当前仍有已获得奖励的弹窗遮挡，必须先按 OK 关闭当前弹窗才能继续巡检。"
            )
        if self.o.goal == TOUR:
            if "普通" in self.visits:
                return "已查看普通任务。只需关闭任务页回到主页。在主页选 DONE。"
            if s.page == HOME:
                return "打开任务，查看普通任务。不要打开新手任务。"
            return "进入普通任务标签。如果已经选中普通，关闭任务回到主页。"
        return self.o.goal

    def permitted(self, s):
        controls = dict(s.controls)
        if s.page == HOME and not re.search("商店|店铺|货架", self.o.goal):
            controls.pop("I", None)
        if s.page in (START, DOWNLOAD, BONUS):
            return controls
        for k in ("A", "Q", "E"):
            controls.pop(k, None)  # old mode's checkbox only allows free claims
        if self.o.mode == DIRECT:
            controls = {
                k: v
                for k, v in controls.items()
                if (s.page, k) not in self.sent and k not in self.routes.forbidden(s)
            }
        if not self.o.allow or s.page in self.claims:
            controls.pop("R", None)
        if self.o.goal == TOUR:
            controls = {k: v for k, v in controls.items() if k in "TXKBN"}
            if s.page in TABS:
                controls = {
                    k: v
                    for k, v in controls.items()
                    if k != ("N" if "普通" in self.visits else "X")
                }
        if self.o.goal in (CHECK, COLLECT):
            controls = {k: v for k, v in controls.items() if k in "TGDLNXKBR"}
        if self.o.goal in (CHECK, TOUR):
            controls.pop("R", None)
        return controls

    def scripted(self, s, choices):
        if not self.macro:
            return None
        if s.page == HOME:
            if any(tab not in self.visits for tab in TABS):
                return "T" if "T" in choices else None
            if GIFT not in self.visits:
                return "G" if "G" in choices else None
            return "DONE"
        if s.page in TABS or s.page == GIFT:
            if "R" in choices:
                return "R"
            if s.page in TABS:
                for tab, k in zip(TABS, "DNL"):
                    if tab not in self.visits:
                        return k if k in choices else None
            return "X" if "X" in choices else None
        return None

    async def recover(self, s, choices):
        self.log("陌生页面 · 正在诊断")
        self.decisions += 1
        ans, hint = await self.cancellable(
            self.brain.diagnose(s.picture(False), self.o.goal)
        )
        self.log("模型建议 · " + hint)
        self.report.append((s.page, ans.choice, ans.seconds, ans.inputs, ans.outputs))
        self.timing.add("model_roundtrip", ans.seconds)
        if ans.choice == "等待":
            return "WAIT"
        if self.o.mode == SINGLE:
            return "STOP"
        pos = s.exits.get(ans.choice)
        if not pos:
            raise RuntimeError("无法独立核实安全退出按钮，留在当前页面")
        again = self.read()
        if again.page != UNKNOWN or again.exits.get(ans.choice) != pos:
            raise RuntimeError("诊断后页面变化，未点击")
        s.add("Z", ans.choice, pos)
        choices["Z"] = s.controls["Z"]
        self.log("已复核弹窗按钮 · " + ans.choice)
        return "Z"

    async def plan(self, s, choices):
        if not choices:
            if s.page not in (UNKNOWN, TRANSITION):
                self.outcome_code = "no-untried-controls"
                raise RuntimeError("没有未尝试且仍可核实的入口，保留当前画面")
            return await self.recover(s, choices)
        labels = {k: v.label for k, v in choices.items()}
        if self.o.mode == HYBRID and not self.was_script and s.page in (HOME, *TABS):
            labels = {
                "S": "执行一次完整巡检流程，逐个检查任务和礼物并回到主页"
                + ("，包含免费领取" if self.o.allow else "，不领取"),
                **labels,
            }
        if not labels:
            raise RuntimeError("没有安全候选按钮，不做猜测")
        extra = " 优先选择 S 执行完整巡检。" if "S" in labels else ""
        if self.macro:
            extra = " 巡检遇到遮挡，优先消除已领奖励的弹窗，勿动背景按钮。"
        q = (
            self.objective(s)
            + " 当前页面："
            + s.page
            + "。"
            + extra
            + self.routes.hint(s)
        )
        self.log("模型观察 · " + s.page)
        self.decisions += 1
        ans = await self.cancellable(
            self.brain.choose(s.picture(keys=labels), q, labels, self.history)
        )
        if ans.choice not in {*labels, "STOP", "DONE", "WAIT"}:
            raise RuntimeError("候选操作已失效")
        self.log(
            f"{ans.seconds:.2f} 秒 · {ans.inputs} 入 / {ans.outputs} 出 · "
            + labels.get(ans.choice, ans.choice)
        )
        self.report.append((s.page, ans.choice, ans.seconds, ans.inputs, ans.outputs))
        self.timing.add("model_roundtrip", ans.seconds)
        return ans.choice

    async def run(self):
        self.end = time.monotonic() + self.o.timeout
        if self.o.mode not in (SINGLE, HYBRID, DIRECT) or not 1 <= self.o.limit <= 24:
            raise ValueError("无效运行选项")
        if self.dev.kind == "PC" and self.o.mode != SINGLE:
            require_input(self.dev.cam.h)
        if self.o.mode == HYBRID and self.o.goal not in (CHECK, COLLECT):
            raise RuntimeError("巡检模式需要明确的巡检目标")
        if self.o.goal == COLLECT and not self.o.allow:
            raise RuntimeError("未开启免费领取")
        start = time.monotonic()
        try:
            self.log("准备 " + self.o.model)
            await self.cancellable(self.brain.start())
            self.timing.add("provider_start", time.monotonic() - start)
            self.log(f"模型就绪 · {time.monotonic() - start:.1f} 秒")
            if self.dev.kind == "PC" and self.o.mode != SINGLE:
                self.log("等待游戏窗口就绪 · F8 可停止")
                if not self.dev.ready():
                    self.dev.activate()
                for _ in range(38):
                    if self.dev.ready():
                        break
                    wait(self.stop, 0.10)
            s = self.next_view()
            stale = 0
            while True:
                self.verify()
                self.log("识别 · " + s.page + (" · " + s.note if s.note else ""))
                if s.page == LOADING:
                    if self.o.mode == SINGLE:
                        self.log("下载进行中，不需要点击")
                        return True
                    self.log("资源下载中 · 暂停模型，不发图，不点击")
                    await self.brain.close()
                    before = time.monotonic()
                    while time.monotonic() - before < 3600:
                        wait(self.stop, 6)
                        if not self.dev.ready():
                            raise RuntimeError("游戏失去焦点，下载可继续")
                        s = self.reader.see(self.dev.screen(), self.o.allow)
                        self.show(s, "")
                        if s.page == BLOCKED:
                            raise RuntimeError("下载后出现需人工处理的页面")
                        if s.page not in (LOADING, TRANSITION, UNKNOWN):
                            break
                        if s.page == UNKNOWN:
                            wait(self.stop, 4)
                            s = self.reader.see(self.dev.screen(), self.o.allow)
                            if s.page == UNKNOWN:
                                raise RuntimeError("下载后页面未识别")
                    else:
                        raise RuntimeError("下载等待达到一小时")
                    self.end += time.monotonic() - before
                    await self.cancellable(self.brain.start())
                    s = self.next_view()
                    continue
                if not self.visits or self.visits[-1] != s.page:
                    self.visits.append(s.page)
                if s.page == HOME and self.o.goal.strip(" 。！!") in HOME_GOALS:
                    self.log("已验证 · 已进入主界面")
                    return True
                if self.o.goal == TOUR and s.page == HOME and "普通" in self.visits:
                    self.log("已验证 · 查看普通任务后回到主页")
                    return True
                choices = self.permitted(s)
                cursor = self.dev.idle_token()
                key = self.scripted(s, choices)
                if (key is None and self.decisions >= self.o.limit) or self.taps >= 24:
                    raise RuntimeError("达到本轮决策或操作上限")
                if key is None:
                    key = await self.plan(s, choices)
                else:
                    self.log(
                        "本地巡检 · " + (choices[key].label if key in choices else key)
                    )
                self.verify()
                if key == "S":
                    self.macro = True
                    self.was_script = True
                    self.log("模型已调用本地巡检")
                    s = self.next_view()
                    continue
                self.show(s, key)
                if self.o.mode == SINGLE:
                    self.log("仅预览，没有点击")
                    return True
                if key == "WAIT":
                    self.waits += 1
                    if self.waits > 2:
                        raise RuntimeError("连续等待，暂停")
                    wait(self.stop, 0.7)
                    s = self.next_view()
                    continue
                if key == "STOP":
                    self.outcome_code = "model-requested-stop"
                    raise RuntimeError("模型无法确定下一步")
                if key == "DONE":
                    if (
                        s.page in (START, DOWNLOAD, BONUS)
                        or self.o.goal.strip(" 。！!") in HOME_GOALS
                        or self.o.goal == TOUR
                        or (
                            self.o.goal in (CHECK, COLLECT)
                            and (
                                s.page != HOME
                                or not all(x in self.visits for x in [*TABS, GIFT])
                            )
                        )
                    ):
                        raise RuntimeError("模型提前结束，未验证完整目标")
                    self.log(
                        "已验证巡检返回主页"
                        if self.o.goal in (CHECK, COLLECT)
                        else "模型判断完成，请核对最终画面"
                    )
                    return True
                t = choices.get(key)
                if not t:
                    raise RuntimeError("拒绝列表外操作")
                if t.claim and (not self.o.allow or s.page in self.claims):
                    raise RuntimeError("重复或未授权领取")
                if s.page == BONUS and key == "Y":
                    if len(self.banners) >= 8 or any(
                        signature_delta(a, s.im) < 28 for a in self.banners
                    ):
                        raise RuntimeError("奖励展示没有变化，停止重复点击")
                elif (s.page, key) in self.sent:
                    raise RuntimeError("相同页面的操作已经做过，防止循环")
                if cursor != self.dev.idle_token():
                    raise RuntimeError("检测到鼠标移动，已交还控制")
                if not self.dev.ready():
                    raise RuntimeError("失去前台")
                self.verify()
                try:
                    before = time.perf_counter()
                    self.dev.tap(s, t, self.stop)
                    self.timing.add(
                        "input_preflight_and_click", time.perf_counter() - before
                    )
                except ActionStale:
                    stale += 1
                    if stale > 2:
                        raise RuntimeError(
                            "连续三次在点击前变化，已暂停；未发送本次点击"
                        )
                    self.log(f"控件已变，取消本步并重新看图 · {stale}/2（未点击）")
                    if self.dev.kind != "回放":
                        wait(self.stop, 0.12 * stale)
                    s = self.next_view()
                    continue
                stale = 0
                if s.page == BONUS and key == "Y":
                    self.banners.append(s.im)
                self.sent.add((s.page, key))
                if t.claim:
                    self.claims.add(s.page)
                self.taps += 1
                self.waits = 0
                verify_start = time.perf_counter()
                if t.claim and self.dev.kind != "回放":
                    wait(self.stop, 0.18)
                new = self.next_view(s, t)
                self.timing.add("post_click_verify", time.perf_counter() - verify_start)
                self.routes.observe(s, t, new, match_expected(t, new))
                result = s.page + "·" + t.label + " → " + new.page
                interrupted = t.expected and new.page in (
                    TITLE,
                    RECEIPT,
                    "信息回执",
                    "说明弹窗",
                    "新手介绍",
                )
                self.log(
                    ("待核实 · " if new.page == UNKNOWN or interrupted else "已验证 · ")
                    + result
                )
                self.history.append(result)
                s = new
        finally:
            await self.brain.close()
            n, a, b = self.brain.totals
            self.log(
                f"本轮 · {n} 次模型 · {self.taps} 步 · {a + b} "
                + ("本地 token" if self.o.model == LOCAL else "Codex token")
            )
