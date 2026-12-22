"""A branching replay graph, not a scripted response sequence."""

from PIL import Image, ImageDraw, ImageFont
from scene import GIFT, UNKNOWN, Scene, Target, np
from devices import frame_check
from runner import Replay


def popup_image():
    f = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 42)
    g = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 28)
    im = Image.new("RGB", (960, 573), (18, 30, 48))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        (195, 121, 771, 502),
        radius=12,
        fill=(28, 45, 69),
        outline=(139, 199, 223),
        width=2,
    )
    d.text((480, 173), "活动说明", font=f, fill="white", anchor="mm")
    d.text((480, 280), "这是一条游戏公告", font=g, fill="white", anchor="mm")
    d.rounded_rectangle((350, 419, 610, 481), radius=8, fill="white")
    d.text((480, 450), "关闭", font=g, fill="black", anchor="mm")
    s = Scene(np.asarray(im)[:, :, ::-1].copy(), UNKNOWN, exits={"关闭": (480, 450)})
    return s


def limited():
    s = Scene(np.zeros((573, 960, 3), np.uint8), "限时")
    for k, label, xy, target in (
        ("D", "切换到日常", (129, 152), "日常"),
        ("N", "切换到普通", (129, 218), "普通"),
        ("X", "关闭任务，回主页", (348, 513), "主页"),
    ):
        s.add(k, label, xy, expected=target)
    return s


def gifts():
    f = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 36)
    g = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 23)
    im = Image.new("RGB", (960, 573), (12, 20, 36))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        (110, 40, 865, 550),
        radius=12,
        fill=(28, 45, 69),
        outline=(139, 199, 223),
        width=2,
    )
    d.text((480, 78), "礼物", font=f, fill="white", anchor="mm")
    d.text((480, 305), "暂无可领取礼物", font=g, fill="white", anchor="mm")
    d.rounded_rectangle((279, 490, 404, 532), radius=8, fill="white")
    d.text((342, 511), "关闭", font=g, fill="black", anchor="mm")
    s = Scene(np.asarray(im)[:, :, ::-1].copy(), GIFT)
    s.add("X", "关闭礼物，回主页", (342, 511), expected="主页")
    return s


class TakeoverReplay(Replay):
    def __init__(self, home=False):
        super().__init__()
        self.page = "home" if home else "popup"
        self._replay_reader = None
        nomap = Scene(
            np.zeros((573, 960, 3), np.uint8), "关卡选择", note="没有已通关关卡可选"
        )
        nomap.add("H", "回主页", (480, 525), expected="主页")
        self.extra = {
            "popup": popup_image(),
            "gifts": gifts(),
            "limited": limited(),
            "map": nomap,
        }

    def screen(self):
        return self.extra[self.page] if self.page in self.extra else super().screen()

    def tap(self, s, t, stop):
        if t.key == "Y":
            # Fixture-only hitboxes simulate the game response. The model never
            # receives them as coordinates and live devices never use them.
            q = self.screen()
            im = q.im if isinstance(q, Scene) else q
            if not getattr(s,"turbo_direct",False) and not frame_check(s, im, t)[0]:
                return
            if self.page == "popup":
                possible = [Target("X","关闭",(480,450))]
            elif self.page == "map":
                possible = list(q.controls.values())
            elif isinstance(q,Scene):
                possible = list(q.controls.values())
            else:
                if self._replay_reader is None:
                    from daily import DailyReader
                    self._replay_reader = DailyReader()
                possible = list(self._replay_reader.see(im, False).controls.values())
            hit=[u for u in possible if abs(t.xy[0]-u.xy[0])<=57 and abs(t.xy[1]-u.xy[1])<=28]
            if not hit:
                return
            t=min(hit,key=lambda u: abs(t.xy[0]-u.xy[0])+2*abs(t.xy[1]-u.xy[1]))
        moves = {
            ("popup", "X"): "home",
            ("home", "G"): "gifts",
            ("gifts", "X"): "home",
            ("home", "V"): "map",
            ("map", "H"): "home",
            ("daily", "L"): "limited",
            ("normal", "L"): "limited",
            ("limited", "X"): "home",
            ("limited", "D"): "daily",
            ("limited", "N"): "normal",
        }
        n = moves.get((self.page, t.key))
        if n:
            self.route.append(t.key)
            self.page = n
        else:
            super().tap(s, t, stop)
