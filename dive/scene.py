"""Perception and named, locally authorized controls. No model output is an input coordinate."""

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pilot
from PIL import Image
from pilot import cv2, np
from rewards import TABS, RapidOCR, Screen, enabled
from rewards import wait as wait  # noqa: PLC0414 -- re-export after adding the host directory

HOME = "主页"
START = "游戏标题页"
DOWNLOAD = "游戏资源下载"
LOADING = "正在下载资源"
BONUS = "登录奖励展示"
WISH = "心愿签到展示"
OFFER = "礼包展示"
with np.load(Path(__file__).with_name("wish.npz"), allow_pickle=False) as _wish:
    _x_mark = _wish["x"]


def close_icon(im):
    """Return the center of a distinct game close glyph in the upper-right area."""
    box = cv2.cvtColor(im[35:177, 720:957], cv2.COLOR_BGR2GRAY)
    _, v, _, (x, y) = cv2.minMaxLoc(
        cv2.matchTemplate(box, _x_mark, cv2.TM_CCOEFF_NORMED)
    )
    if v < 0.89 or box[y : y + 29, x : x + 29].max() < 207:
        return None
    return 734 + x, 49 + y


with np.load(
    Path(__file__).with_name("startpage.npz"), allow_pickle=False
) as _controls:
    _start_anchors = (_controls["menu"], _controls["community"])


def start_visible(im):
    """Two stable controls remain still while the movie and prompt flash."""
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    for ref, (x, y) in zip(_start_anchors, ((847, 57), (846, 113))):
        h, w = ref.shape
        area = gray[y - 4 : y + h + 4, x - 4 : x + w + 4]
        _, v, _, (j, i) = cv2.minMaxLoc(
            cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
        )
        if v < 0.84 or abs(float(area[i : i + h, j : j + w].mean() - ref.mean())) > 18:
            return False
    return True


from screen_risk import assess, CODES, SHOP_TITLE

SHOP = "商店浏览"
RECEIPT = "领取道具"
TITLE = "获得隐藏称号"
GIFT = "礼物"
UNKNOWN = "未识别"
TRANSITION = "过渡画面"
BLOCKED = "需要人工处理"
ALERT = re.compile(
    r"密码|验证码|人机验证|实名认证|是否购买|购买确认|付费|/月|切换账号|同意条款|充值|消耗.{0,4}(?:珠|石|AP|体力|券)|是否使用|是否消耗|确认兑换|支付|是否抽|选择以下|请选择|删除确认|确认出售|确认分解|是否花费|是否恢复|同意并继续|是否前往"
)
GUARD = re.compile(
    r"密码|验证码|人机验证|实名认证|登录方式|账号登录|用户协议|银行卡|隐私政策|绑定账号|安全验证"
)


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    xy: tuple
    claim: bool = False
    expected: str = ""


@dataclass
class Scene:
    im: np.ndarray
    page: str
    controls: dict = field(default_factory=dict)
    note: str = ""
    exits: dict = field(default_factory=dict)
    risk_code: str | None = None

    def add(self, key, label, xy, claim=False, expected=""):
        if xy and 7 <= xy[0] < 954 and 37 <= xy[1] <= 563:
            self.controls[key] = Target(
                key, label, tuple(map(int, xy)), claim, expected
            )

    def picture(self, marked=True, keys=None):
        # Never include desktop, Windows title, account or server strip.
        im = self.im.copy()
        im[:35] = 0
        im[550:] = 0
        im[35:90, : 180 if self.page == START else 107] = 0
        if marked:
            for k, t in self.controls.items():
                if keys is not None and k not in keys:
                    continue
                x, y = t.xy
                x = max(13, x - 38)
                y = max(48, y - 13)
                cv2.circle(im, (x, y), 11, (19, 19, 28), -1)
                cv2.circle(im, (x, y), 11, (158, 248, 164), 1, cv2.LINE_AA)
                cv2.putText(
                    im,
                    k,
                    (x - 5, y + 5),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.46,
                    (170, 255, 184),
                    1,
                    cv2.LINE_AA,
                )
        return Image.fromarray(cv2.cvtColor(im[34:572, 2:958], cv2.COLOR_BGR2RGB))

    def signature(self):
        return self.page, tuple(self.controls), self.note[:60]


def blocked(im, code):
    return Scene(im, BLOCKED, note=CODES[code], risk_code=code)


def patch(a, x, y, w, h):
    return a[
        max(34, y - h) : min(a.shape[0], y + h), max(0, x - w) : min(a.shape[1], x + w)
    ]


