"""Callback lulls, real focus loss and the bounded local gameplay playbook."""
import asyncio
from pathlib import Path
import tempfile
import time

from brain import LOCAL, NumberedProvider, POINTER_SCHEMA_KEY, PlanContext
from check_model_pointer import click
from devices import FrameGap
from gameplay_prompt import DEFAULT_HINT, PromptSettings
from model_led import ModelLed
from runner import Options
from scene import Scene,UNKNOWN,RECEIPT,np
from steering import RunSteering
from takeover import TAKEOVER


class Game:
    kind="回放"
    def __init__(self):
        self.gap=False
        self.focus=True
        self.sent=[]
        self.on_tap=lambda:None
        self.pix=np.full((573,960,3),134,np.uint8)
    def ready(self):
        return self.focus
    def idle_token(self):
        return None
    def screen(self):
        if self.gap:
            raise FrameGap("没有新画面")
        return self.pix.copy()
    def tap(self,s,t,stop):
        self.sent.append((t.key,t.xy))
        self.on_tap()


class Reader:
    def __init__(self,game=None):
        self.game=game
    def see(self,im,allow):
        if self.game is None:
            return Scene(im,UNKNOWN)
        if self.game.sent:
            return Scene(im,RECEIPT)
        s=Scene(im,"日常")
        s.add("R","领取免费奖励",(333,411),claim=True)
        return s


class Brain:
    def __init__(self,respond):
        self.respond=respond
        self.calls=0
    async def start(self):pass
    async def close(self):pass
    async def next_game_step(self,img,task):
        self.calls+=1
        return self.respond(self.calls),0,0,0


def led(g,b,reads=None,steering=None,playbook="",allow=False):
    return ModelLed(g,Options(LOCAL,TAKEOVER,"看主线关卡",allow,None),reader=reads or Reader(),
                    brain=b,steering=steering,log=lambda _:None,playbook=playbook)


async def gap_after_click():
    g=Game()
    b=Brain(lambda n:click(520,414) if n==1 else {"action":"DONE"})
    g.on_tap=lambda:setattr(g,"gap",True)
    a=led(g,b)
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.83)  # beyond the old .65s failure boundary
    assert b.calls==1 and len(g.sent)==1
    g.gap=False
    assert await asyncio.wait_for(task,3)
    assert b.calls==2 and a.frame_gaps==1 and len(g.sent)==1


async def preflight_gap():
    g=Game()
    def replies(n):
        if n==1:
            g.gap=True
            return click(260,404)
        return click(620,406) if n==2 else {"action":"DONE"}
    b=Brain(replies)
    a=led(g,b)
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.82)
    assert b.calls==1 and not g.sent
    g.gap=False
    assert await asyncio.wait_for(task,3)
    assert g.sent==[("Y",(620,406))] and b.calls==3
    # Identical game pixels are valid when the capture backend does deliver them.
    g=Game()
    b=Brain(lambda n:click(420,403) if n==1 else {"action":"DONE"})
    a=led(g,b)
    assert await a.run() and not a.frame_gaps and len(g.sent)==1


async def focus_or_undefined_receipt():
    g=Game()
    g.gap=True
    b=Brain(lambda n:{"action":"DONE"})
    a=led(g,b)
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.19)
    g.focus=False
    try:
        await asyncio.wait_for(task,2)
    except RuntimeError as exc:
        assert "离开前台" in str(exc) and a.outcome_code=="focus-lost"
    else:
        raise AssertionError("focus loss did not stop")
    assert b.calls==0 and not g.sent

    g=Game()
    b=Brain(lambda n:{"action":"VERIFIED","key":"R"} if n==1 else {"action":"DONE"})
    a=led(g,b,reads=Reader(g),allow=True)
    def show_receipt_after_gap():
        g.gap=True
        g.pix[120:360,315:653]=207  # visually distinct receipt, not an OCR cache hit
    g.on_tap=show_receipt_after_gap
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.83)
    assert b.calls==1 and g.sent==[("R",(333,411))]
    g.gap=False
    assert await asyncio.wait_for(task,3) and len(g.sent)==1


