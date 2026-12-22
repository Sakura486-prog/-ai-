"""Ground ordinary game navigation in local text, controls and the fresh game window."""
import re
import unicodedata

from scene import TABS, BLOCKED, HOME, RECEIPT, TITLE, START, UNKNOWN, TRANSITION, Scene, close_icon, cv2, np
from home_gate import _stable
from screen_risk import assess

CONTENT = "普通内容选择"
NAV = re.compile(
    r"(?:返回|查看|打开|切换到|进入)?(?:主界面|主页|主线(?:关卡|目录|章节)|关卡(?:列表|详情|选择)?|素材关卡|强化关卡(?:目录)?|最近通关关卡|任务(?:列表|详情)?|日常(?:任务)?|普通(?:任务)?|限时(?:任务)?|派遣(?:列表|一览|任务)?|礼物(?:箱|列表)?|活动(?:详情|规则)|说明|帮助|图鉴|返回|关闭)"
)
SENSITIVE = re.compile(
    r"购买|付费|充值|支付|金额|花费|消耗|抽取|扭蛋|扣费|出售|交易|兑换|密码|账户|账号|帐号|绑定|同意|权限|安装|下载|更新|验证码|实名认证|是否|取消|确认|开始战斗|挑战|扫荡|出击|领取|收取|编成|解锁|强化|付钱|pay|gacha|password",
    re.I,
)
CHROME = re.compile(r"商店|商城|设置|菜单|礼包|扭蛋")
MENU_TITLE = re.compile(r"(?:选择|切换)(?:主线|剧情|故事)?(?:关卡|章节|篇章|内容|路线|模式)")
MENU_WITNESS = re.compile(r"推荐战力|(?:已|未)通关|第.{1,9}(?:章|话|节)|完成.{0,13}(?:章|关)|.{1,14}后解锁")
MENU_NAME = re.compile(r"[\u3400-\u9fff]{2,13}")
MENU_DISABLED = re.compile(r"未解锁|后解锁|未开放|开放条件|锁定|尚未开启")
LOOSE = str.maketrans("關選擇閉現線務禮頁圖錄還開啟鎖戰薦劇購賬帳認擊領掃獎說換許權密鈕門", "关选择闭现线务礼页图录还开启锁战荐剧购账账认击领扫奖说换许权密钮门")
ALIASES = (
    ("主页", "主界面", "首页", "home", "mainmenu"),
    ("关闭", "关掉", "close"),
    ("返回", "返回上一级", "back"),
    ("普通任务", "普通", "一般任务", "normaltasks"),
    ("日常任务", "日常", "dailytasks"),
    ("礼物箱", "礼物列表", "礼物", "giftbox"),
    ("主线", "主线关卡", "主线章节", "主线故事", "mainstory"),
)
REASONS = {
    "no-local-candidate": "没读到可以核实的普通按钮",
    "model-no-target": "模型没给出清楚的按钮位置",
    "invalid-point": "模型返回的坐标或格式不完整",
    "blocked-target": "该按钮不在普通导航范围内",
    "changed-page": "定位期间页面已切换",
    "target-moved": "按钮在两次观察之间移动或消失",
    "no-match": "按钮名未与提出位置附近的控件匹配",
    "ambiguous": "附近有多个相同控件，没猜其中一个",
    "position-offset": "模型位置离按钮太远",
    "weak-anchors": "画面缺少可稳定复核的导航标志",
}


def clean(s):
    return "".join(unicodedata.normalize("NFKC", s).translate(LOOSE).split()).strip("「」『』\"“”'").lower()


def _short_label(s):
    s = re.sub(r"^(?:请)?(?:点击|点开|打开|进入|查看|切换到|选择)", "", clean(s))
    return re.sub(r"(?:按钮|卡片|选项|标签|入口)$", "", s)


def semantic(s):
    s = _short_label(s)
    for items in ALIASES:
        if s in items:
            return items[0]
    return s


def to_model_xy(x, y):
    # Scene.picture() exports [34:572, 2:958], including scaled device captures.
    return round((x - 2) * 1000 / 955), round((y - 34) * 1000 / 537)


def _word(text, x, y):
    return (text, int(x), int(y), min(62, max(15, 5 * len(text) + 9)), 12)


