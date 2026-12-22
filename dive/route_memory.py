"""Only observed round-trips are blocked; background pixels never define progress."""

from collections import deque

from scene import BLOCKED, TRANSITION, UNKNOWN

BACK = {"B", "H", "X"}
RESOURCE = {"R", "E", "A", "Q"}


def identity(s):
    # Some map subpages share their page title; structural UI clues separate
    # them. Use only scene properties and candidate identities, never pixels.
    hint = s.note[:48] if s.page in ("关卡选择", "已通关关卡", "派遣列表") else ""
    return s.page, hint, tuple((k, t.expected) for k, t in sorted(s.controls.items()))


class RouteMemory:
    def __init__(self):
        self.moves = deque(maxlen=8)
        self.blocked = {}
        self.events = 0

    def observe(self, previous, t, after, verified=True):
        if t.key in RESOURCE:
            # Actual progress can reopen a previously fruitless route.
            if verified:
                self.moves.clear()
                self.blocked.clear()
            return
        if not verified or after.page in (UNKNOWN, TRANSITION, BLOCKED):
            return
        a, b = identity(previous), identity(after)
        if a == b:
            return
        if t.key in BACK and self.moves:
            origin, key, label, visited = self.moves[-1]
            if origin == b and visited == a and key not in BACK:
                self.blocked.setdefault(b, {})[key] = (label, a[0])
                self.events += 1
        self.moves.append((a, t.key, t.label, b))

    def forbidden(self, s):
        return self.blocked.get(identity(s), {})

    def hint(self, s):
        forb = self.forbidden(s)
        if not forb:
            return ""
        names = "、".join(
            f"{label}（此前进入{page}后直接返回）" for label, page in forb.values()
        )
        return (
            "无进展往返已锁："
            + names
            + "。不要重复。若没有通往目标的候选，选 STOP；不要乱试无关入口。"
        )
