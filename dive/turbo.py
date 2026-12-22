"""Optional, evidence-based Turbo game permissions. Never interprets model text as proof of a cost."""
from dataclasses import dataclass
import re
import unicodedata

from screen_risk import AUTH, BUY_ACTION, MONEY, PREMIUM_TITLE, footer_label

# Ordinary owned resources only, explicitly named by the visible game UI.
_MATERIAL = ("jp", "金币", "强化石", "经验书", "强化素材", "经验素材", "升级素材", "咒物强化素材", "修炼灯")
_AP = ("ap", "体力")
_NAMES = "|".join(sorted((*_AP, *_MATERIAL), key=len, reverse=True))
_COST = re.compile(r"^(?:本次|预计)?(?:消耗|需要|所需|花费|使用)[:：]?(?:(?P<n>" + _NAMES + r")[:：×x]?(?P<a>\d+)|(?P<b>\d+)(?P<m>" + _NAMES + r"))$")
_BAL = re.compile(r"^(?:当前|剩余|持有|拥有|可用)[:：]?(?P<n>" + _NAMES + r")[:：×x]?(?P<a>\d+)(?:/\d+)?$")
_NO_COST = re.compile(r"^(?:无需|不)(?:消耗|使用)(?:ap|体力)$")
_BATTLE = re.compile(r"^(?:(?:开始|进入)(?:挑战|战斗)|挑战|出击|出战)$")
_BATTLE_TITLE = re.compile(r"关卡详情|挑战准备|战斗准备|出战编成|关卡信息|主线关卡|挑战确认|战斗确认")
_TEAM = re.compile(r"^(?:编成|编队|队伍编成|编辑队伍|编辑编成|更换角色|更换队员|确认编成|完成编成|保存编成|保存队伍|确定编成)$")
_TEAM_TITLE = re.compile(r"^(?:队伍|队伍编成|出战编成|编队|编成编辑|编辑队伍|角色编成|编成)$")
_UPGRADE = re.compile(r"^(?:(?:开始|确认|一键)?(?:强化|升级|升阶|提升等级|等级提升|咒物强化|角色强化|技能强化|技能升级|回想残滓强化))$")
_UPGRADE_TITLE = re.compile(r"角色强化|技能强化|技能升级|咒物强化|回想残滓强化|等级提升|强化确认|升级确认|强化素材")
_COMBAT = re.compile(r"^(?:普通攻击|攻击|技能[一二三123]|必杀技|释放技能|必杀|自动战斗|开始回合|结束回合|选择技能|确定技能)$")
_OK = re.compile(r"^(?:确认|确定|ok|是)$", re.I)
_BACK = re.compile(r"^(?:取消|关闭|返回|否)$")
# Generic material/icon inventories, accelerating completion, premium value, sales
# and item exchange without a known price are deliberately not inferred as free.
_DANGEROUS = re.compile(
    r"充值|付款|付费|支付|购买|十连|抽卡|抽取|兑换|钻石|回珠|廻珠|廻玉|回玉|付費|課金|"
    r"扭蛋|角色召唤|卡池|补充(?:ap|体力)|恢复(?:ap|体力)|补充体力|"
    r"加速|立即完成|分解|出售|删除|重置|消耗券|扫荡券|领取|派遣|扫荡|"
    r"密码|账号|账号绑定|验证码|登录|银行卡|授权|同意条款",
    re.I,
)
_RESULT_BATTLE = re.compile(r"^(?:战斗开始|第\d+回合|回合\d+|战斗胜利|挑战成功)$")
_RESULT_UPGRADE = re.compile(r"^(?:强化成功|强化完成|升级成功|升级完成|等级提升成功|技能升级成功|升阶成功)$")
_COST_ANY = re.compile(r"(?:消耗|需要|所需|花费|扣除|使用道具|价格|总计)")


def norm(value):
    value=unicodedata.normalize("NFKC",value).lower()
    value=value.translate(str.maketrans("強級幣經驗書燈材寶體戰鬥隊編認確選擇技釋發關還於領獎購買儲錢費", "强级币经验书灯材宝体战斗队编认确选择技释发关还于领奖购买储钱费"))
    return re.sub(r"[\s,，。]", "", value)


@dataclass(frozen=True)
class Charge:
    resource: str
    amount: int
    before: int
    kind: str


@dataclass(frozen=True)
class TargetProof:
    x: int
    y: int
    kind: str
    charge: Charge | None = None

    def hit(self, pt):
        return abs(self.x-pt[0])<=36 and abs(self.y-pt[1])<=23


@dataclass(frozen=True)
class Evidence:
    targets: tuple = ()
    balances: tuple = ()
    results: frozenset = frozenset()
    # Approved ordinary modal: all other points stay blocked, including generic OK.
    modal: bool = False
    release: bool = False
    restricted: tuple = ()
    cost_screen: bool = False
    charge_kind: str | None = None
    confirm_points: tuple = ()