def diff(a, b, x, y, w=36, h=14):
    return float(cv2.absdiff(patch(a, x, y, w, h), patch(b, x, y, w, h)).mean())


def fresh(s, now, t):
    x, y = t.xy
    regions = [(x, y, 36, 14)]
    if s.page == HOME:
        regions.append((757, 424, 42, 17))
    elif s.page == DOWNLOAD:
        regions.extend([(480, 166, 86, 20), (434, 316, 55, 18)])
    elif s.page == TITLE:
        regions.append((479, 201, 60, 11))
    else:
        regions.append((476, 70, 60, 12))
    return all(diff(s.im, now, *r) < (33 if s.page == HOME else 19) for r in regions)


def signature_delta(a, b):
    return float(
        cv2.absdiff(
            cv2.resize(a[53:544, 20:930], (85, 46), interpolation=cv2.INTER_AREA),
            cv2.resize(b[53:544, 20:930], (85, 46), interpolation=cv2.INTER_AREA),
        ).mean()
    )


def claim_available(im, pt):
    return bool(
        pt and enabled(im, pt) and (patch(im, *pt, 52, 13)[:, :, 2] > 162).mean() > 0.67
    )


class Reader:
    def __init__(self, ocr=None):
        self.ocr = ocr or RapidOCR(intra_op_num_threads=4, inter_op_num_threads=1)

    def see(self, im, allow=False):
        if im.shape != (573, 960, 3):
            raise ValueError("画面格式异常")
        view = Screen(im, self.ocr)
        return classify(im, view, allow)


