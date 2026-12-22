"""Offline Turbo policy tests; no input or inference."""
from types import SimpleNamespace
from unittest.mock import patch
from model_scope import DirectReader, protect_position, scope, BLOCKED, UNKNOWN
from scene import Scene, np
from turbo import TurboPolicy, Charge

im=np.zeros((573,960,3),np.uint8)

def rows(*items):
    return [(t,x,y,.99) for t,x,y in items]

def scene(policy, texts, page=UNKNOWN, inherited=None):
    # Exercise the actual DirectReader handoff without OCR/model/game input.
    raw=Scene(im,page,risk_code=inherited)
    rd=DirectReader.__new__(DirectReader)
    rd.ocr=None
    rd.turbo=policy
    with patch("model_scope.Screen",return_value=SimpleNamespace(lines=texts)),patch("model_scope.daily_view",return_value=raw):
        return rd.see(im)

def raw(label="普通点击",intent="navigate"):
    return {"label":label,"intent":intent}

def result(policy,s,pt,label="普通点击",intent="navigate"):
    return protect_position(s,raw(label,intent),pt,turbo=policy)

if __name__=="__main__":
    p=TurboPolicy()
    open_ui=scene(p,rows(("更换角色",500,390),("保存编成",600,460),("角色编成",450,80)))
    assert result(p,open_ui,(500,390)) is None
    assert result(p,open_ui,(600,460),"保存编成","play") is None
    fight=scene(p,rows(("第2回合",500,80),("普通攻击",450,450),("必杀技",670,450)))
    assert result(p,fight,(450,450),"普通攻击","play") is None
    assert result(p,fight,(670,450),"必杀技","play") is None
    assert result(p,fight,(70,55))=="outside"
    paid=rows(("强化确认",480,120),("消耗金币100",480,240),("持有金币500",480,265),("取消",345,425),("确定",600,425))
    protected=scene(p,paid,BLOCKED,"resource")
    assert result(p,protected,(600,425),"确定",intent="play")=="resource"
    p=TurboPolicy(materials=True)
    s=scene(p,paid,BLOCKED,"resource")
    assert s.page!=BLOCKED and result(p,s,(600,425),"确定","play") is None
    assert result(p,s,(600,425),"查看说明","read") is None
    assert p.charge_for(s,raw("查看说明","read"),(600,425)) is not None
    assert result(p,s,(600,425),"返回","back")=="resource"
    assert result(p,s,(550,425),"确定","play")=="resource"
    assert result(p,s,(345,425),"取消","back") is None
    charge=p.charge_for(s,raw("确定","play"),(600,425))
    assert charge==Charge("金币",100,500,"upgrade")
    assert not p.receipt_verified(s,s,charge)
    receipt=scene(p,rows(("强化成功",450,160),("持有金币400",450,250)))
    assert p.receipt_verified(s,receipt,charge)
    changed_balance=scene(p,rows(("持有金币400",500,180)))
    assert p.receipt_verified(s,changed_balance,charge)
    wrong=scene(p,rows(("持有金币399",500,180),("战斗胜利",500,280)))
    assert not p.receipt_verified(s,wrong,charge)
    premium=scene(p,paid+rows(("消耗廻珠1",490,300)),BLOCKED,"payment")
    assert premium.page==BLOCKED and result(p,premium,(600,425),"确定","play")=="payment"
    inherited=scene(p,paid,BLOCKED,"payment")
    assert inherited.page!=BLOCKED  # Old generic category is not independent evidence.
    account=scene(p,paid+rows(("请输入账号",490,300)),BLOCKED,"account")
    assert account.page==BLOCKED and result(p,account,(600,425),"确定","play")=="account"
    ambiguous=scene(p,paid+rows(("消耗经验书2",490,300)),BLOCKED,"resource")
    assert result(p,ambiguous,(600,425),"确定","navigate")=="resource"
    hidden=scene(p,rows(("角色强化",400,85),("强化",700,430),("需要魔法币5",500,245)))
    assert result(p,hidden,(700,430),"查看","play")=="resource"
    ap=rows(("挑战准备",480,120),("消耗AP10",480,240),("持有AP32",480,265),("开始挑战",650,435),("编辑队伍",430,435))
    assert result(p,scene(p,ap),(430,435),"编辑队伍") is None
    assert result(p,scene(p,ap),(650,435),"挑战","play")=="resource"
    pn=TurboPolicy(ap=True)
    a=scene(pn,ap)
    assert result(pn,a,(650,435),"挑战","play") is None
    assert pn.charge_for(a,raw("挑战","play"),(650,435))==Charge("ap",10,32,"battle")
    assert pn.receipt_verified(a,scene(pn,rows(("第1回合",480,120))),pn.charge_for(a,raw("挑战","play"),(650,435)))
    zero=rows(("挑战准备",480,120),("消耗AP0",480,240),("开始挑战",650,435))
    assert result(p,scene(p,zero),(650,435),"挑战","play") is None
    unknown=scene(p,rows(("关卡详情",480,90),("挑战",700,430)))
    assert result(p,unknown,(700,430),"打开","play") is None
    benign=rows(("商城",480,120),("弹窗内容",460,195),("取消",345,425),("OK",600,425),("扭蛋",630,523))
    default=scene(TurboPolicy(materials=True,ap=True),benign,BLOCKED,"payment")
    assert default.page!=BLOCKED and result(p,default,(600,425),"OK") is None
    assert result(p,default,(630,523),"扭蛋") is None
    assert protect_position(default,{"label":"OK","intent":"play","effect":"unknown-charge"},(600,425),turbo=p)=="resource"
    assert protect_position(default,{"label":"OK","intent":"play","effect":"payment"},(600,425),turbo=p)=="payment"
    login=scene(p,rows(("请输入验证码",460,198),("登录",555,428)))
    assert login.page==BLOCKED and login.risk_code=="account"
    cart=scene(p,rows(("支付金额",480,190),("¥ 10",476,222),("确认",632,430)))
    assert cart.page==BLOCKED and cart.risk_code=="payment"
    base=Scene(im,UNKNOWN)
    assert protect_position(base,raw("挑战"),(700,430))=="resource"
    assert protect_position(base,raw(),(330,420)) is None
    print("PASS: Turbo ordinary play, exact opted resources, AP, no ambiguous/paid/account charge, receipt proof, baseline unaffected")
