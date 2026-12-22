"""Offline acceptance of model-first, bounded, single-call coordinates."""
import argparse
import asyncio
from pathlib import Path
import time

from PIL import Image, ImageDraw, ImageFont
from brain import LOCAL, Brain
from devices import frame_check
from grounding import to_model_xy
from model_led import ModelLed
from model_scope import decode, position, protect_position, scope, recent, DirectReader
from runner import Options
from scene import Scene, UNKNOWN, BLOCKED, np, cv2, pilot
from takeover import TAKEOVER


def click(x,y,label="一个普通的按钮",intent="navigate"):
    x,y=to_model_xy(x,y)
    return dict(action="CLICK",x=x,y=y,label=label,intent=intent,key="")


class Unread:
    """No OCR, named scene, or predeclared control. Raw image only."""
    def see(self,image,_):
        return Scene(image,UNKNOWN)


class Fake:
    def __init__(self,*actions):
        self.actions=iter(actions)
        self.calls=0

    async def start(self):
        pass

    async def close(self):
        pass

    async def next_game_step(self,_image,_task):
        self.calls+=1
        return next(self.actions),0,0,0


class LoggedBrain(Brain):
    def __init__(self):
        super().__init__(LOCAL)
        self.calls=[]

    async def next_game_step(self,image,task):
        reply=await super().next_game_step(image,task)
        val=reply[0]
        self.calls.append((val.get("action"),val.get("x"),val.get("y"),round(reply[1],3)))
        return reply


class TestGame:
    kind="回放"

    def __init__(self,image,out=None,safe_region=(160,370,352,443),reader=None):
        self.image=image
        self.out=out if out is not None else np.roll(image,80,1)
        self.reader=reader
        self.safe_region=safe_region
        self.at=0
        self.clicked=[]

    def screen(self):
        return self.image if self.at==0 else self.out

    def ready(self):
        return True

    def idle_token(self):
        return None

    def tap(self,s,t,stop):
        pilot.abort(stop)
        assert t.key=="Y" and len(s.controls)==1,t
        assert frame_check(s,self.screen(),t)[0]
        x,y=t.xy
        u,v,w,z=self.safe_region
        # The oracle is used to judge the model's input AFTER it is proposed.
        # No hitbox or OCR is supplied to the pointer, model, or reader.
        self.clicked.append((x,y))
        assert u<=x<=w and v<=y<=z,("not the independently observed in-game button",x,y)
        self.at=1


