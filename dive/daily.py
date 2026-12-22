"""One-click daily rounds: visible OCR controls only. No model, game API, or elevation."""

import ctypes
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scene import (
    BLOCKED,
    BONUS,
    GIFT,
    HOME,
    SHOP,
    blocked,
    OFFER,
    RECEIPT,
    START,
    TABS,
    TITLE,
    TRANSITION,
    UNKNOWN,
    WISH,
    Scene,
    Screen,
    Reader,
    classify,
    enabled,
    pilot,
    wait,
)

from daily_speed import Sampling
from screen_risk import assess, blocked_text, content
from input_permissions import require_input
from devices import ActionStale
from steering import SteeringInterrupted

JOB = "派遣列表"
MAP = "关卡选择"
STAGE = "已通关关卡"
SWEEP = "扫荡确认"
RESULT = "扫荡结算"
SENT = "派遣已开始"
OVERLAYS = (TITLE, RECEIPT, "信息回执")
RISK = re.compile(
    r"廻珠|回珠|钻石|付费|购买|購買|充值|儲值|支付|恢复AP|补充AP|补充体力|使用道具|消耗道具|消耗券|扫荡券|招募|扭蛋|兑换|加速|立即完成|扣费|[¥￥$]"
)
PHASES = ("任务", "礼物", "派遣", "自然体力扫荡", "收尾领奖")


_TRAD = str.maketrans(
    dict(
        zip(
            "掃蕩當體關卡認確強務選擇級禮獲稱號態達進獎發餘錄讀頁數結隱過還員價購買儲鑽幣額轉隊佈畫終獨個間圖見領啟開閉區幫僅經驗戰對佔換裝獵點達訓練備後補給麼隻與滿護訊顯時陣設",
            "扫荡当体关卡认确强务选择级礼获称号态达进奖发余录读页数结隐过还员价购买储钻币额转队布画终独个间图见领启开闭区帮仅经验战对占换装猎点达训练备后补给么只与满护讯显时阵设",
        )
    )
)


def localized_ocr(ocr):
    def run(*args, **kw):
        rows, elapsed = ocr(*args, **kw)
        if not rows:
            return rows, elapsed

        def norm(t):
            return (
                t.translate(_TRAD)
                .replace("主介面", "主界面")
                .replace("主画面", "主界面")
                .replace("這", "这")
            )

        return [
            (box, norm(text), confidence) for box, text, confidence in rows
        ], elapsed

    return run


SAFE_DIAG = re.compile(
    r"(?:关卡|主线|强化|扫荡|派遣|已通关|未通关|锁定|未解锁|奖励|挑战|确定|确认|取消|返回|关闭|主界面|选关|编队|体力|AP|消耗AP|剩余AP|教程|领取|正常|困难|普通|领域调查|查看详情|已完成|进行中|上次|最近|请选择关卡)(?:关卡|章节|详情|确认|选择|列表|结果|完成|成功|任务|中|次数|一览|设置|奖励|阶段)?"
)


