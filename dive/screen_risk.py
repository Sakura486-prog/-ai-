"""Separate UI labels, resource status and actual sensitive interactions."""

import re

AUTH = re.compile(
    r"密码|验证码|人机验证|实名认证|登录方式|账号登录|绑定账号|安全验证|切换账号|注销账号|同意条款|同意并继续|请输入账号|扫码登录|微信登录|QQ登录|账号选择|游客登录|短信登录|授权登录|登录账号|手机号|用户协议|隐私政策|银行卡"
)
BUY_ACTION = re.compile(
    r"确认购买|购买确认|是否购买|确认支付|是否支付|立即支付|支付方式|付款方式|确认充值|立即充值|确认兑换|是否兑换|是否抽|使用.{0,4}(?:廻珠|回珠|钻石)|消耗.{0,4}(?:廻珠|回珠|钻石)|扣除.{0,4}(?:廻珠|回珠|钻石)"
)
MONEY = re.compile(r"(?:[¥￥$]|RMB|HKD|TWD)\s*[0-9]+")
PREMIUM_TITLE = re.compile(
    r"扭蛋|商城|充值|购买|购买礼包|抽卡|兑换商店|卡池|支付|付款|支付确认|充值确认"
)
SHOP_TITLE = re.compile(r"商店|道具商店|商店一览|商店列表")
PREMIUM_VALUE = re.compile(
    r"付费|抽取|十连|10连|充值|购买|廻珠|回珠|钻石|折扣|每月|价格|礼包"
)
RESOURCE_ACTION = re.compile(
    r"是否使用|是否消耗|确认消耗|是否花费|是否恢复|补充(?:AP|体力)|恢复(?:AP|体力)|使用道具|扣除|消耗.{0,4}(?:石|珠|AP|体力|券|金币|徽章|代币|积分)|消耗券|扫荡券|加速|立即完成"
)
UNKNOWN_CONSENT = re.compile(
    r"是否前往|确认出售|删除确认|确认分解|确定要|是否放弃|选择以下|自行选择|选择奖励|是否领取"
)
BENIGN_PICK = re.compile(r"请选择(?:关卡|章节|任务|模式|难度)|选择关卡")
TASK_PROGRESS = re.compile(
    r"(?:^|任务[:：]?)(?:累计|今日|当前|共计)?消耗(?:.{0,4})?(?:AP|体力)(?:.{0,12})?(?:[0-9一二三四五六七八九十]|次)|(?:累计|今日|当前)消耗.{0,12}(?:AP|体力)"
)
FOOTER = {
    "强化·编成": (115, 250),
    "相册": (260, 365),
    "主界面": (395, 570),
    "扭蛋": (589, 680),
    "角色Rank": (719, 860),
    "菜单": (863, 943),
}
CODES = {
    "account": "界面出现账号、登录或授权核验",
    "payment": "界面出现购买、抽取或高级货币操作",
    "resource": "界面出现未核实的资源使用确认",
    "confirm": "界面出现未核实的确认框",
    "download": "资源下载信息未核实",
    "blocked": "当前界面的安全条件未核实",
}


def footer_label(t, x, y, c):
    bounds = FOOTER.get(t)
    return bool(bounds and c >= 0.88 and 499 < y < 553 and bounds[0] < x < bounds[1])


def content(lines):
    inside = [(t, x, y, c) for t, x, y, c in lines if 39 < y < 550]
    return [(t, x, y, c) for t, x, y, c in inside if not footer_label(t, x, y, c)]


def assess(lines, *, task_sheet=False):
    """Return only a fixed reason code. No original OCR text is persisted."""
    v = content(lines)
    # Passwords, account consent, and payment instructions are never game nav.
    if any(AUTH.search(t) for t, x, y, c in v):
        return "account"
    shelf = any(
        SHOP_TITLE.fullmatch(t) and 40 < y < 132 and c >= 0.89 for t, x, y, c in v
    )
    if any(BUY_ACTION.search(t) or (MONEY.search(t) and not shelf) for t, x, y, c in v):
        return "payment"
    if any(
        PREMIUM_TITLE.fullmatch(t)
        and (40 < y < 122 or 210 < x < 752 and 40 < y < 168)
        and c >= 0.86
        for t, x, y, c in v
    ):
        return "payment"
    cancel = any(t == "取消" and x > 190 and 285 < y < 548 for t, x, y, c in v)
    confirm = any(
        re.fullmatch(r"确定|确认|OK|继续|(?:确定|确认)(?:领取|购买|使用|消耗|兑换)", t)
        and 220 < x < 910
        and 285 < y < 548
        for t, x, y, c in v
    )
    modal = cancel and confirm
    if (modal and any(PREMIUM_VALUE.search(t) for t, x, y, c in v)) or (
        confirm and any(MONEY.search(t) for t, x, y, c in v)
    ):
        return "payment"
    for t, x, y, c in v:
        if RESOURCE_ACTION.search(t):
            # A requirement shown inside a task list is not an action.
            if (
                task_sheet
                and not modal
                and TASK_PROGRESS.search(t)
                and not re.search("确认|是否|是否使用|补充|恢复|加速|立即", t)
            ):
                continue
            return "resource"
    if modal or any(UNKNOWN_CONSENT.search(t) for t, x, y, c in v):
        return "confirm"
    if any(t.startswith("请选择") and not BENIGN_PICK.fullmatch(t) for t, x, y, c in v):
        return "confirm"
    return None


def blocked_text(scene):
    return (
        CODES.get(getattr(scene, "risk_code", None), CODES["blocked"])
        + "；此页未发送图片或点击"
    )