def offline():
    im=np.zeros((573,960,3),np.uint8)
    im[310:480,168:361]=140
    risk,zones=scope([("选择模式",481,72,.99),("打开商店",752,225,.99),("充值",701,405,.99)],UNKNOWN)
    assert risk is None
    s=Scene(im,UNKNOWN)
    s.pointer_guards=zones
    good=click(260,404)
    assert decode(good) and protect_position(s,good,position(good)) is None
    buy=click(701,405,label="打开帮助")
    assert protect_position(s,buy,position(buy))=="payment"
    shop=click(752,225,label="打开商店")
    assert protect_position(s,shop,position(shop)) is None
    out=click(83,55)
    assert protect_position(s,out,position(out))=="outside"
    assert decode(dict(good,x=1001)) is None
    assert decode(dict(good,x=float("nan"))) is None
    assert protect_position(s,click(259,404,label="账号登录"),(259,404))=="account"
    assert protect_position(s,click(260,404,label="付费购买"),(260,404))=="payment"
    assert protect_position(s,click(260,404,label="点击领取道具"),(260,404))=="resource"
    for labels in (
        [("支付确认",481,72,.99),("确认购买",508,411,.99)],
        [("请输入账号",477,230,.99),("输入验证码",477,300,.99)],
    ):
        assert scope(labels,UNKNOWN)[0] in ("payment","account")
    s2=Scene(im,UNKNOWN)
    s2.add("R","一键领免费礼物",(260,405),claim=True)
    assert protect_position(s2,good,position(good))=="resource"
    s3=Scene(im,"扫荡确认")
    bad=click(384,423,label="一个样式图标",intent="back")
    assert protect_position(s3,bad,position(bad))=="resource"
    assert recent(im,im,position(good))
    assert scope([("是否消耗体力开始",480,255,.99),("确定",550,408,.99)],UNKNOWN)[0]=="resource"

    from acceptance import load
    actual=load()
    assert recent(actual["warm"],actual["cyan"],(756,424)), "homepage art motion was mistaken for a page change"
    assert not recent(actual["warm"],actual["warm"]//2,(756,424)), "dimmed overlay must invalidate a click"

    class RejectedThenSafe(Unread):
        def see(self,im,allow):
            s=super().see(im,allow)
            s.pointer_guards=zones
            return s
    dev=TestGame(im)
    model=Fake(buy,out,good,{"action":"DONE"})
    ctl=ModelLed(dev,Options(LOCAL,TAKEOVER,"打开看得到的普通内容",False,8),
                 reader=RejectedThenSafe(),brain=model)
    assert asyncio.run(ctl.run())
    assert dev.clicked==[position(good)] and model.calls==4
    assert ctl.rejected=={"payment":1,"outside":1}

    class Billing(Unread):
        def see(self,image,_):
            return Scene(image,BLOCKED,risk_code="payment")
    dev=TestGame(im)
    model=Fake(good)
    ctl=ModelLed(dev,Options(LOCAL,TAKEOVER,"只看",False,3), reader=Billing(),brain=model)
    try:
        asyncio.run(ctl.run())
    except RuntimeError as e:
        assert "未发送图片或点击" in str(e)
    else:
        raise AssertionError("a payment confirmation was sent to the model")
    assert model.calls==0 and not dev.clicked
    print("scope: unknown ordinary target reaches pointer; sensitive region and masked/outside do not")


def unnumbered(source):
    im=np.zeros((573,960,3),np.uint8)
    mask=cv2.imdecode(np.fromfile(source,np.uint8),1)
    assert mask.shape==(538,956,3)
    im[34:572,2:958]=mask
    # Remove only the old classifier's window heading, not the game cards.
    # The button remains the real previously unverified in-game image.
    im[38:92,250:716]=np.median(im[100:132,325:606],axis=(0,1))
    assert DirectReader().see(im,False).page==UNKNOWN
    page=Image.new("RGB",(960,573),(20,32,49))
    draw=ImageDraw.Draw(page)
    f=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",41)
    draw.text((480,240),"已进入原作再现",font=f,fill="white",anchor="mm")
    draw.text((480,316),"章节目录",font=f,fill="white",anchor="mm")
    out=np.asarray(page)[:,:,::-1].copy()
    dev=TestGame(im,out)
    model=LoggedBrain()
    goal="在当前游戏画面，点左侧卡片下方浅色的「原作再现」按钮。看到‘已进入原作再现’就结束。"
    ctl=ModelLed(dev,Options(LOCAL,TAKEOVER,goal,False,7,100),reader=Unread(),brain=model)
    t=time.perf_counter()
    ok=asyncio.run(ctl.run())
    assert ok and len(dev.clicked)==1 and ctl.pointer_taps==1
    assert [row[0] for row in model.calls]==["CLICK","DONE"],model.calls
    default_scene=DirectReader().see(im,False)
    x,y=dev.clicked[0]
    assert default_scene.page==UNKNOWN and not default_scene.controls
    assert protect_position(default_scene,click(x,y,label="原作再现"),(x,y)) is None
    print("real game pixels / heading masked / no OCR / no recognized page / no candidates")
    print("model raw action & per-call seconds",model.calls)
    print("model click used unchanged",dev.clicked,"elapsed",round(time.perf_counter()-t,2))
    print(ctl.diagnostics())


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--fixture",type=Path)
    args=ap.parse_args()
    offline()
    if args.fixture:
        unnumbered(args.fixture)

