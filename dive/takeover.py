"""OpenSkydive owns the click sequence. Local OCR mints scoped game controls."""

from collections import Counter
import re
import time
from screen_risk import blocked_text

from brain import LOCAL, DEEPSEEK, HELIUM
from daily import Daily, DailyReader, JOB, MAP, RESULT, SENT, STAGE, SWEEP
from daily_speed import Sampling
from grounding import (CONTENT, REASONS, candidates as ground_candidates, check_proposal, to_model_xy, clean)
from goal_state import GoalState
from input_permissions import require_input
from devices import ActionStale
from steering import SteeringInterrupted
from daily_vision import masked, verdict, visual_exit, visual_navigation
from runner import Driver
from scene import (
    BLOCKED,
    BONUS,
    HOME,
    OFFER,
    RECEIPT,
    SHOP,
    START,
    TABS,
    TITLE,
    TRANSITION,
    UNKNOWN,
    WISH,
    Scene,
    signature_delta,
    wait,
)

TAKEOVER = "AI 接管 · OpenSkydive"
TURBO = "Turbo · AI 接管"
AI_MODES = (TAKEOVER,TURBO)
TAKEOVER_GOAL = "先看普通任务，再回主页打开礼物。停在礼物页，不领取。"
RISK_KEYS = {"A", "E", "R", "Q"}


class ResourceReceiptUnknown(RuntimeError):
    """A resource action was committed but lacks sufficient confirmation."""


def expected(old, key, new):
    p, q = old.page, new.page
    if q in (UNKNOWN, TRANSITION, BLOCKED):
        return False
    if key == "A":
        return q == RESULT
    if key == "Q":
        return q == SWEEP
    if key == "E":
        return q == SENT or (
            q == JOB and new.note == "进行中" and "E" not in new.controls
        )
    if key == "R":
        return q in (RECEIPT, TITLE, "信息回执") or (
            q == p and "R" not in new.controls and signature_delta(old.im, new.im) > 4
        )
    if (
        q
        in (
            RECEIPT,
            TITLE,
            "信息回执",
            WISH,
            OFFER,
            "说明弹窗",
            "视觉确认说明",
            "功能未解锁",
            "新手介绍",
        )
        and q != p
    ):
        return True
    if key == "Z":
        return q != p or sorted(w[0] for w in ground_candidates(new)) != sorted(w[0] for w in ground_candidates(old))
    want = old.controls[key].expected
    if want == "任务列表":
        return q in TABS
    if want:
        return q == want
    if p == HOME and key == "V":
        return q in (MAP, STAGE, "功能页面")
    if p == MAP and key == "M":
        return q == STAGE or (q == MAP and old.note != new.note)
    return q != p or new.signature() != old.signature()


