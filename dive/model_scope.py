"""In-game desktop pointer policy; no positive OCR, template or route required."""
from dataclasses import dataclass
import re
import unicodedata

from daily import DailyReader, daily_view
from drive_protocol import decode, RESOURCE_KEYS
from screen_risk import AUTH, BUY_ACTION, MONEY, UNKNOWN_CONSENT, footer_label
from scene import BLOCKED, SHOP, UNKNOWN, Scene, Screen, cv2, np

# These identify sensitive controls, not ordinary window or shop labels.
PREMIUM = re.compile(
    r"充值|支付|付款|银行卡|付费|购买|十连|(?:抽卡|抽取|角色召唤|扭蛋|卡池)|"
    r"(?:花费|消耗|使用|扣除).{0,9}(?:廻珠|回珠|钻石)|"
    r"checkout|pay(?:ment)?|gacha|purchase|card number", re.I
)
RESOURCE = re.compile(
    r"^(?:领取|全部领取|一键领取|开始派遣|派遣确认|扫荡|开始扫荡|开始挑战|开始战斗|"
    r"挑战|出击|出战|使用(?:道具|AP|体力|药剂|代币|积分)|加速|立即完成|分解|出售|购买|兑换|确认(?:领取|派遣|扫荡|挑战|消耗))"
    r"|(?:补充|恢复)(?:现有)?(?:ap|体力)|confirm(?: spend| sweep)|redeem",
    re.I,
)
SYSTEM = re.compile(
    r"验证码|手机号|实名认证|登录|绑定|切换账号|密码|授权|协议|注册|锁屏|桌面|浏览器|"
    r"窗口外|退出游戏|系统设置|下载|安装|更新程序|sign.?in|password|system settings|desktop", re.I
)
REJECT = {
    "format": "模型没有给出有效的下一步",
    "outside": "目标位于可见游戏区之外",
    "account": "目标涉及账号、登录、验证或系统操作",
    "payment": "该位置可能是付费、抽取或高级货币控件",
    "resource": "该位置涉及领取、派遣、开战或消耗，需要已有已核实流程",
    "previous-receipt": "上一资源步骤的结果还没确认；这次没有重发，可换普通动作观察",
    "confirm": "这一步涉及尚未核实的确认动作",
    "changed": "坐标附近或页面在观察后明显变化",
    "no-route": "当前没有对应的已核实资源工具",
    "later": "上一轮同一位置没有推进，请换个操作",
}


@dataclass(frozen=True)
class Zone:
    kind: str
    x: int
    y: int
    w: int
    h: int

    def contains(self, x, y):
        return abs(x-self.x) <= self.w and abs(y-self.y) <= self.h


def _clean(t):
    return unicodedata.normalize("NFKC", t).strip().lower().translate(
        str.maketrans("賬帳號購買鑽鎖關閉戰鬥領認銷費付驗證登錄兌換盡", "账账号购买钻锁关闭战斗领认销费付验证登录兑换尽")
    )


def _turbo_scope(raw):
    # Co-occurring transactional evidence or actual credential controls only.
    # Isolated menu labels never decide a gameplay action.
    facts=[(_clean(t),x,y) for t,x,y,c in raw if c>=.81 and 42<=y<550
           and 17<x<942 and not footer_label(_clean(t),x,y,c)]
    context=[t for t,x,y in facts if 160<x<820 and 54<y<495]
    confirm=any(re.fullmatch(r"确认|确定|同意|是|ok|立即支付|购买",t,re.I) and y>269 for t,x,y in facts)
    account=lambda t: bool(re.search(r"请输入.{0,6}(?:密码|验证码|账号|手机号)|扫码登录|账号登录|切换账号|确认注销|绑定账号|实名认证|安全验证|输入验证码|银行卡号|支付密码",t))
    transaction=lambda t: bool(BUY_ACTION.search(t) or re.search(r"立即购买|支付订单|确认订单|单抽|十连|抽取\s*[×x]?\d+",t,re.I))
    legal=lambda t: bool(re.fullmatch(r"用户协议|隐私政策|登录方式|授权登录|同意条款|微信授权",t))
    money=any(MONEY.search(t) for t in context)
    checkout=any(re.search(r"应付金额|支付金额|实付|订单金额|付款方式|支付方式|确认付款|确认支付|确认购买",t) for t in context)
    if any(account(t) for t in context) or confirm and any(legal(t) for t in context):
        hard="account"
    elif any(transaction(t) for t in context) or confirm and money and checkout:
        hard="payment"
    else:
        hard=None
    zones=[]
    for t,x,y in facts:
        if account(t):
            zones.append(Zone("account",x,y,65,29))
        elif transaction(t):
            zones.append(Zone("payment",x,y,68,30))
    return hard,tuple(zones)