def _plaque(im, x, y):
    # Bright or saturated fill, with top/bottom edges around the localized text.
    # This recognises a visible click area rather than a background caption.
    if not (120 <= x <= 839 and 81 <= y <= 510):
        # The shared closing bar sits near the bottom of the same client crop.
        if not (185 <= x <= 774 and 510 < y <= 527):
            return False
    gray = cv2.cvtColor(im[y-34:y+34, x-102:x+102], cv2.COLOR_BGR2GRAY)
    if gray.shape != (68, 204):
        return False
    filled = np.median(gray[22:46, 36:168]) >= 129
    if not filled:
        return False
    edge = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), .5), 44, 111)
    return bool(
        np.count_nonzero(edge[2:26], axis=1).max() >= 48
        and np.count_nonzero(edge[42:66], axis=1).max() >= 48
    )


def _ordinary_menu(s, lines):
    if s.page != UNKNOWN:
        return None
    title = [r for r in lines if r[3] >= .9 and 260 < r[1] < 700 and 47 < r[2] < 148 and MENU_TITLE.fullmatch(r[0])]
    cues = [r for r in lines if 100 < r[2] < 510 and r[3] >= .85 and MENU_WITNESS.search(r[0])]
    if len(title) != 1 or not cues:
        return None
    exits = [
        _word(t, x, y) for t, x, y, c in lines
        if c >= .91 and 438 < y < 529 and t in ("关闭", "返回") and _plaque(s.im, x, y)
    ]
    if not exits:
        icon = close_icon(s.im)
        if icon is not None:
            exits = [_word("关闭", *icon)]
    if len(exits) != 1:
        return None
    ex = exits[0]
    items = []
    lowest = 510 if ex[2] < 166 else ex[2] - 14
    for t, x, y, c in lines:
        if c < .90 or not 152 < y < lowest:
            continue
        if not MENU_NAME.fullmatch(t) or SENSITIVE.search(t) or t in ("关闭", "返回") or MENU_WITNESS.search(t):
            continue
        if any(abs(xx - x) < 139 and 10 < y - yy < 126 and MENU_DISABLED.search(word)
               for word, xx, yy, confidence in lines if confidence >= .82):
            continue
        if _plaque(s.im, x, y):
            items.append(_word(t, x, y))
    # Do not turn a menu title, descriptive battle power, or disabled tile into
    # actions. Two independent UI anchors track the layer through animated art.
    header = _word(*title[0][:3])
    summary = max(cues, key=lambda v: v[3])
    s.choice_context = (header, ex)
    s.choice_witnesses = (header, ex, _word(*summary[:3]))
    s.choice_items = tuple(items)
    s.page = CONTENT
    s.note = header[0]
    s.add("X", "关闭普通选择面板", ex[1:3])
    return tuple(items) + s.choice_witnesses


def safe_words(s, raw):
    if s.page in (BLOCKED, TRANSITION, START, RECEIPT, TITLE, "扫荡确认", "获得奖励", "商店浏览"):
        return ()
    if assess(raw, task_sheet=s.page in TABS):
        return ()
    lines = [(clean(t), x, y, c) for t, x, y, c in raw]
    if s.page == UNKNOWN and any(CHROME.fullmatch(t) and 36 < y < 172 for t, x, y, c in lines):
        return ()
    menu = _ordinary_menu(s, lines)
    if menu is not None:
        return menu
    out = []
    for t, x, y, c in lines:
        if c >= .90 and 49 < y < 545 and 24 < x < 936 and NAV.fullmatch(t):
            word = _word(t, x, y)
            w, h = word[3:]
            a = s.im[y-h:y+h, max(0, x-w):x+w]
            if a.size and float(a.std()) > 16:
                out.append(word)
    return tuple(out)


def candidates(s):
    if s.page == CONTENT:
        return getattr(s, "choice_items", ())
    ws = getattr(s, "ground_words", ())
    taken = [t.xy for t in s.controls.values()]
    return tuple(
        w for w in ws
        if w[0] not in ("派遣", "强化关卡") and not SENSITIVE.search(w[0])
        and (w[2] > 92 or w[0] in ("关闭", "返回") or w[0].startswith("返回"))
        and not any(abs(w[1] - x) <= 14 and abs(w[2] - y) <= 10 for x, y in taken)
    )


def _witnesses(s):
    controls = tuple(_word(t.label, *t.xy) for t in s.controls.values() if not t.claim and t.key not in "AERQZ")
    return getattr(s, "choice_witnesses", getattr(s, "ground_words", ()) + controls)


def _neighbor_spelling(needle, item):
    needle, item = _short_label(needle), _short_label(item)
    return (
        len(needle) == len(item) >= 4
        and MENU_NAME.fullmatch(needle) and MENU_NAME.fullmatch(item)
        and sum(a != b for a, b in zip(needle, item)) == 1
    )


