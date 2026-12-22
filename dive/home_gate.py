"""Fixed HUD/toolbar freshness checks exclude animated game artwork."""

from scene import SHOP, TABS, cv2, np, pilot

# Four separate HUD regions, all stable across character/banner rotations.
# Each is centered on the label; notification badges and animated character
# dialogue stay outside these narrow regions.
HUD = ((909, 216, 19, 9), (910, 147, 19, 9), (756, 424, 35, 16), (483, 536, 41, 10))
TARGET_SIZE = {"T": (19, 9), "G": (19, 9), "V": (35, 16), "W": (18, 9), "J": (26, 19)}
SEARCH = 8
MAX_SHIFT = 3


def _texture(im):
    return cv2.Laplacian(cv2.GaussianBlur(im, (3, 3), 0.6), cv2.CV_32F)


def _stable(previous, current, x, y, w, h):
    r = SEARCH
    oh, ow = current.shape
    # Avoid constant templates or crops past the client border.
    if not (w + r <= x < ow - w - r and h + r + 34 <= y < oh - h - r):
        return False
    a = previous[y - h - r : y + h + r, x - w - r : x + w + r]
    b = current[y - h - r : y + h + r, x - w - r : x + w + r]
    t = _texture(a)[r:-r, r:-r]
    fg = t < -28
    if np.count_nonzero(fg) < 35:
        return False
    u = _texture(b)
    _, corr, _, (j, i) = cv2.minMaxLoc(cv2.matchTemplate(u, t, cv2.TM_CCOEFF_NORMED))
    if corr < 0.88 or abs(j - r) > MAX_SHIFT or abs(i - r) > MAX_SHIFT:
        return False
    match = u[i : i + 2 * h, j : j + 2 * w]
    old = a[r:-r, r:-r]
    hit = b[i : i + 2 * h, j : j + 2 * w]
    # Correlation alone ignores dimming. Recheck foreground brightness and
    # edge contrast so dimmed/covered buttons cannot inherit a decision.
    if abs(float(hit[fg].mean()) - float(old[fg].mean())) > 25:
        return False
    contrast = float(match[fg].mean() / t[fg].mean())
    return 0.68 <= contrast <= 1.53


def home_gate(old, new, target):
    previous = cv2.cvtColor(old, cv2.COLOR_BGR2GRAY)
    current = cv2.cvtColor(new, cv2.COLOR_BGR2GRAY)
    if pilot.identify(current)[0] in ("receipt", "daily", "novice", "testframe"):
        return False
    # Never fall back to whole-frame resemblance. Identifying the Home rail
    # and matching the selected hit region are independent requirements.
    if not all(_stable(previous, current, *anchor) for anchor in HUD):
        return False
    w, h = TARGET_SIZE.get(target.key, (22, 9))
    return _stable(previous, current, *target.xy, w, h)


def navigation_gate(s, new, target):
    """None means no audited layout for this page, so keep the ordinary gate."""
    profile = getattr(s, "ui_profile", None)
    if s.page == SHOP:
        if target.key != "H" or not getattr(s, "shop_title", None):
            return False, "shop-read-only"
        a = cv2.cvtColor(s.im, cv2.COLOR_BGR2GRAY)
        b = cv2.cvtColor(new, cv2.COLOR_BGR2GRAY)
        return (
            _stable(a, b, *s.shop_title, 23, 10) and _stable(a, b, *target.xy, 42, 10)
        ), "shop-read-only-exit"
    if profile != "stage-hub" and s.page not in TABS:
        return None
    prev = cv2.cvtColor(s.im, cv2.COLOR_BGR2GRAY)
    now = cv2.cvtColor(new, cv2.COLOR_BGR2GRAY)
    tag = pilot.identify(now)[0]
    if profile == "stage-hub":
        if tag in ("home", "daily", "receipt", "novice", "testframe"):
            return False, "stage-hub-page"
        head, main, foot = s.ui_anchors
        main_size = (51, 15) if getattr(s, "hub_primary", True) else (25, 12)
        anchors = ((*head, 25, 13), (*main, *main_size), (*foot, 42, 10))
    else:
        if tag in ("home", "receipt", "novice", "testframe") or "X" not in s.controls:
            return False, "task-page"
        cy = (151, 220, 289)[TABS.index(s.page)]
        anchors = ((480, 69, 36, 13), (130, cy, 33, 18), (*s.controls["X"].xy, 45, 12))
    if not all(_stable(prev, now, *a) for a in anchors):
        return False, profile or "task-layout"
    # For direct resource actions, also keep the button/background color.
    w, h = {"H": (42, 10), "F": (52, 15), "R": (47, 12), "X": (33, 11)}.get(
        target.key, (24, 11)
    )
    if not _stable(prev, now, *target.xy, w, h):
        return False, "target-glyph"
    if target.claim:
        from scene import claim_available

        if not claim_available(new, target.xy):
            return False, "claim-disabled"
    return True, profile or "task-layout"