def classify(im, v, allow):
    text = " ".join(t for t, x, y, c in v.lines if 40 < y < 546)
    tag, _score, xy = v.anchor
    loc = v.loc
    # For offers allow only an independently matched centered Close button.
    if (
        v.close
        and 458 < v.close[0] < 502
        and 500 < v.close[1] < 534
        and not GUARD.search(text)
        and not re.search(
            "是否|确认购买|确认支付|密码|验证码|同意|扣费|取消|充值确认", text
        )
    ):
        ref = pilot.anchors["testframe1"]
        similarity = cv2.minMaxLoc(
            cv2.matchTemplate(
                cv2.cvtColor(im[480:552, 361:598], cv2.COLOR_BGR2GRAY),
                ref,
                cv2.TM_CCOEFF_NORMED,
            )
        )[1]
        if similarity > 0.92 and patch(im, *v.close, 50, 12).mean() > 123:
            offer = loc(".*礼包.*|.*特惠.*|.*优惠.*", 298, 660, 41, 115)
            if offer or loc("公告|最新公告|更新说明|通知", 290, 676, 42, 114):
                s = Scene(im, OFFER if offer else "说明弹窗")
                s.add("X", "关闭礼包展示" if offer else "关闭公告", v.close)
                return s
    # This particular resource dialog uses 花费 for elapsed time. Keep all other
    # spending checks, including the one for 花费 in any other sentence.
    if loc("数据下载", 384, 575, 140, 190):
        rest = text.replace("花费一些时间", "")
        if (
            GUARD.search(text)
            or ALERT.search(rest)
            or re.search(
                "花费|购买|扣费|支付|回珠|廻珠|充值|付费|取消|选择|使用道具|同意|￥|¥|授权",
                rest,
            )
        ):
            return blocked(im, "download")

        def size(x1, x2):
            values = [
                t
                for t, x, y, c in v.lines
                if x1 < x < x2
                and 291 < y < 335
                and c > 0.93
                and re.fullmatch(r"\d+(?:\.\d+)?(?:GB|MB)", t)
            ]
            if len(values) != 1:
                return 0
            return float(values[0][:-2]) * (1024 if values[0].endswith("GB") else 1)

        needed, space = size(382, 499), size(621, 752)
        confirm = loc("OK", 402, 560, 436, 506)
        if (
            confirm
            and enabled(im, confirm)
            and "游戏所需的数据" in text
            and loc("下载数据大小", 223, 376, 290, 333)
            and loc("可用空间", 500, 614, 290, 333)
            and 0 < needed <= 2048
            and space >= needed * 2 + 512
        ):
            s = Scene(im, DOWNLOAD, note=f"需要 {needed / 1024:.2f} GB")
            s.add("U", "确认下载游戏必需资源", confirm)
            return s
        return blocked(im, "download")
    reason = assess(v.lines, task_sheet=v.task)
    if reason:
        return blocked(im, reason)
    shop_title = loc(SHOP_TITLE.pattern, 55, 690, 42, 125)
    shop_home = loc("主界面|返回主界面", 410, 555, 509, 552)
    if shop_title:
        s = Scene(im, SHOP, note="只浏览，不选择商品或确认购买")
        s.add("H", "退出商店，回主页", shop_home, expected=HOME)
        s.shop_title = shop_title
        return s
    icon = close_icon(im)
    if icon and loc("选择你的心愿", 659, 860, 60, 150):
        s = Scene(im, WISH)
        s.add("X", "关闭签到展示，不选择心愿", icon)
        return s
    if (
        icon
        and re.search(
            "公告|活动资讯|活动说明|活动介绍|活动通知|活动详情|系统通知|最新消息|更新内容",
            text,
        )
        and not re.search("是否|确定|确认|购买|协议|选择|充值", text)
    ):
        s = Scene(im, "说明弹窗")
        s.add("X", "关闭通知", icon)
        return s
    if re.search("(?i:loading)", text):
        return Scene(im, TRANSITION)
    if (
        loc("跳过", 817, 945, 42, 105)
        and re.search("登录奖励|登陆奖励|登录福利|签到奖励", text)
        and (
            re.search("第[0-9一二三四五六七八九十]+天", text)
            or re.search(r"(?i:tap\W*to\W*next)", text.replace(" ", ""))
        )
        and not re.search("是否|确认|购买|取消|协议|验证|密码|消耗", text)
    ):
        s = Scene(im, BONUS)
        s.note = next(
            (t[:24] for t, x, y, c in v.lines if "登录奖励" in t or "登陆奖励" in t),
            "登录奖励",
        )
        s.add("Y", "跳过已发放的登录奖励展示", loc("跳过", 817, 945, 42, 105))
        return s
    if (
        start_visible(im)
        and loc(r"(?i:tapto(?:start|begin))", 330, 630, 453, 534)
        and (
            loc("当前区服[：:]?", 360, 504, 37, 78)
            or loc("幻影夜行", 378, 588, 370, 459)
        )
        and not re.search(
            "取消|确认|重新登录|同意|下载资源|切换区服|账号选择|选择区服", text
        )
    ):
        s = Scene(im, START)
        s.add("P", "Tap To Start · 进入主界面", (480, 500))
        return s
    ok = loc("OK|确定|关闭", 335, 625, 360, 552)
    # Overlay over a dimmed task list: only its own control can be targeted.
    if loc("获得隐藏称号|获得称号|获得新称号", 310, 660, 132, 290):
        ok = loc("OK|确定", 393, 563, 385, 495)
        if not ok or ok[1] > 494 or not enabled(im, ok):
            return Scene(im, TRANSITION)
        s = Scene(im, TITLE)
        s.add("K", "确认已获得的称号", ok)
        return s
    if v.receipt or (tag == "receipt" and ok):
        s = Scene(im, RECEIPT)
        s.add("K", "确认已领取的道具", ok)
        items = []
        for tx, x, y, c in v.lines:
            if 206 < x < 493 and 161 < y < 445 and len(tx) < 13:
                for q, b, d, f in v.lines:
                    match = re.search(r"[xX×](\d+)", q)
                    if 560 < b < 787 and abs(y - d) < 12 and match:
                        items.append(tx + "×" + match[1])
        s.note = "，".join(items)
        return s
    if v.popup and ok and not v.task:
        s = Scene(im, "信息回执")
        s.add("K", "确认已获得的奖励", ok)
        return s
    if tag == "testframe" and v.close:
        s = Scene(im, "新手介绍")
        s.add("X", "关闭介绍", v.close)
        return s
    if tag == "novice":
        s = Scene(im, "新手任务")
        s.add("B", "返回主界面", xy, expected=HOME)
        return s
    if v.task:
        if (
            v.tab is None
            or not v.close
            or not (250 <= v.close[0] <= 441 and 463 <= v.close[1] <= 552)
        ):
            return Scene(im, TRANSITION)
        if patch(im, *v.close, 42, 12).mean() < 115:
            return Scene(im, TRANSITION)
        page = TABS[v.tab]
        s = Scene(im, page)
        s.note = next(
            (
                t
                for t, x, y, c in v.lines
                if 297 < x < 499 and 100 < y < 153 and re.fullmatch(r"\d+/\d+", t)
            ),
            "",
        )
        for i, name in enumerate(TABS):
            y = 151 + i * 69
            if i != v.tab:
                s.add(
                    "DNL"[i],
                    "切换到" + name,
                    loc(name, 55, 190, y - 26, y + 26),
                    expected=name,
                )
        if allow and v.claim and v.claim[0] > 500 and claim_available(im, v.claim):
            s.add("R", "一键领取免费任务奖励", v.claim, True)
        s.add("X", "关闭任务，回主页", v.close, expected=HOME)
        return s
    if v.mail:
        s = Scene(im, GIFT)
        if allow and v.claim and claim_available(im, v.claim):
            s.add("R", "一键领取免费礼物", v.claim, True)
        s.add("X", "关闭礼物，回主页", v.close, expected=HOME)
        return s
    if tag == "home" or (
        loc("任务", 873, 953, 190, 243)
        and loc("礼物", 873, 953, 117, 167)
        and loc("关卡", 674, 865, 372, 465)
        and loc("AP", 175, 317, 36, 88)
    ):
        s = Scene(im, HOME)
        s.add(
            "T",
            "任务（日常、普通、限时）",
            loc("任务", 873, 953, 190, 243),
            expected="任务列表",
        )
        s.add("G", "礼物", loc("礼物", 873, 953, 117, 167), expected=GIFT)
        if loc("新手", 94, 192, 226, 264) and loc("任务", 94, 192, 251, 292):
            s.add("J", "新手任务", (146, 241))
        s.add("V", "查看关卡列表", loc("关卡", 674, 865, 372, 465))
        s.add("I", "浏览商店", loc("商店", 874, 945, 273, 315), expected=SHOP)
        s.add("W", "咒骸散步", loc("咒骸", 866, 945, 337, 379))
        s.note = "任务红点 " + v.badge(175) + " · 礼物红点 " + v.badge(104)
        return s
    # An unrecognized page has no general-purpose coordinate policy. An unambiguous
    # close on an informational popup can be proposed. Never expose a bare OK.
    if (
        v.close
        and re.search("说明|公告|提示|通知|详情|介绍|活动规则|帮助", v.title)
        and not re.search(
            "取消|是否|确认|挑战|领取|提交|付款|扭蛋|招募|出售|重置|花费|登录", text
        )
    ):
        s = Scene(im, "说明弹窗")
        s.add("X", "关闭说明", v.close)
        return s
    if loc("关卡|咒骸散步|派遣|强化关卡|主线剧情|主线关卡", 48, 377, 40, 98) and loc(
        "主界面", 368, 565, 507, 560
    ):
        s = Scene(im, "功能页面")
        s.add("B", "回到主页", loc("主界面", 368, 565, 507, 560), expected=HOME)
        hub = (
            loc("关卡", 63, 164, 42, 96),
            loc("主线关卡", 492, 697, 230, 291),
            loc("主界面", 414, 555, 508, 552),
        )
        if all(hub):
            s.ui_profile = "stage-hub"
            s.ui_anchors = hub
        return s
    # Read-only navigation on other menu pages. Never surface a generic confirm,
    # purchase, spend, reward, battle, text or system control.
    if not re.search(
        "是否|确认|取消|扭蛋|抽取|购买|兑换|出售|使用道具|隐私|登录|授权", text
    ):
        s = Scene(im, "其他菜单")
        for key, label in zip(
            "BHFEPIM",
            ("返回", "主界面", "任务详情", "活动详情", "活动规则", "帮助", "图鉴"),
        ):
            s.add(
                key,
                label,
                loc(label, 15, 944, 48, 550),
                expected=HOME if label == "主界面" else "",
            )
        if s.controls:
            return s
    s = Scene(im, UNKNOWN)
    if re.search(
        "说明|公告|通知|提示|维护|下载完成|活动结束|奖励详情|教程|指引|活动规则", text
    ) and not re.search(
        "是否|确认|购买|支付|花费|登录|扭蛋|招募|放弃|丢失|扣除|退出|删除|挑战|消耗|领取|兑换|充值|重置|战斗|背包已满",
        text,
    ):
        for label in ("取消", "关闭", "稍后", "返回"):
            pos = loc(label, 104, 844, 340, 545)
            if pos and patch(im, *pos, 35, 12).mean() > 85:
                s.exits[label] = pos
    foreground = " ".join(t for t, x, y, c in v.lines if x < 720 or y < 480)
    if not s.controls and re.search(
        "下载中|数据下载中|正在下载|下载进度|下载剩余|下载速度|[0-9]MB/[0-9]|[0-9]KB/s|[0-9]MB/s",
        foreground,
        re.IGNORECASE,
    ):
        return Scene(im, LOADING)
    return s