def daily_view(im, v):
    """Narrower one-click policy; regular vision mode keeps its original recognizer."""
    base = classify(im, v, True)
    if base.page in (
        HOME,
        SHOP,
        *TABS,
        GIFT,
        *OVERLAYS,
        START,
        WISH,
        OFFER,
        BONUS,
        "说明弹窗",
    ):
        if base.page == "日常":
            # Real game's task panel: task text at y, progress + per-row navigation
            # button about 44 px lower. Avoid the neighbouring investigation/upgrade rows.
            rows = [
                (x, y)
                for t, x, y, c in v.lines
                if c >= 0.93
                and 305 < x < 675
                and 155 < y < 405
                and re.fullmatch(r"(?:开始|完成)(?:1|一)次派遣", t)
            ]
            if len(rows) == 1:
                _, y = rows[0]
                prog = v.loc("0/1|1/1", 399, 531, y + 27, y + 61)
                target = v.loc("挑战|前往", 750, 888, y + 27, y + 61)
                if prog and v.loc("1/1", 399, 531, y + 27, y + 61):
                    base.dispatch_state = "done"
                elif prog and target and abs(prog[1] - target[1]) <= 9:
                    bx, by = target
                    patch = im[by - 9 : by + 9, bx - 42 : bx + 42]
                    bright = (
                        float(patch.mean()) > 119
                        and float((patch.mean(axis=2) > 125).mean()) > 0.48
                    )
                    base.dispatch_state = "enabled" if bright else "disabled"
                    if bright:
                        base.add(
                            "J", "开始1次派遣 · 同行挑战入口", target, expected=JOB
                        )
        if base.page == HOME:
            base.controls.pop("J", None)  # legacy J is the unrelated newbie event
            base.add(
                "J", "派遣", v.loc("派遣|任务派遣", 20, 941, 95, 528), expected=JOB
            )
        return base
    hub_title = v.loc("关卡", 63, 164, 42, 96)
    hub_main = v.loc("主线关卡", 492, 697, 230, 291)
    hub_home = v.loc("主界面", 414, 555, 508, 552)
    hub_side = v.loc("派遣", 57, 129, 157, 205) or v.loc("活动", 757, 906, 233, 286)
    hub_second = v.loc("咒物收集", 440, 585, 355, 427) or v.loc(
        "领域调查", 595, 730, 355, 427
    )
    retail_hub = bool(hub_title and hub_home and hub_side and (hub_main or hub_second))
    words = " ".join(t for t, x, y, c in content(v.lines))
    risk = assess(v.lines, task_sheet=v.task)
    if risk and risk != "resource":
        return base if base.page == BLOCKED else blocked(im, risk)
    loc = v.loc

    def title(p):
        return loc(p, 15, 847, 37, 184)

    def button(p):
        return loc(p, 30, 941, 175, 548)

    def add_exit(s):
        s.add(
            "H",
            "返回主界面",
            loc("主界面|返回主页|返回主界面", 8, 947, 37, 552),
            expected=HOME,
        )
        s.add("B", "返回上一页", loc("返回|关闭", 8, 947, 37, 552))

    def paid_safe_value(label, fraction=False):
        val = r"(\d+)(?:/\d+)?" if fraction else r"(\d+)"
        label = "(?:" + label + ")[:：]?"
        hits = []
        for t, x, y, c in v.lines:
            if c < 0.90 or not 40 < y < 542:
                continue
            m = re.fullmatch(label + val, t, re.I)
            if m:
                hits.append(int(m[1]))
            elif re.fullmatch(label, t, re.I):
                # Split OCR: require a single high-confidence number immediately
                # to the right on the same row; don't borrow counts across widgets.
                opts = [
                    m
                    for q, qx, qy, qc in v.lines
                    if qc >= 0.92
                    and x < qx < x + 145
                    and abs(qy - y) < 9
                    and (m := re.fullmatch(val, q))
                ]
                if len(opts) != 1:
                    return None
                hits.append(int(opts[0][1]))
        return hits[0] if len(hits) == 1 else None

    # Exception to the generic "消耗 AP" blocker only for a one-run dialog
    # with both amounts visible. No other modal can receive a generic OK.
    if title("扫荡确认|确认扫荡|关卡扫荡") and not re.search(
        "是否使用|是否恢复|花费|另需|道具|扣除|免费次数|次数不足|不足|额外|选择|石|货币|券|补充|加速|立即完成",
        words,
    ):
        cost = paid_safe_value("消耗AP|AP消耗|所需AP|消耗体力")
        ap = paid_safe_value("当前AP|持有AP|现有AP|当前体力", True)
        once = loc(r"(?:扫荡次数[:：]?1(?:次)?|1次|扫荡1次)", 15, 945, 110, 550)
        btn = button("确认扫荡|扫荡1次|开始扫荡")
        if (
            cost is not None
            and ap is not None
            and 0 < cost <= ap
            and once
            and btn
            and enabled(im, btn)
        ):
            s = Scene(im, SWEEP, note=f"单次消耗 {cost} AP，持有 {ap} AP")
            s.ap, s.cost = ap, cost
            s.add("B", "取消扫荡确认", button("取消|返回"))
            s.add("A", "使用现有 AP 扫荡一次", btn, expected=RESULT)
            return s
        return blocked(im, "resource")
    if (
        title("功能未解锁|功能尚未解锁|尚未开放")
        and re.search("通关|开放条件|解锁条件", words)
        and not re.search("购买|付费|前往|是否|消耗", words)
    ):
        s = Scene(im, "功能未解锁")
        s.add("X", "关闭解锁条件提示", button("关闭"))
        return s
    if base.page == BLOCKED:
        return base
    if risk:
        return blocked(im, risk)
    if hub_title and hub_home and not retail_hub and v.loc("扭蛋", 590, 680, 511, 549):
        return Scene(im, TRANSITION, note="关卡入口仍在加载，等正文与按钮稳定")
    if retail_hub:
        s = Scene(im, MAP, note="实机关卡总览")
        s.ui_profile = "stage-hub"
        s.ui_anchors = (hub_title, hub_main or hub_side, hub_home)
        s.hub_primary = bool(hub_main)
        s.add("H", "回主页", hub_home, expected=HOME)
        s.add("F", "查看主线关卡", hub_main)
        # The visible Dispatch and Strengthen tiles may carry lock badges.
        # This hub never starts a dispatch, battle, or AP spend.
        return s
    if title("扫荡结果|扫荡完成|扫荡结算") and re.search("获得|奖励|经验", words):
        s = Scene(im, RESULT)
        s.add("K", "关闭扫荡结算", button("关闭|确定|OK"))
        add_exit(s)
        return s
    if title("派遣结果|派遣成功|派遣开始") and re.search(
        "已派遣|派遣中|开始派遣|派遣成功|剩余", words
    ):
        s = Scene(im, SENT)
        s.add("K", "关闭派遣回执", button("关闭|确定|OK"))
        add_exit(s)
        return s
    if title("派遣|任务派遣|派遣任务|派遣一览") and re.search(
        "派遣中|已完成|派遣完成|空闲|进行中|剩余|上一编队|上次编队", words
    ):
        s = Scene(
            im, JOB, note="进行中" if re.search("派遣中|进行中|剩余", words) else ""
        )
        add_exit(s)
        for k, p, l in (
            ("R", "一键领取|领取全部", "领取已完成的派遣奖励"),
            ("E", "再次派遣|重新派遣|一键再派遣", "按上次编队再次派遣"),
        ):
            pt = button(p)
            if pt and enabled(im, pt):
                s.add(k, l, pt)
        return s
    if title("关卡详情|强化关卡详情|关卡信息") and re.search(
        "已通关|三星通关|通关完成", words
    ):
        s = Scene(im, STAGE)
        add_exit(s)
        ids = [
            t
            for t, x, y, c in v.lines
            if c >= 0.94 and 35 < y < 270 and re.fullmatch(r"\d{1,2}[-－]\d{1,2}", t)
        ]
        s.note = ids[0] if len(ids) == 1 else ""
        pt = button("扫荡|关卡扫荡")
        if pt and enabled(im, pt):
            s.add("Q", "查看已通关关卡的扫荡设置", pt, expected=SWEEP)
        return s
    if title("关卡|强化关卡|主线关卡|关卡选择|素材关卡") and not re.search(
        "确认|是否|取消", words
    ):
        s = Scene(im, MAP)
        add_exit(s)
        # No anonymous map coordinate or incomplete stage. A labeled shortcut is necessary.
        s.add(
            "C",
            "打开上次已通关关卡",
            button("最近通关关卡|上次通关关卡|上次通关"),
            expected=STAGE,
        )
        if "C" not in s.controls:
            candidates = []
            for name, x, y, score in v.lines:
                if (
                    score < 0.94
                    or not (35 < x < 915 and 120 < y < 505)
                    or not re.fullmatch(r"(?:第)?\d{1,2}[-－]\d{1,2}(?:关)?", name)
                ):
                    continue
                markers = [
                    (mx, my)
                    for t, mx, my, c in v.lines
                    if c >= 0.94
                    and t in ("已通关", "三星通关")
                    and x < mx < x + 300
                    and abs(my - y) < 12
                ]
                same_row = [
                    1
                    for t, xx, yy, c in v.lines
                    if re.fullmatch(r"\d{1,2}[-－]\d{1,2}", t) and abs(yy - y) < 16
                ]
                if len(markers) == len(same_row) == 1:
                    candidates.append((y, x, name))
            if candidates:
                y, x, name = min(candidates)
                s.add("C", "打开已通关关卡 " + name, (x, y), expected=STAGE)
        if "C" not in s.controls and title("关卡|关卡选择"):
            s.add("M", "进入强化关卡目录", button("强化关卡|素材关卡"))
        s.note = (
            "有可核实的已通关入口"
            if "C" in s.controls
            else ("关卡总览" if "M" in s.controls else "关卡目录")
        )
        return s
    if base.page in ("其他菜单", UNKNOWN):
        look = (
            base
            if base.page == UNKNOWN
            else Scene(im, UNKNOWN, note="未纳入日常的菜单")
        )
        safe_text = not re.search(
            "同意|退出游戏|确定|确认|消费|解锁条件|许可|邮箱|昵称", words
        )
        if safe_text:
            options = (
                ("MAP", "M", "强化关卡|素材关卡", "打开强化关卡", ""),
                (
                    "MAP",
                    "C",
                    "最近通关关卡|上次通关关卡|上次通关",
                    "打开已标记通关的关卡",
                    STAGE,
                ),
                (
                    "DISPATCH",
                    "J",
                    "查看派遣|派遣入口|查看派遣任务",
                    "查看派遣面板",
                    JOB,
                ),
            )
            look.nav = {}
            for page, k, pat, label, target in options:
                pt = button(pat)
                if (
                    pt
                    and float(
                        im[pt[1] - 10 : pt[1] + 11, pt[0] - 32 : pt[0] + 33].mean()
                    )
                    > 105
                ):
                    look.nav[k] = (page, label, pt, target)
            home = loc("主界面|返回主页|返回主界面", 8, 947, 37, 552)
            if home:
                look.nav["H"] = ("*", "回主页", home, HOME)
        return look
    return base