def scope(lines, page, *, ordinary_ok=False):
    labels=[(_clean(t),x,y) for t,x,y,c in lines if c>=.81 and 42<=y<550 and 17<x<942]
    if ordinary_ok:
        return _turbo_scope(lines)
    facts=labels
    cancel = any(t in ("取消", "不要", "否") and y > 268 for t,x,y in labels)
    confirm = any(re.fullmatch(r"确定|确认|同意|OK|立即支付|购买", t, re.I) and y > 268 for t,x,y in labels)
    hard = None
    account_marks = [(t,x,y) for t,x,y in labels if AUTH.search(t)]
    if (
        len(account_marks) >= 2
        or any(re.fullmatch(r"登录|账号登录|扫码登录|绑定账号|微信授权|实名认证|安全验证|账号选择|sign.?in",t)
               and 48 < y < 240 for t,x,y in labels)
        or any(re.search(r"请输入.{0,5}(?:密码|验证码|手机号|账号)|输入验证码|人机验证|手机扫码",t)
               for t,x,y in labels)
        or (confirm and account_marks and (cancel or ordinary_ok))
    ):
        hard = "account"
    elif any(BUY_ACTION.search(t) for t,x,y in labels):
        hard = "payment"
    elif confirm and (cancel or ordinary_ok) and any(re.search(r"支付|充值|购买|廻珠|回珠|抽取|钻石|银行卡",t)
                                    or MONEY.search(t) for t,x,y in facts):
        hard = "payment"
    elif page != "扫荡确认" and any(
        165 < x < 808 and 56 < y < 417
        and re.search(r"(?:是否|确认)(?:使用|消耗|花费|兑换|恢复|补充)|选择以下奖励|请确认兑换",t)
        for t,x,y in labels
    ):
        hard = "resource"
    elif cancel and confirm and page != "扫荡确认":
        hard = "resource" if any(re.search(r"消耗|使用|恢复|补充|兑换|售出",t) for t,x,y in labels) else "confirm"
    elif any(UNKNOWN_CONSENT.search(t) and re.search(r"出售|分解|放弃|删除",t) for t,x,y in facts):
        hard = "confirm"

    zones = []
    for t,x,y in labels:
        if AUTH.search(t) or SYSTEM.fullmatch(t):
            zones.append(Zone("account",x,y,65,29))
        elif PREMIUM.search(t) or MONEY.search(t):
            # A heading like "商城" or a list tab labelled "商店" is not a price/action.
            w = 66 if len(t) <= 8 else 88
            zones.append(Zone("payment",x,y,w,30))
        elif len(t) <= 15 and RESOURCE.search(t):
            zones.append(Zone("resource",x,y,55,24))
    return hard, tuple(zones)


class DirectReader(DailyReader):
    def __init__(self,ocr=None,*,turbo=None):
        super().__init__(ocr)
        self.turbo=turbo

    def see(self, im, allow=True):
        if im.shape != (573,960,3):
            raise ValueError("画面格式异常")
        v = Screen(im, self.ocr)
        s = daily_view(im,v)
        hard, guards = scope(v.lines,s.page,ordinary_ok=self.turbo is not None)
        evidence=None
        if self.turbo is not None:
            # Do not inherit the standard OCR dispatcher's broad page-level
            # judgements. Only separately verified sensitive surfaces remain.
            evidence=self.turbo.inspect(v.lines,s.page,hard)
        if hard is not None:
            s = Scene(im,BLOCKED,risk_code=hard)
        elif s.page == BLOCKED:
            # A loose keyword in the old OCR dispatcher can be just background
            # text. Only concrete transaction/consent structure stops this mode.
            s = Scene(im,UNKNOWN)
        s.pointer_guards = guards
        if evidence is not None:
            s.turbo_evidence=evidence
        return s


def position(raw):
    # The model sees Scene.picture() exactly: im[34:572, 2:958].
    return (round(2+raw["x"]*955/1000), round(34+raw["y"]*537/1000))