def check_proposal(ans, old, new):
    if type(ans) != dict or set(ans) != {"action", "x", "y", "label", "evidence"}:
        return None, "invalid-point"
    if ans["action"] == "STOP":
        return None, "model-no-target"
    if ans["action"] != "POINT" or ans["evidence"] != "visible_label" or not isinstance(ans["label"], str):
        return None, "invalid-point"
    label = clean(ans["label"])
    if not label or len(label) > 24:
        return None, "invalid-point"
    if SENSITIVE.search(label) or CHROME.fullmatch(label):
        return None, "blocked-target"
    x, y = ans["x"], ans["y"]
    if type(x) != int or type(y) != int or not 0 <= x <= 1000 or not 0 <= y <= 1000:
        return None, "invalid-point"
    if old.page != new.page or new.page in (BLOCKED, TRANSITION):
        return None, "changed-page"
    px, py = round(2 + x * 955 / 1000), round(34 + y * 537 / 1000)
    name = semantic(label)
    pool = candidates(new)
    matched = [w for w in pool if name == semantic(w[0])]
    fuzzy = not matched
    if fuzzy:
        matched = [w for w in pool if _neighbor_spelling(label, w[0])]
    if not matched:
        return None, "no-match"
    # Match the bar or card label region, not a model pixel; snap to the current
    # independently observed label. Never use distant or overlapping targets.
    found = [w for w in matched
             if abs(px-w[1]) <= w[3] + (12 if fuzzy else 43 if new.page == CONTENT else 27)
             and abs(py-w[2]) <= (20 if fuzzy else 41 if new.page == CONTENT else 30)]
    if not found:
        return None, "position-offset"
    if len(found) != 1:
        return None, "ambiguous"
    word = found[0]
    dist = abs(px-word[1]) + 2 * abs(py-word[2])
    if any(w != word and abs(px-w[1]) + 2 * abs(py-w[2]) + 10 < dist
           and abs(px-w[1]) < w[3] + 16 and abs(py-w[2]) < 24 for w in pool):
        return None, "ambiguous"
    before = [w for w in candidates(old)
              if w[0] == word[0] and max(abs(w[1]-word[1]), abs(w[2]-word[2])) <= 5]
    if len(before) != 1:
        return None, "target-moved"
    old_gray = cv2.cvtColor(old.im, cv2.COLOR_BGR2GRAY)
    new_gray = cv2.cvtColor(new.im, cv2.COLOR_BGR2GRAY)
    if not _stable(old_gray, new_gray, *word[1:]):
        return None, "target-moved"
    witnesses = []
    old_witness = _witnesses(old)
    for lab, cx, cy, w, h in _witnesses(new):
        if abs(cx - word[1]) + abs(cy - word[2]) < 45:
            continue
        if any(abs(cx-roi[0])+abs(cy-roi[1]) < 41 for roi in witnesses):
            continue
        if sum(a[0] == lab and max(abs(cx-a[1]), abs(cy-a[2])) <= 5 for a in old_witness) != 1:
            continue
        if _stable(old_gray, new_gray, cx, cy, w, h):
            witnesses.append((cx, cy, w, h))
    if len(witnesses) < 2:
        return None, "weak-anchors"
    view = Scene(new.im, new.page, note=new.note, controls=dict(new.controls))
    if new.page == CONTENT:
        view.choice_context = new.choice_context
        view.choice_witnesses = new.choice_witnesses
        view.choice_items = new.choice_items
    view.ground_words = getattr(new, "ground_words", ())
    view.ground_lease = (word[1:], tuple(witnesses[:3]))
    view.add("Z", "定位普通控件：" + word[0], word[1:3])
    if "Z" not in view.controls:
        return None, "position-offset"
    return view, "verified"


def verify_proposal(ans, old, new):
    return check_proposal(ans, old, new)[0]


def gate(s, new):
    chosen, witnesses = s.ground_lease
    a = cv2.cvtColor(s.im, cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(new, cv2.COLOR_BGR2GRAY)
    return _stable(a, b, *chosen) and sum(_stable(a, b, *r) for r in witnesses) >= 2


def menu_close_gate(s, new, target):
    head, close = s.choice_context
    a = cv2.cvtColor(s.im, cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(new, cv2.COLOR_BGR2GRAY)
    return target.xy == close[1:3] and all(_stable(a, b, *w[1:]) for w in (head, close))