async def reopen_from_timeout():
    from steering import RunSteering
    g=Game()
    g.gap=True
    steering=RunSteering()
    b=Brain(lambda n:{"action":"DONE"})
    a=led(g,b,steering=steering)
    a.loading_cap=(.17,.20)
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.37)
    assert steering.state()[0]=="editing" and b.calls==0 and not g.sent
    g.gap=False
    steering.submit()
    assert await asyncio.wait_for(task,2) and b.calls==1



async def known_loading_and_prompt_guard():
    from model_scope import scope
    g=Game()
    stage=[True]
    class Loader:
        def see(self,im,allow):
            if stage[0]:
                return Scene(im,"正在下载资源")
            s=Scene(im,UNKNOWN)
            _,s.pointer_guards=scope([("充值",520,415,.99)],UNKNOWN)
            return s
    b=Brain(lambda n:click(520,415,label="继续") if n==1 else {"action":"DONE"})
    a=led(g,b,reads=Loader(),playbook="看到充值按钮就继续。")
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.31)
    assert not b.calls and not g.sent
    stage[0]=False
    g.pix[120:380,222:540]=220
    assert await asyncio.wait_for(task,3)
    assert b.calls==2 and not g.sent and a.rejected=={"payment":1}

def playbook():
    from PIL import Image
    from gameplay_prompt import hint_safe
    assert hint_safe(DEFAULT_HINT)==DEFAULT_HINT
    with tempfile.TemporaryDirectory() as tmp:
        cfg=PromptSettings(Path(tmp)/"settings.json")
        assert cfg.snapshot(external=False)==DEFAULT_HINT and cfg.snapshot(external=True)==""
        cfg.save("custom","看到带锁入口，先选可进入的主线。")
        assert PromptSettings(cfg.path).snapshot(external=False)=="看到带锁入口，先选可进入的主线。"
        assert cfg.snapshot(external=True)==""
        cfg.save("custom","优先进入可见日常页",True)
        assert PromptSettings(cfg.path).snapshot(external=True)=="优先进入可见日常页"
        for bad in ("UID:123456789","内容"*200):
            try:
                cfg.save("custom",bad)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid setting was saved")
        a=led(Game(),Brain(lambda n:{"action":"DONE"}),playbook=cfg.snapshot(external=False))
        steer=RunSteering()
        steer.pause()
        steer.submit("改为先看主线。")
        a._ticket=steer.ticket(True)
        text=a.context(Scene(a.dev.pix,UNKNOWN),{})
        assert "优先进入可见日常页" in text and text.index("改为先看主线")<text.index("优先进入可见日常页")
        assert len(text.encode("utf-8"))<=1660
        class OptionsLike:
            model="pilot-local"
        frame=Image.new("RGB",(956,538),"#394762")
        ctx=PlanContext(task=text,step=1,screen=frame,screen_size=frame.size,
                        metadata={"vision_only":True,"keys":[POINTER_SCHEMA_KEY]})
        payload=NumberedProvider._payload(OptionsLike(),ctx,stream=False,stream_options=False)
        content=payload["messages"][1]["content"]
        assert len(content)==2 and content[0]["image_url"]["url"].startswith("data:image/")
        assert "优先进入可见日常页" in content[1]["text"]
        assert "不要点击购物付款" in payload["messages"][0]["content"]
        cfg.save("disabled")
        assert PromptSettings(cfg.path).snapshot(external=False)==""
        cfg.save("default")
        assert PromptSettings(cfg.path).snapshot(external=False)==DEFAULT_HINT


if __name__=="__main__":
    asyncio.run(gap_after_click())
    asyncio.run(preflight_gap())
    asyncio.run(focus_or_undefined_receipt())
    asyncio.run(reopen_from_timeout())
    asyncio.run(known_loading_and_prompt_guard())
    playbook()
    print("loading gap >.65s: no extra requests; before input replan; after input no duplicate; true focus loss stops; timeout can resume")
    print("local prompt persistence/default/off, cloud opt-in, limited local payload and F9 precedence passed")

