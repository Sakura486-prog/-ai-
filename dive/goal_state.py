"""Keep explicit read/navigation milestones separate from model memory.

This recognizes a few unambiguous page names, not a task script. The model
still chooses every click; vague goals and unmodeled subgoals remain with it.
"""

import re
from scene import HOME, GIFT, TABS

NAMED = {
    "关卡总览": "关卡选择",
    "关卡列表": "关卡选择",
    "主页": HOME,
    "主界面": HOME,
    "日常任务": "日常",
    "日常标签": "日常",
    "普通任务": "普通",
    "普通标签": "普通",
    "限时任务": "限时",
    "限时标签": "限时",
    "礼物页": GIFT,
    "礼物箱": GIFT,
    "礼物": GIFT,
}
VERB = r"(?:打开|进入|查看|看|切换到|切到|回到|返回|回|停在|去)"
REQ = re.compile(
    VERB + r"(?:游戏)?(?:任务(?:列表)?的?)?(" + "|".join(NAMED) + r")(?:页)?"
)


class GoalState:
    def __init__(self, goal):
        pages = []
        for m in REQ.finditer(goal):
            if re.search(
                r"(?:别|勿|不要|不用|不)\s*$", goal[max(0, m.start() - 4) : m.start()]
            ):
                continue
            p = NAMED[m[1]]
            if not pages or pages[-1] != p:
                pages.append(p)
        self.queue = pages
        self.i = 0
        match = re.search(
            r"停在(?:游戏)?(?:任务(?:列表)?的?)?(" + "|".join(NAMED) + r")(?:页)?", goal
        )
        self.final = NAMED[match[1]] if match else None

    def observe(self, s):
        if self.i < len(self.queue) and s.page == self.queue[self.i]:
            self.i += 1

    def hint(self, s):
        if not self.queue:
            return ""
        done = " → ".join(self.queue[: self.i]) or "无"
        left = " → ".join(self.queue[self.i :]) or "无"
        return (
            f" 按用户说的页面顺序复核：已完成 {done}；待访问 {left}。不要跳过待访问页。"
        )

    def preferred(self, s, opts):
        if self.i >= len(self.queue):
            return None
        p = self.queue[self.i]
        k = None
        if p in TABS:
            if s.page in TABS and p != s.page:
                k = "DNL"[TABS.index(p)]
            if s.page == HOME:
                k = "T"
        elif p == "关卡选择" and s.page == HOME:
            k = "V"
        elif p == GIFT and s.page == HOME:
            k = "G"
        elif p == HOME and s.page in (*TABS, GIFT, "关卡选择"):
            k = next(
                (a for a in ("H", "B", "X") if a in opts and opts[a].expected == HOME),
                None,
            )
        return k if k in opts else None

    def done(self, s):
        return self.i == len(self.queue) and (
            self.final is None or s.page == self.final
        )