class DailyReader(Reader):
    def __init__(self, ocr=None):
        super().__init__(ocr)
        self.ocr = localized_ocr(self.ocr)

    def see(self, im, allow=True):
        if im.shape != (573, 960, 3):
            raise RuntimeError("画面格式异常")
        v = Screen(im, self.ocr)
        s = daily_view(im, v)
        if s.page != BLOCKED:
            from grounding import safe_words

            s.ground_words = safe_words(s, v.lines)
        if s.page != BLOCKED:
            # Only whitelist UI labels (no account names, numbers, chat, or raw OCR).
            s.diag = [
                (t, x, y)
                for t, x, y, c in v.lines
                if c >= 0.90 and 40 < y < 540 and SAFE_DIAG.fullmatch(t)
            ][:20]
        return s


class Daily:
    def __init__(
        self, dev, reader, log=print, stop=None, ledger=None, show=None, vision=None
    ):
        self.d = dev
        self.rd = reader
        self.log = log
        self.stop = stop or threading.Event()
        self.phase = 0
        self.checked = set()
        self.attempts = set()
        self.logbook = {}
        self.outcomes = {}
        self.steps = 0
        self.previous = None
        self.events = []
        self.job_count = 0
        self.sweep_count = 0
        self.backtrack = set()
        self.next_ap = None
        self.cost = None
        self.max_sweeps = 6
        self.awaiting_open = False
        self.dispatch_state = "unknown"
        self.ledger = ledger
        self.show = show or (lambda s, k: None)
        self.pending = None
        self.stage_id = ""
        self.resumed = False
        self.last_scene = None
        self.confirm_opened = False
        self.sampling = Sampling()
        self.vision = vision
        self.visual_attempts = set()
        self.preview_key = None

    def save(self, complete=False):
        if self.ledger:
            self.ledger.save(
                dict(
                    phase=self.phase,
                    checked=list(self.checked),
                    attempts=[list(x) for x in self.attempts],
                    verified=[[list(k), list(v)] for k, v in self.logbook.items()],
                    outcomes=self.outcomes,
                    sweep_count=self.sweep_count,
                    job_count=self.job_count,
                    cost=self.cost,
                    next_ap=self.next_ap,
                    stage_id=self.stage_id,
                    dispatch_state=self.dispatch_state,
                    pending=self.pending,
                    complete=complete,
                    last_page=self.last_scene.page if self.last_scene else None,
                )
            )

    def restore(self):
        st = self.ledger.load() if self.ledger else {}
        if not st:
            return
        self.phase = int(st["phase"])
        self.checked = set(st["checked"])
        self.attempts = {tuple(t) for t in st["attempts"]}
        self.logbook = {tuple(k): tuple(v) for k, v in st["verified"]}
        self.outcomes = dict(st["outcomes"])
        self.sweep_count = int(st["sweep_count"])
        self.job_count = int(st["job_count"])
        self.cost, self.next_ap, self.stage_id = (
            st["cost"],
            st["next_ap"],
            st["stage_id"],
        )
        self.dispatch_state = st.get("dispatch_state", "unknown")
        self.pending = st.get("pending")
        self.resumed = True
        if not 0 <= self.phase <= len(PHASES):
            raise RuntimeError("进度记录异常，未操作")
        if self.phase == len(PHASES):
            return
        if self.pending:
            # A crash between write-ahead journal and post-click evidence is ambiguous.
            # Skip that entire phase rather than consuming resources or claiming twice.
            self.outcomes[PHASES[self.phase]] = (
                "上轮动作未见回执，已跳过以免重复：" + self.pending["label"]
            )
            self.log(self.outcomes[PHASES[self.phase]])
            self.pending = None
            self.save()
        self.log("从上次进度继续 · " + PHASES[self.phase])

    def report(self):
        for p in PHASES:
            self.log(p + "：" + self.outcomes.get(p, "未执行"))

    def read(self):
        pilot.abort(self.stop)
        if not self.d.ready():
            raise RuntimeError("游戏不在前台，已停止")
        image = self.d.screen()
        s = self.sampling.see(
            image,
            self.rd.see,
            exact_fixture=self.d.kind == "回放" and not hasattr(image, "shape"),
        )
        self.last_scene = s
        # Only redraw when UI content/candidates change, not when the background animates.
        k = s.signature()
        if k != self.preview_key:
            self.preview_key = k
            self.show(s, "")
        return s

    def recover(self, s):
        # Only invoked once per stable unknown location of this round.
        if self.pending or s.page not in (UNKNOWN, TRANSITION) or not self.vision:
            return s
        marker = (self.phase, self.previous)
        if marker in self.visual_attempts:
            return s
        self.visual_attempts.add(marker)
        from daily_vision import visual_exit, verdict, NAMES

        try:
            raw = self.vision.classify(s)
            if raw is None:
                return s
            page, conf, _ = verdict(raw)
            self.log(f"视觉诊断 · {NAMES[page]} · {conf:.2f}")
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            pilot.abort(self.stop)
            self.log("视觉兜底不可用 · " + type(exc).__name__)
            return s
        current = self.read()
        result = visual_exit(current, s, raw)
        if result is not None:
            return result
        if current.page not in (UNKNOWN, TRANSITION):
            return current
        if page == "LOADING" and conf >= 0.86 and self.d.kind != "回放":
            until = time.monotonic() + 4
            while time.monotonic() < until:
                wait(self.stop, 0.30)
                current = self.read()
                if current.page not in (UNKNOWN, TRANSITION):
                    return current
        return current

    def dismiss_interrupt(self, s):
        # No resource action is in flight. Independently recheck downstream
        # frames after dismissing a recognized read-only foreground popup once.
        for k in ("X",):
            t = s.controls.get(k)
            if not t:
                continue
            self.log("清理遮挡 · " + t.label)
            try:
                self.d.tap(s, t, self.stop)
            except ActionStale:
                self.log("说明已变化，未点击，重新观察")
                return True
            self.steps += 1
            return True
        return False

    def action(self, s):
        p = s.page
        ctl = s.controls
        phase = PHASES[self.phase]
        if p == "日常" and hasattr(s, "dispatch_state"):
            self.dispatch_state = s.dispatch_state
        if p == BLOCKED:
            raise RuntimeError(blocked_text(s))
        if p == "功能页面" and self.phase in (2, 3) and "B" in ctl:
            self.outcomes[phase] = "跳过：已进入其他功能页，未核实派遣或扫荡入口"
            return "B"
        if p == "功能未解锁" and self.phase in (2, 3):
            self.outcomes[phase] = "跳过：游戏提示功能未解锁"
            return "X"
        if p in OVERLAYS:
            if self.previous and self.previous[1] == "R":
                self.events.append("已见领取回执")
            return "K"
        if p in (START, WISH, OFFER, BONUS, "说明弹窗", "视觉确认说明"):
            return {
                START: "P",
                WISH: "X",
                OFFER: "X",
                BONUS: "Y",
                "说明弹窗": "X",
                "视觉确认说明": "X",
            }[p]
        if p == HOME:
            if (
                self.phase == 3
                and self.sweep_count
                and (self.awaiting_open or self.resumed)
                and phase not in self.outcomes
            ):
                self.outcomes[phase] = f"已见 {self.sweep_count} 次结算；已返回主页"
            if phase in self.outcomes:
                self.phase += 1
                return "NEXT"
            if self.phase == 4 and not (self.job_count or self.sweep_count):
                self.outcomes[phase] = "跳过：本轮没有新增的派遣或扫荡结算"
                self.phase += 1
                return "NEXT"
            key = ("T", "G", "J", "V", "T")[self.phase]
            if key not in ctl:
                if self.phase == 2:
                    if self.dispatch_state == "enabled" and "T" in ctl:
                        return "T"
                    self.outcomes[phase] = {
                        "disabled": "跳过：任务页「开始1次派遣」挑战按钮未启用",
                        "done": "跳过：今日派遣任务已完成",
                    }.get(
                        self.dispatch_state,
                        "跳过：主页及已检查的日常任务没有可核实的派遣入口",
                    )
                else:
                    self.outcomes[phase] = "跳过：主页没有明确入口"
                self.phase += 1
                return "NEXT"
            return key
        if phase in self.outcomes:
            if p in (RESULT, SENT) and "K" in ctl:
                return "K"
            if "H" in ctl:
                return "H"
            if p in (*TABS, GIFT) and "X" in ctl:
                return "X"
            if "B" in ctl:
                return "B"
            raise RuntimeError("已记录结果，未找到返回主页的入口：" + p)
        if self.phase == 0 and p in TABS:
            self.checked.add(p)
            if "R" in ctl and (self.phase, p, "R") not in self.attempts:
                return "R"
            for name, k in zip(TABS, "DNL"):
                if name not in self.checked:
                    return k
            claims = sum(
                1
                for row in self.logbook.values()
                if row[0] == 0 and row[1] == "R" and row[2]
            )
            self.outcomes[phase] = f"已检查三个标签，已验证领取 {claims} 次"
            return "X"
        if self.phase == 4 and p in TABS:
            if p != "日常":
                return "D"
            if "R" in ctl and (self.phase, p, "R") not in self.attempts:
                return "R"
            verified = any(row == (4, "R", True) for row in self.logbook.values())
            self.outcomes[phase] = (
                "已验证补领" if verified else "已复查日常，无新增可领奖励"
            )
            return "X"
        if self.phase == 1 and p == GIFT:
            if "R" in ctl and (self.phase, p, "R") not in self.attempts:
                return "R"
            claims = any(row == (1, "R", True) for row in self.logbook.values())
            self.outcomes[phase] = "已验证领取" if claims else "已检查，无可领取礼物"
            return "X"
        if self.phase == 2 and p in TABS:
            if p != "日常" and "D" in ctl:
                return "D"
            if p == "日常" and "J" in ctl and self.dispatch_state == "enabled":
                return "J"
            self.outcomes[phase] = "跳过：任务页的派遣入口不可用"
            return "NEXT"
        if self.phase == 2 and p == JOB:
            for key in ("R", "E"):
                if key in ctl and (self.phase, p, key) not in self.attempts:
                    return key
            self.outcomes[phase] = (
                "已验证再次派遣"
                if self.job_count
                else ("已在派遣中" if s.note else "没有可核实的再次派遣入口")
            )
            if any(row == (2, "R", True) for row in self.logbook.values()):
                self.outcomes[phase] += "；已验证领取"
            return "NEXT"
        if self.phase == 2 and p == SENT:
            self.outcomes[phase] = "已验证再次派遣" + (
                "；已验证领取"
                if any(row == (2, "R", True) for row in self.logbook.values())
                else ""
            )
            return "NEXT"
        if self.phase == 3:
            if p == RESULT and self.sweep_count:
                if self.sweep_count >= self.max_sweeps or self.next_ap < self.cost:
                    why = (
                        "达到本轮上限"
                        if self.sweep_count >= self.max_sweeps
                        else "余量不足再扫一次"
                    )
                    self.outcomes[phase] = f"已见 {self.sweep_count} 次结算；{why}"
                    return "NEXT"
                self.awaiting_open = True
                return "K"
            if self.awaiting_open and p != STAGE:
                self.outcomes[phase] = f"已见 {self.sweep_count} 次结算；未返回同一关卡"
                return "NEXT"
            if p == MAP and "C" in ctl:
                return "C"
            if p == MAP and "M" in ctl and (self.phase, p, "M") not in self.attempts:
                return "M"
            if p == STAGE and "Q" in ctl:
                self.awaiting_open = False
                # For another use of AP, the stage title/ID must match, not only its generic title.
                if self.sweep_count and (not self.stage_id or s.note != self.stage_id):
                    self.outcomes[phase] = (
                        f"已见 {self.sweep_count} 次结算；未核实同一关卡编号"
                    )
                    return "NEXT"
                self.stage_id = s.note
                return "Q"
            if p == SWEEP and "A" in ctl:
                if not self.confirm_opened:
                    self.outcomes[phase] = "跳过：需从已核实通关关卡打开确认页"
                    return "NEXT"
                if self.sweep_count and (s.ap != self.next_ap or s.cost != self.cost):
                    raise RuntimeError(
                        "已见 %d 次结算；下一次 AP 或费用未对上，保留现场"
                        % self.sweep_count
                    )
                return "A"
            if p in (MAP, STAGE):
                self.outcomes[phase] = "跳过：" + (
                    "未找到最近已通关关卡" if p == MAP else "没有可用的扫荡按钮"
                )
                return "NEXT"
        raise RuntimeError("未核实当前页面的日常操作：" + p)

    def verify(self, old, key, new):
        p, q = old.page, new.page
        if q in (UNKNOWN, TRANSITION):
            return False
        if p == "视觉确认说明":
            return q not in (UNKNOWN, TRANSITION, BLOCKED, "视觉确认说明")
        if q == BLOCKED:
            raise RuntimeError(blocked_text(new))
        if q == "功能未解锁" and self.phase in (2, 3) and key in ("J", "C", "V", "Q"):
            return True
        if q == "功能页面" and key in ("J", "V") and "B" in new.controls:
            return True
        if p == "功能未解锁" and key == "X":
            return q in (HOME, MAP, STAGE, JOB, *TABS)
        if key == "R":
            return q in OVERLAYS or (q == p and key not in new.controls)
        if key == "E":
            return q == SENT or (
                q == JOB and new.note == "进行中" and key not in new.controls
            )
        if p == HOME and key == "V":
            return q in (MAP, STAGE)
        if p == MAP and key == "M":
            return q == STAGE or (q == MAP and new.note != old.note)
        if key == "A":
            return q == RESULT
        if p in OVERLAYS and key == "K":
            return q in (*OVERLAYS, *TABS, GIFT, JOB, HOME) and q != p
        if p in (RESULT, SENT) and key == "K":
            return q in (STAGE, MAP, JOB, HOME)
        if p in (*TABS, GIFT) and key == "X":
            return q == HOME
        if key == "B":
            return q in (HOME, MAP, STAGE, JOB) and q != p
        target = old.controls[key].expected
        if target == "任务列表":
            return q in TABS
        if target:
            return q == target
        return q != p and q in (HOME, WISH, OFFER, BONUS, "说明弹窗", *OVERLAYS, START)

    def run(self):
        try:
            if self.d.kind == "PC":
                require_input(self.d.cam.h)
                if not self.d.ready():
                    self.d.activate()
                    deadline = time.monotonic() + 1.5
                    while not self.d.ready() and time.monotonic() < deadline:
                        wait(self.stop, 0.10)
            self.restore()
            until = time.monotonic() + 240
            s = self.read()
            if self.d.kind != "回放" and s.page in (UNKNOWN, TRANSITION):
                until_ready = time.monotonic() + 1.1
                while (
                    s.page in (UNKNOWN, TRANSITION) and time.monotonic() < until_ready
                ):
                    wait(self.stop, 0.18)
                    s = self.read()
            s = self.recover(s)
            if (
                self.resumed
                and s.page == RESULT
                and self.sweep_count
                and self.phase == 3
                and PHASES[3] not in self.outcomes
            ):
                self.awaiting_open = True
            stale = 0
            while self.phase < len(PHASES):
                pilot.abort(self.stop)
                if self.steps >= 55 or time.monotonic() > until:
                    raise RuntimeError("单轮已达到操作或时间上限")
                state_before = self.awaiting_open, self.stage_id
                k = self.action(s)
                if k == "NEXT":
                    self.save()
                    continue
                if k not in s.controls:
                    raise RuntimeError("识别不到可用控件：" + s.page + " / " + k)
                sig = (self.phase, s.page, k)
                if k == "A":
                    sig = (self.phase, s.page, k, s.ap, s.cost)
                if k in ("R", "E", "A") and sig in self.attempts:
                    raise RuntimeError("已发出的资源操作不会重试")
                if k == "B" and sig in self.backtrack:
                    raise RuntimeError("返回路径重复")
                if k == "B":
                    self.backtrack.add(sig)
                t = s.controls[k]
                self.log(f"{PHASES[self.phase]} · {s.page} → {t.label}")
                previous = self.previous
                self.previous = (s.page, k)
                self.attempts.add(sig)
                if k in ("R", "E", "A", "Q"):
                    self.pending = {"page": s.page, "label": t.label, "key": k}
                if self.pending:
                    self.save()
                self.show(s, k)
                try:
                    self.d.tap(s, t, self.stop)
                except SteeringInterrupted:
                    # Steering won the commit lock before any mouse-down;
                    # keep the daily journal free of a falsely pending spend.
                    self.attempts.discard(sig)
                    self.backtrack.discard(sig)
                    self.pending = None
                    self.previous = previous
                    self.awaiting_open, self.stage_id = state_before
                    self.save()
                    raise
                except ActionStale:
                    stale += 1
                    self.attempts.discard(sig)
                    self.backtrack.discard(sig)
                    self.pending = None  # the backend guarantees no click was delivered
                    self.previous = previous
                    self.awaiting_open, self.stage_id = state_before
                    self.save()
                    if stale > 2:
                        raise RuntimeError(
                            "连续三次在点击前变化，已暂停；未发送本次点击"
                        )
                    self.log(f"控件已变，取消本步并重新看图 · {stale}/2（未点击）")
                    if self.d.kind != "回放":
                        wait(self.stop, 0.12 * stale)
                    s = self.recover(self.read())
                    continue
                stale = 0
                self.steps += 1
                replay = self.d.kind == "回放"
                end = time.monotonic() + 12
                started = time.monotonic()
                cleared = False
                while True:
                    new = self.read()
                    if self.verify(s, k, new):
                        break
                    if (
                        not self.pending
                        and not cleared
                        and (replay or time.monotonic() - started >= 0.80)
                    ):
                        new = self.recover(new)
                        if self.verify(s, k, new):
                            break
                        if new.page in (
                            WISH,
                            OFFER,
                            "说明弹窗",
                            "视觉确认说明",
                        ) and self.dismiss_interrupt(new):
                            cleared = True
                            end = max(end, time.monotonic() + 2)
                            continue
                    if replay or time.monotonic() > end:
                        raise RuntimeError("未验证到目标页面；不重复点击：" + t.label)
                    wait(self.stop, 0.14)
                self.logbook[sig] = (self.phase, k, True)
                if k == "Q":
                    self.confirm_opened = True
                if k == "A":
                    self.confirm_opened = False
                    self.sweep_count += 1
                    self.cost = s.cost
                    self.next_ap = s.ap - s.cost
                if k == "E":
                    self.job_count += 1
                self.pending = None
                self.save()
                s = new
            self.save(complete=True)
            self.log("已返回主页" if s.page == HOME else "本轮结束")
            return True
        except Exception as exc:
            if self.phase < len(PHASES):
                self.outcomes[PHASES[self.phase]] = (
                    self.outcomes.get(PHASES[self.phase], "未完成") + "；" + str(exc)
                )
            raise
        finally:
            if self.vision:
                self.vision.close()
            stats = self.sampling.stats()
            self.log(
                f"本轮 · {self.steps} 步 · {stats['captures']} 次采样/{stats['ocr']} 次 OCR · OCR {stats['ocr_seconds']:.2f} 秒"
            )
            self.report()
            if self.ledger:
                diag = (
                    getattr(self.last_scene, "diag", [])
                    if self.last_scene and self.last_scene.page != BLOCKED
                    else []
                )
                self.ledger.report(
                    dict(
                        phases={p: self.outcomes.get(p, "未执行") for p in PHASES},
                        steps=self.steps,
                        page=self.last_scene.page if self.last_scene else None,
                        last_action=self.previous,
                        ui_labels=diag,
                        timings=stats,
                    )
                )