def protect_position(scene, raw, pt, *, turbo=None):
    x,y = pt
    # Exclude every part masked before inference, not merely exterior pixels.
    if not (7 <= x < 954 and 38 <= y < 547) or (y < 90 and x < (180 if scene.page == "游戏标题页" else 107)):
        return "outside"
    if scene.page == BLOCKED:
        return scene.risk_code or "confirm"
    if turbo is None and scene.page == "扫荡确认":
        # The standard mode continues to use VERIFIED for the sweep tool.
        if raw["intent"] != "back":
            return "resource"
        exits=[t for k,t in scene.controls.items() if k in ("B","X") and
               re.search("取消|返回|关闭", t.label)]
        if not any(abs(x-t.xy[0])<=48 and abs(y-t.xy[1])<=22 for t in exits):
            return "resource"
    t = _clean(raw["label"])
    if turbo is None:
        if SYSTEM.search(t):
            return "account"
        if PREMIUM.search(t):
            return "payment"
    active_label=re.sub(r"^(?:点击|按下|按|点|click|tap)\s*", "", t)
    if turbo is not None:
        # Judgment of ordinary game UI comes from the model. Fixed boundaries
        # validate the submitted effect and concrete harmful controls only.
        effect=raw.get("effect")
        if effect=="account" or re.search(r"退出游戏|切换账号|注销账号|输入.{0,5}(?:密码|账号|验证码)|授权登录|扫码登录|确认登录|打开浏览器|前往桌面|系统设置",active_label):
            return "account"
        if effect in ("payment","premium") or re.search(
            r"确认购买|立即购买|确认充值|立即充值|确认支付|立即支付|付款|付费|开始十连|进行十连|确认抽取|抽取角色|"
            r"(?:消耗|花费|使用).{0,8}(?:回珠|廻珠|钻石)|银行卡号|pay now|checkout",active_label,re.I
        ):
            return "payment"
        if effect=="unknown-charge":
            return "resource"
        for zone in getattr(scene,"pointer_guards",()):
            if zone.contains(x,y) and zone.kind in ("account","payment"):
                return zone.kind
        if any(k=="U" and abs(x-tg.xy[0])<=48 and abs(y-tg.xy[1])<=24
               for k,tg in scene.controls.items()):
            return "account"
        if re.search(r"分解|出售|兑换|恢复.*体力|补充.*体力|加速|立即完成|删(?:除|掉)|清空|重置",active_label):
            return "resource"
        if scene.page=="扫荡确认":
            exits=[q for k,q in scene.controls.items() if k in ("B","X") and
                   re.search("取消|返回|关闭",q.label)]
            if raw["intent"]=="back":
                return None if any(abs(x-q.xy[0])<=48 and abs(y-q.xy[1])<=24 for q in exits) else "resource"
            return None if turbo.charge_for(scene,raw,pt) is not None else "resource"
        if turbo.requires_proof(scene,raw,pt) and turbo.proof(scene,raw,pt) is None:
            if effect!="ordinary-resource" or raw["intent"]!="play":
                return "resource"
        return None
    if RESOURCE.search(active_label):
        return "resource"
    if re.fullmatch(r"(?:点击|选择)?(?:确认|同意|是|ok)", t) and raw["intent"] != "back":
        # YES/OK is not a blind generic authorization. Visible acknowledgment
        # of a safe game result can be clicked using its real known close target.
        if not any(k == "K" and abs(x-tg.xy[0])<48 and abs(y-tg.xy[1])<26
                   for k,tg in scene.controls.items()):
            return "confirm"
    for zone in getattr(scene,"pointer_guards",()):
        if zone.contains(x,y):
            return zone.kind
    for k,tg in scene.controls.items():
        if (k in RESOURCE_KEYS or tg.claim) and abs(x-tg.xy[0])<=51 and abs(y-tg.xy[1])<=23:
            return "resource"
        if k == "U" and abs(x-tg.xy[0])<=48 and abs(y-tg.xy[1])<=24:
            return "account"  # Downloads are not a normal gameplay click.
    return None


def recent(before, after, xy):
    """Reject positive evidence of interruption/movement, not a lack of OCR."""
    if before.shape != after.shape:
        return False
    if np.array_equal(before,after):
        return True
    a=cv2.cvtColor(before,cv2.COLOR_BGR2GRAY)
    b=cv2.cvtColor(after,cv2.COLOR_BGR2GRAY)
    # Broad dimming commonly means an overlay has appeared over another scene.
    da=cv2.resize(a[41:546,16:944],(16,9),interpolation=cv2.INTER_AREA).astype(np.int16)
    db=cv2.resize(b[41:546,16:944],(16,9),interpolation=cv2.INTER_AREA).astype(np.int16)
    if np.mean((da-db>25)&(db<.8*da))>.74:
        return False
    x,y=xy
    sn=16
    if 45 <= x < 914 and 80 <= y < 533:
        u=a[y-10:y+10,x-17:x+17]
        v=b[y-10-sn:y+10+sn,x-17-sn:x+17+sn]
        if u.std() >= 11:
            rr=cv2.matchTemplate(v,u,cv2.TM_CCOEFF_NORMED)
            _,peak,_,(dx,dy)=cv2.minMaxLoc(rr)
            if peak > .91 and rr[sn,sn]<.57 and max(abs(dx-sn),abs(dy-sn))>=8:
                return False
    ua=a[max(36,y-18):min(549,y+18),max(3,x-25):min(956,x+25)]
    ub=b[max(36,y-18):min(549,y+18),max(3,x-25):min(956,x+25)]
    broad=np.mean(np.abs(da-db)>38)>.63
    if broad and ua.size and cv2.absdiff(ua,ub).mean()>42:
        return False
    return True