class TurboPolicy:
    def __init__(self, materials=False, ap=False):
        self.materials=bool(materials)
        self.ap=bool(ap)

    def inspect(self, lines, page, hard=None):
        rows=[(norm(t),int(x),int(y)) for t,x,y,c in lines
              if c>=.90 and 38<y<550 and 17<x<942 and
              not footer_label(t,x,y,c)]
        vals=[t for t,x,y in rows]
        balance_hits={}
        for t in vals:
            b=_BAL.fullmatch(t)
            if b:
                balance_hits.setdefault(b["n"],set()).add(int(b["a"]))
        balances={name:next(iter(q)) for name,q in balance_hits.items() if len(q)==1}
        results=frozenset(t for t in vals if _RESULT_BATTLE.fullmatch(t) or _RESULT_UPGRADE.fullmatch(t))
        blocked=any(
            AUTH.search(t) or BUY_ACTION.search(t) or MONEY.search(t)
            or (_DANGEROUS.search(t) and
                (190<x<790 and 110<y<495 or PREMIUM_TITLE.fullmatch(t) and y<150))
            for t,x,y in rows
        )
        restricted=tuple(TargetProof(x,y,"upgrade" if _UPGRADE.fullmatch(t) else "battle") for t,x,y in rows
                         if _UPGRADE.fullmatch(t) or _BATTLE.fullmatch(t))
        evidence=Evidence(balances=tuple(sorted(balances.items())),results=results,restricted=restricted)
        if blocked or hard in ("payment","account","download","blocked") or page in ("商店浏览","扫荡确认"):
            return evidence

        battle=any(_BATTLE_TITLE.search(t) and y<215 for t,x,y in rows)
        upgrade=any(_UPGRADE_TITLE.search(t) for t,x,y in rows if y<215)
        team=any(_TEAM_TITLE.fullmatch(t) and y<215 for t,x,y in rows)
        combat=any(_RESULT_BATTLE.fullmatch(t) for t in vals)
        # A popup is identified by visible controls, independently of model intent.
        confirms=[(x,y) for t,x,y in rows if _OK.fullmatch(t) and y>268]
        backs=[(x,y) for t,x,y in rows if _BACK.fullmatch(t) and y>268]
        modal=bool(confirms and backs)
        cost_rows=[]
        unparsed=False
        for t in vals:
            c=_COST.fullmatch(t)
            if c:
                cost_rows.append((c["n"] or c["m"],int(c["a"] or c["b"])))
            elif _NO_COST.fullmatch(t):
                cost_rows.append(("ap",0))
            elif _COST_ANY.search(t):
                unparsed=True
        # More than one cost line is ambiguous even when the first happens to be ordinary.
        cost=cost_rows[0] if len(cost_rows)==1 and not unparsed else None
        seen_cost=bool(cost_rows) or unparsed
        charge=None
        charge_kind=None
        permitted_cost=False
        if cost and battle!=upgrade:
            name,amount=cost
            if amount>0 and name in _AP and battle:
                charge_kind="ap"
            elif amount>0 and name in _MATERIAL and upgrade:
                charge_kind="materials"
            if name in _AP and battle:
                if amount==0:
                    permitted_cost=True
                elif self.ap and name in balances and 0<amount<=balances[name]:
                    permitted_cost=True
                    charge=Charge(name,amount,balances[name],"battle")
            elif self.materials and upgrade and name in _MATERIAL and name in balances and 0<amount<=balances[name]:
                permitted_cost=True
                charge=Charge(name,amount,balances[name],"upgrade")
        targets=[]
        if not hard and not modal:
            for t,x,y in rows:
                if (
                    (_TEAM.fullmatch(t) and not seen_cost)
                    or t in ("编成","编队","队伍编成","编辑队伍","编辑编成","更换角色","更换队员")
                    or (_COMBAT.fullmatch(t) and combat and not seen_cost)
                ):
                    targets.append(TargetProof(x,y,"free"))
                elif not (battle and upgrade) and ((_BATTLE.fullmatch(t) and battle) or (_UPGRADE.fullmatch(t) and upgrade)):
                    if permitted_cost:
                        targets.append(TargetProof(x,y,"charge" if charge else "free",charge))
        elif hard in ("resource","confirm") or modal:
            # If context and specific known action positively identify an ordinary
            # modal, lift resource/confirm only for its exact control and cancel.
            action=(
                (permitted_cost and (upgrade or battle))
                or team and not seen_cost and any(
                    t in ("保存编成","保存队伍","完成编成","确定编成","确认编成")
                    for t,x,y in rows
                )
            )
            if action and modal and len(confirms)==1 and len(backs)==1:
                x,y=confirms[0]
                targets.append(TargetProof(x,y,"charge" if charge else "free",charge))
                x,y=backs[0]
                targets.append(TargetProof(x,y,"back"))
                return Evidence(tuple(targets),evidence.balances,results,True,True,restricted,seen_cost,charge_kind,tuple(confirms))
        if (battle or upgrade) and seen_cost and not modal:
            targets.extend(TargetProof(x,y,"back") for t,x,y in rows if _BACK.fullmatch(t))
        return Evidence(tuple(targets),evidence.balances,results,modal,False,restricted,
                        bool((battle or upgrade) and seen_cost),charge_kind,tuple(confirms))

    def reason_for_block(self, scene, raw, pt):
        if not self.requires_proof(scene,raw,pt):
            return None
        evidence=getattr(scene,"turbo_evidence",None)
        kind=evidence.charge_kind if evidence else None
        if kind=="ap" and not self.ap:
            return "ap-not-authorized"
        if kind=="materials" and not self.materials:
            return "materials-not-authorized"
        if kind is not None:
            return "resource-amount-or-balance-unverified"
        return "ordinary-effect-unverified"

    def proof(self, scene, raw, pt):
        ev=getattr(scene,"turbo_evidence",None)
        if ev is None:
            return None
        matches=[p for p in ev.targets if p.hit(pt)]
        if len(matches)!=1:
            return None
        result=matches[0]
        if raw.get("intent")=="back" and result.kind!="back":
            return None
        if result.kind=="back" and raw.get("intent")!="back":
            return None
        return result

    def charge_for(self, scene, raw, pt):
        if scene.page=="扫荡确认" and self.ap:
            target=scene.controls.get("A")
            ap,cost=getattr(scene,"ap",None),getattr(scene,"cost",None)
            if target is not None and type(ap) is int and type(cost) is int and 0<cost<=ap and (
                abs(pt[0]-target.xy[0])<=36 and abs(pt[1]-target.xy[1])<=23
            ):
                return Charge("ap",cost,ap,"sweep")
        proof=self.proof(scene,raw,pt)
        return proof.charge if proof else None

    def requires_proof(self, scene, raw, pt):
        ev=getattr(scene,"turbo_evidence",None)
        if ev is None:
            return False
        at_confirm=any(abs(pt[0]-x)<=36 and abs(pt[1]-y)<=23 for x,y in ev.confirm_points)
        at_charge=any(p.hit(pt) and p.charge is not None for p in ev.targets)
        if raw.get("intent")=="back":
            return at_charge or (at_confirm and ev.cost_screen)
        return bool((ev.release or ev.cost_screen) and
                    (at_confirm or any(p.hit(pt) for p in ev.restricted)
                     or ev.modal and _OK.fullmatch(norm(raw.get("label","")))))

    def committed_kind(self, scene, raw, pt):
        # A model may operate a normal battle or upgrade without a named OCR
        # target. Track explicit commitments afterward, without a click pre-review.
        label=re.sub(r"^(?:点击|按下|按|点)","",norm(raw.get("label","")))
        if raw.get("intent")!="play":
            return None
        if _BATTLE.fullmatch(label) or re.search(r"start(?:battle|challenge)",label):
            return "battle"
        if _UPGRADE.fullmatch(label) or re.search(r"confirmupgrade|applyupgrade|levelup",label):
            return "upgrade"
        ev=getattr(scene,"turbo_evidence",None)
        for target in ev.restricted if ev else ():
            if target.hit(pt):
                return target.kind if target.kind in ("battle","upgrade") else None
        return "ordinary" if raw.get("effect")=="ordinary-resource" else None

    def receipt_verified(self, before, after, charge):
        if not isinstance(charge,Charge) and charge not in ("battle","upgrade","ordinary"):
            return False
        kind=charge.kind if isinstance(charge,Charge) else charge
        if kind=="sweep":
            return before.page=="扫荡确认" and after.page=="扫荡结算"
        if kind=="ordinary" and before.page!=after.page and after.page in (
            "领取道具","获得隐藏称号","信息回执","扫荡结算","派遣已开始"
        ):
            return True
        old=getattr(before,"turbo_evidence",None)
        new=getattr(after,"turbo_evidence",None)
        if not old or not new:
            return False
        # A newly visible explicit result of the same action or an exact
        # named-balance decrement is stronger than a moving background.
        if old.results!=new.results:
            gained=new.results-old.results
            matcher=_RESULT_BATTLE if kind=="battle" else _RESULT_UPGRADE
            if any(matcher.fullmatch(t) or kind=="ordinary" and _RESULT_BATTLE.fullmatch(t) for t in gained):
                return True
        return isinstance(charge,Charge) and dict(old.balances).get(charge.resource)==charge.before and dict(new.balances).get(charge.resource)==charge.before-charge.amount