class Takeover(Driver):
    def __init__(
        self,
        device,
        opts,
        stop=None,
        log=print,
        show=None,
        reader=None,
        brain=None,
        cloud_allowed=False,
    ):
        if opts.model != LOCAL and not (
            opts.model in ("gpt-6-luna", DEEPSEEK, *HELIUM) and cloud_allowed
        ):
            raise ValueError("AI 接管的外部视觉需要本轮授权")
        super().__init__(device, opts, stop, log, show, reader or DailyReader(), brain)
        self.sampling = Sampling()
        self.last_confirm = False
        self.ap_rule = None
        self.stage_id = None
        self.preview_sig = None
        self.macro_used = False
        self.macro_taps = 0
        self.nav_counts = Counter()
        self.macro_failed = False
        self.macro_summary = None
        self.macro_factory = None  # injection only for offline testing
        self.ground_attempts = Counter()
        self.ground_failures = Counter()
        self.rejected_points = set()
        self.ground_notes = {}
        self.optical_recoveries = 0
        self.grounded_clicks = 0
        self.goal_state = GoalState(opts.goal)

    def diagnostics(self):
        d = super().diagnostics()
        d["captures"] = self.sampling.stats()
        d["macro_steps"] = self.macro_taps
        d["grounded_steps"] = self.grounded_clicks
        d["ground_reasons"] = dict(self.ground_failures)
        d["ground_recovered"] = self.optical_recoveries
        return d

    def frame(self):
        self.verify()
        if not self.dev.ready():
            raise RuntimeError("游戏已离开前台")
        t = time.perf_counter()
        im = self.dev.screen()
        self.timing.add("capture", time.perf_counter() - t)

        def perceive(a, b):
            if self.dev.kind == "回放" and isinstance(a, Scene):
                return a
            t = time.perf_counter()
            try:
                return self.reader.see(a, b)
            finally:
                self.timing.add("ocr", time.perf_counter() - t)

        s = self.sampling.see(
            im,
            perceive,
            exact_fixture=not hasattr(im, "shape"),
        )
        if (observer := getattr(self.dev,"preview_classified",None)) is not None:
            observer(s)
        if s.signature() != self.preview_sig:
            self.preview_sig = s.signature()
            self.show(s, "")
        if s.page == BLOCKED:
            self.outcome_code = getattr(s, "risk_code", None) or "blocked"
            raise RuntimeError(blocked_text(s))
        return s

    def buttons(self, s):
        available = {}
        for k, t in s.controls.items():
            if (
                k == "I"
                and s.page == HOME
                and not re.search("商店|店铺|货架", self.o.goal)
            ):
                continue
            if k == "U":
                continue  # no downloads or operating-system control
            if k in RISK_KEYS and (
                not self.o.allow
                or {
                    "A": re.search(
                        r"(?:不|别|勿|不要)(?:扣|用|消耗|进行)?(?:AP|体力|扫荡)",
                        self.o.goal,
                        re.I,
                    ),
                    "Q": re.search(
                        r"(?:不|别|勿|不要)(?:扣|用|消耗|进行)?(?:AP|体力|扫荡)",
                        self.o.goal,
                        re.I,
                    ),
                    "R": re.search(r"(?:不|别|勿|不要)(?:自动|帮我)?领取", self.o.goal),
                    "E": re.search(r"(?:不|别|勿|不要)(?:自动|帮我)?派遣", self.o.goal),
                }.get(k)
            ):
                continue
            if k == "A" and (
                not self.last_confirm
                or (self.ap_rule and (s.ap, s.cost) != self.ap_rule)
            ):
                continue
            if k == "E" and s.page != JOB:
                continue
            if k == "Q" and (
                len([t for t in self.sent if t[:2] == (SWEEP, "A")]) >= 6
                or (self.ap_rule and (not self.stage_id or s.note != self.stage_id))
            ):
                continue
            if t.claim and s.page in self.claims:
                continue
            identity = self.ident(s, k)
            if (k in RISK_KEYS and identity in self.sent) or self.nav_counts[
                identity
            ] >= 2:
                continue
            available[k] = t
        return {k: t for k, t in available.items() if k not in self.routes.forbidden(s)}

    def ident(self, s, k):
        if k == "A":
            return s.page, k, s.ap, s.cost
        if k == "Q":
            return s.page, k, s.note, self.ap_rule
        if s.page in (MAP, STAGE) and k in ("B", "H", "M", "C", "Q"):
            return s.page, k, s.note
        return s.page, k

    @staticmethod
    def point_id(s, w):
        return s.page, s.note[:36], w[0], w[1] // 40, w[2] // 32

    def ground_key(self, s):
        return s.page, s.note[:36], tuple(sorted(self.point_id(s, w)[2:] for w in ground_candidates(s)))

    def possible_points(self, s):
        return tuple(
            w for w in ground_candidates(s)
            if self.point_id(s, w) not in self.rejected_points
            and self.point_id(s, w) not in self.sent
        )

    def ground_reject(self, s, reason, tried=None):
        self.ground_failures[reason] += 1
        marker = self.ground_key(s)
        self.ground_notes[marker] = REASONS[reason]
        if tried is not None:
            self.rejected_points.add(self.point_id(s, tried))
        self.log(f"跳过本步定位 · {REASONS[reason]}（未点击）")
        getattr(self.dev, "trace", lambda **_: None)(
            event="grounding-rejected", page=s.page, key="POINT", reason=reason
        )

    def accepted_point(self, fresh, before, word, method):
        if self.ground_notes.pop(self.ground_key(before), None):
            self.optical_recoveries += 1
        self.log("AI 自行定位 · " + fresh.controls["Z"].label + "（已复核" + method + "）")
        getattr(self.dev, "trace", lambda **_: None)(
            event="grounding-verified", page=fresh.page, key="Z", reason=method
        )
        return fresh, self.point_id(before, word)

    def selected_point(self, s, word):
        x, y = to_model_xy(*word[1:3])
        result, reason = check_proposal(
            dict(action="POINT", x=x, y=y, label=word[0], evidence="visible_label"),
            s, again := self.frame(),
        )
        if result is None:
            self.ground_reject(s, reason, word)
            return again, None
        return self.accepted_point(result, s, word, "game-control")

    async def locate(self, s):
        marker = self.ground_key(s)
        while self.ground_key(s) == marker and self.ground_attempts[marker] < 2:
            words = self.possible_points(s)
            if not words or self.decisions >= self.o.limit:
                break
            attempt = self.ground_attempts[marker]
            self.ground_attempts[marker] += 1
            prompt = self.o.goal
            if attempt and marker in self.ground_notes:
                hints = ["%s (%d,%d)" % (w[0], *to_model_xy(*w[1:3])) for w in words]
                prompt += "\n上一次没有点击：" + self.ground_notes[marker] + "。根据新截图纠正。"
                prompt += "只可选择符合目标且确实可见的按钮；参考其千分中心：" + "；".join(hints) + "。"
            raw, seconds, *_ = await self.cancellable(
                self.brain.ground(s.picture(marked=False), prompt, tuple(w[0] for w in words))
            )
            self.decisions += 1
            self.timing.add("model_roundtrip", seconds)
            again = self.frame()
            result, reason = check_proposal(raw, s, again)
            if result is not None:
                t = result.controls["Z"]
                word = next((w for w in words if max(abs(w[1]-t.xy[0]), abs(w[2]-t.xy[1])) <= 5), None)
                if word is not None:
                    return self.accepted_point(result, s, word, "fresh-label")
                reason = "blocked-target"
            self.ground_reject(s, reason)
            s = again
            if reason in ("changed-page", "model-no-target", "blocked-target"):
                # If nothing was clearly identified, return to planning instead
                # of spending an extra inference trying the same uncertain click.
                self.ground_attempts[marker] = 2
                break
        return s, None

    async def repair(self, s):
        if s.page not in (UNKNOWN, TRANSITION):
            return s
        if self.decisions >= self.o.limit:
            raise RuntimeError("达到模型调用上限")
        self.decisions += 1
        t = time.perf_counter()
        raw = await self.cancellable(self.brain.daily_scene(masked(s)))
        self.timing.add("model_roundtrip", time.perf_counter() - t)
        p, c, _ = verdict(raw)
        self.log(f"视觉接管 · 陌生页面分类 {p} {c:.2f}")
        new = self.frame()
        if new.page not in (UNKNOWN, TRANSITION):
            return new
        repair = visual_exit(new, s, raw) or visual_navigation(new, s, raw)
        if repair is not None:
            return repair
        if p == "LOADING" and self.dev.kind != "回放":
            end = time.monotonic() + 4
            while time.monotonic() < end and new.page in (TRANSITION, UNKNOWN):
                wait(self.stop, 0.2)
                new = self.frame()
            if new.page not in (UNKNOWN, TRANSITION):
                return new
        raise RuntimeError("视觉无法复核可操作控件，保留当前画面")

    async def settle(self, s, k):
        end = time.monotonic() + (3.2 if k == "Z" else 9)
        transition_polls = 0
        while True:
            after = self.frame()
            if (
                after.page == TRANSITION
                and time.monotonic() < end
                and transition_polls < 5
            ):
                transition_polls += 1
                if self.dev.kind != "回放":
                    wait(self.stop, 0.23)
                continue
            if expected(s, k, after):
                return after, True
            # Unknown following any resource action is never an invitation
            # to click again or dismiss a potential spending confirmation.
            if self.dev.kind == "回放" or time.monotonic() >= end:
                if k in RISK_KEYS:
                    raise ResourceReceiptUnknown("没有得到资源动作回执，不重复发出")
                return after, False
            wait(self.stop, 0.14)

    def can_use_daily(self, s):
        return (
            self.o.allow
            and not self.macro_used
            and not re.search(
                r"(?:不|别|勿|不要|不用|禁止)(?:调用|使用|自动|帮我)?(?:一键日常|派遣|扫荡|领取|消耗)",
                self.o.goal,
            )
            and s.page == HOME
            and re.search(
                r"代肝|做日常|清日常|日课|一键日常|任务.*派遣.*扫荡", self.o.goal
            )
            and (self.dev.kind != "回放" or self.macro_factory)
        )

    def daily_tool(self):
        self.macro_used = True
        self.log("AI 调用 · 已验证的日常流程；完成后交回 AI 复核")
        if self.macro_factory is not None:
            return self.macro_factory(self)
        from daily_state import for_device

        with for_device(self.dev).acquire() as journal:
            ctl = Daily(self.dev, self.reader, self.log, self.stop, journal, self.show)
            try:
                ctl.run()
            except SteeringInterrupted:
                if ctl.pending:
                    raise ResourceReceiptUnknown("已发出的资源操作尚未确认，保留回执记录，不会重发")
                raise
            except RuntimeError as err:
                self.macro_failed = True
                self.verify()
                if ctl.pending:
                    raise ResourceReceiptUnknown(
                        "快速流程有未确认的领取、派遣或 AP 操作；不会重复"
                    ) from err
                if ctl.last_scene is None or ctl.last_scene.page == BLOCKED:
                    raise
                self.log("快速流程交回 AI · " + str(err))
            finally:
                self.macro_taps = ctl.steps
            return "；".join(p + ":" + v for p, v in ctl.outcomes.items())

    def safe_retreat(self, s):
        if s.page == CONTENT and not self.possible_points(s):
            if re.search(r"(?:保留|停在|停留|只看|不要关闭).{0,8}(?:选择|列表|目录|菜单|面板)", self.o.goal):
                return None
            key = "X"
        elif s.page == SHOP and not re.search("商店|店铺|货架", self.o.goal):
            key = "H"
        elif s.page in (
            OFFER,
            WISH,
            "功能未解锁",
            "说明弹窗",
            "视觉确认说明",
            "新手介绍",
        ):
            if re.search(
                r"(?:查看|阅读|不要关闭).{0,6}(?:公告|说明|礼包|心愿|介绍)", self.o.goal
            ):
                return None
            key = "X"
        else:
            return None
        if key not in s.controls or self.nav_counts[self.ident(s, key)]:
            return None
        return key

    async def run(self):
        self.end = time.monotonic() + self.o.timeout
        if self.dev.kind == "PC":
            require_input(self.dev.cam.h)
        t0 = time.monotonic()
        try:
            await self.cancellable(self.brain.start())
            self.timing.add("provider_start", time.monotonic() - t0)
            mode = {LOCAL: "本机", DEEPSEEK: "DeepSeek Flash（独立 API）"}.get(
                self.o.model, "GPT-6 Luna（Codex CLI）"
            )
            self.log(
                f"模型就绪 · OpenSkydive {mode}；启动 {time.monotonic() - t0:.1f} 秒"
            )
            if self.dev.kind == "PC" and not self.dev.ready():
                self.dev.activate()
                for _ in range(30):
                    if self.dev.ready():
                        break
                    wait(self.stop, 0.1)
            s = self.frame()
            stale = 0
            while self.decisions < self.o.limit and self.taps < 24:
                if not self.possible_points(s) and not s.controls:
                    s = await self.repair(s)
                self.verify()
                if self.decisions >= self.o.limit:
                    break
                self.goal_state.observe(s)
                opts = self.buttons(s)
                preferred = self.goal_state.preferred(s, opts)
                cursor = self.dev.idle_token()
                labels = {k: t.label for k, t in opts.items()}
                marker = self.ground_key(s)
                current_points = self.possible_points(s)
                points = {}
                # A recognised ordinary chooser can expose its independently
                # located buttons directly in the first model roundtrip.
                if s.page == CONTENT:
                    for i, w in enumerate(current_points[:5], 1):
                        points[f"P{i}"] = w
                        labels[f"P{i}"] = "打开 " + w[0]
                    goal_text = clean(self.o.goal)
                    requested = {
                        tag: word for tag, word in points.items() if word[0] in goal_text
                        and not re.search(r"(?:不要|禁止|别|不)(?:打开|选择|进入)?" + re.escape(word[0]), goal_text)
                    }
                    if requested and not re.search(r"(?:关闭|退出|返回).{0,5}(?:选单|面板|当前页)", goal_text):
                        points = requested
                        labels = {tag: labels[tag] for tag in points}
                elif current_points and self.ground_attempts[marker] < 2:
                    labels["POINT"] = "定位画面中尚未编号的普通导航按钮"
                if preferred:
                    labels = {preferred: labels[preferred]}
                    points = {}
                if not labels:
                    if (
                        self.history and self.history[-1].endswith("（已核实）")
                        and s.page not in (UNKNOWN, TRANSITION)
                        and self.goal_state.done(s)
                        and self.decisions < self.o.limit
                    ):
                        verified = await self.cancellable(self.brain.choose(
                            s.picture(marked=False),
                            self.o.goal + "。当前是已进入的【" + s.page + "】；只核对目标是否已完成。",
                            {}, self.history,
                        ))
                        self.decisions += 1
                        self.timing.add("model_roundtrip", verified.seconds)
                        if verified.choice == "DONE":
                            self.log("模型核对目标已达成 · 最终页 " + s.page)
                            return True
                    self.outcome_code = "no-local-candidate"
                    hint = self.ground_notes.get(marker)
                    raise RuntimeError(
                        ("这步没有点击：" + hint + "；" if hint else "")
                        + "本页没有可继续核实的按钮，保留画面"
                    )
                use_daily = self.can_use_daily(s)
                asked_tool = bool(
                    re.search(
                        r"调用.{0,5}一键日常|用一键日常|执行一键日常", self.o.goal
                    )
                )
                if use_daily:
                    label = "调用已验证的一键日常，结束后由你看画面复核。"
                    labels = {"S": label} if asked_tool else {"S": label, **labels}
                self.log("AI 观察 · " + s.page)
                task = (
                    self.o.goal
                    + "\n当前页面明确是【"
                    + s.page
                    + "】。"
                    + "最近步骤均由画面复核；目标尚有任何未完成部分就选择下一步。"
                    + "若目标只要求打开某页，到达后选 DONE，不点其它按钮。"
                    + (
                        "当前这个页面是内容选择目录：先找用户要进入的内容。"
                        if s.page == CONTENT else "只把真正挡住当前目标的说明或奖励回执关掉。"
                    )
                )
                if self.macro_summary:
                    task += (
                        "已执行子流程结果："
                        + self.macro_summary[:330]
                        + "。按结果继续或主动结束，不要重复已做动作。"
                    )
                if use_daily:
                    task += " 若用户要求调用一键日常，当前就是工具入口：请选择 S。"
                task += self.routes.hint(s) + self.goal_state.hint(s)
                if marker in self.ground_notes:
                    task += " 上一步没有点击：" + self.ground_notes[marker] + "。跳过该位置，考虑其它已核实的按键或返回。"
                if points:
                    task += " 此页是导航选择，不是说明或奖励弹窗。编号都是已核实的普通入口。要进入此类内容就选相关入口；只有目标明确要求离开时才选关闭。"
                if preferred:
                    task += " 目前仅保留通向用户指定下一页面的已有按钮；仍由你决定是否点击。"
                if "POINT" in labels:
                    task += " 如果目标按钮可见却没有编号，用 POINT 自行定位；已有合适编号就用原按钮。"
                if s.note:
                    task += "页面状态：" + s.note[:42] + "。"
                if s.page == "视觉确认说明":
                    task += "这是挡路说明；仅 X 能关闭。"
                auto = self.safe_retreat(s)
                if auto and auto in labels:
                    k = auto
                    self.log("已核实安全退出 · " + labels[k] + "；随后重新观察")
                else:
                    picture = s
                    if points:
                        picture = Scene(s.im, s.page, note=s.note, controls=dict(s.controls))
                        for tag, word in points.items():
                            picture.add(tag, labels[tag], word[1:3])
                    ans = await self.cancellable(
                        self.brain.choose(
                            picture.picture(keys=labels), task, labels, self.history
                        )
                    )
                    self.decisions += 1
                    self.timing.add("model_roundtrip", ans.seconds)
                    k = ans.choice
                    self.log(f"模型决定 · {labels.get(k, k)} · {ans.seconds:.2f}s")
                if k == "S" and "S" in labels:
                    self.verify()
                    if cursor != self.dev.idle_token() or not self.dev.ready():
                        raise RuntimeError("鼠标已接管或游戏失去前台")
                    self.macro_summary = self.daily_tool()
                    s = self.frame()
                    self.history.append("日常子流程返回 → " + s.page)
                    continue
                if k == "DONE":
                    if (
                        not self.goal_state.done(s)
                        or use_daily
                        and asked_tool
                        or self.macro_failed
                        and len(self.history) == 1
                        or s.page in (START, BONUS, OFFER, WISH, "视觉确认说明")
                        or not self.history
                        and "打开" in self.o.goal
                    ):
                        raise RuntimeError("目标未见完成条件")
                    self.log("模型判断目标达成 · 最终页 " + s.page)
                    return True
                if k == "WAIT":
                    self.waits += 1
                    if self.waits > 2:
                        raise RuntimeError("连续等待仍无变化")
                    wait(self.stop, 0.35)
                    s = self.frame()
                    continue
                point_id = None
                if k in points or (k == "POINT" and k in labels):
                    s, point_id = self.selected_point(s, points[k]) if k in points else await self.locate(s)
                    if point_id is None:
                        continue
                    k = "Z"
                    opts = {"Z": s.controls["Z"]}
                    labels = {"Z": s.controls["Z"].label}
                if k not in opts or k not in labels:
                    raise RuntimeError("模型停止或没有选中可复核控件")
                if cursor != self.dev.idle_token() or not self.dev.ready():
                    raise RuntimeError("鼠标已接管或游戏失去前台")
                self.verify()
                self.show(s, k)
                try:
                    before = time.perf_counter()
                    self.dev.tap(s, opts[k], self.stop)
                    self.timing.add(
                        "input_preflight_and_click", time.perf_counter() - before
                    )
                except ActionStale:
                    if point_id is not None:
                        self.rejected_points.add(point_id)
                        self.ground_reject(s, "target-moved")
                        s = self.frame()
                        continue
                    stale += 1
                    if stale > 2:
                        raise RuntimeError(
                            "连续三次在点击前变化，已暂停；未发送本次点击"
                        )
                    self.log(f"控件已变，取消本步并重新看图 · {stale}/2（未点击）")
                    if self.dev.kind != "回放":
                        wait(self.stop, 0.12 * stale)
                    s = self.frame()
                    continue
                stale = 0
                identity = point_id or self.ident(s, k)
                self.sent.add(identity)
                self.nav_counts[identity] += 1
                if opts[k].claim:
                    self.claims.add(s.page)
                self.taps += 1
                if k == "Z":
                    self.grounded_clicks += 1
                self.waits = 0
                before = time.perf_counter()
                n, ok = await self.settle(s, k)
                self.timing.add("post_click_verify", time.perf_counter() - before)
                self.routes.observe(s, opts[k], n, ok)
                if not ok and k not in RISK_KEYS:
                    self.nav_counts[identity] = 2
                    self.log("未看到这步导航的回执；跳过该控件，重新观察其它路径")
                trace = (
                    s.page
                    + "·"
                    + labels[k]
                    + " → "
                    + n.page
                    + ("（已核实）" if ok else "（尚待核实）")
                )
                self.history.append(trace)
                self.log(trace)
                if k == "Q":
                    self.last_confirm = True
                    self.stage_id = s.note
                if k == "A":
                    self.ap_rule = (s.ap - s.cost, s.cost)
                    self.last_confirm = False
                s = n
            raise RuntimeError("达到模型调用上限或操作上限")
        finally:
            await self.brain.close()
            stats = self.sampling.stats()
            self.log(
                f"本轮 · {self.decisions} 次视觉 · {self.taps} 步模型点击 + {self.macro_taps} 步流程点击 · OCR {stats['ocr_seconds']:.2f}s"
            )
