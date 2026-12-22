"""Pure Turbo smoke/replay: game-frame mocks and zero remote traffic."""
import asyncio
import importlib.util
from pathlib import Path
import re
import tkinter as tk

from brain import CLICKONLY_SCHEMA_KEY,LOCAL,schema
from check_loading_prompt import Game
from check_model_pointer import click
from scene import Scene,UNKNOWN
from steering import RunSteering
from takeover import TURBO
from turbo import TurboPolicy
from turbo_led import TurboLed,definite_sensitive
from runner import Options


def raw(x=530,y=413,effect="ordinary",reply=""):
    r=click(x,y,label="OK")
    r.update(effect=effect,reply=reply)
    return r


class FakeGame(Game):
    def screen(self):
        v=super().screen()
        v[75:130,80:870]=31+(len(self.sent)*35)%223  # animation not input evidence
        return Scene(v,UNKNOWN)


class FakeBrain:
    clickonly=False
    def __init__(self,plan):
        self.plan=plan
        self.calls=0
    async def start(self):pass
    async def close(self):pass
    async def next_game_step(self,image,prompt):
        self.calls+=1
        a=self.plan(self.calls,prompt)
        if asyncio.iscoroutine(a):a=await a
        if isinstance(a,Exception):raise a
        return a,0,0,0


def make(d,b,steering=None,message=None):
    unit=TurboLed(d,Options(LOCAL,TURBO,"模拟继续主线",True,None),reader=object(),brain=b,
                  turbo=TurboPolicy(materials=True,ap=True),steering=steering,message=message,
                  log=lambda _:None)
    sleeping=unit._sleep
    unit._sleep=lambda secs:sleeping(min(secs,.02))
    return unit


async def no_caps_or_content_gates():
    g=FakeGame()
    def plan(n,_):
        if n<12:return {"action":"WAIT"}
        if n<19:return {"action":"imperfect"}
        if n<55:return raw()  # same exact coordinates and only image animation
        return {"action":"DONE"}
    b=FakeBrain(plan)
    a=make(g,b)
    assert await asyncio.wait_for(a.run(),8)
    assert a.taps==36 and b.calls==55 and a.outcome_code=="goal-complete"
    assert a.wait_counts["model-wait"]==11 and a.wait_counts["retry"]==7 and not a.rejected


async def f9_focus_reply_and_backoff():
    g=FakeGame()
    arrived=asyncio.Event()
    note=asyncio.Event()
    s=RunSteering()
    log=[]
    async def first(n,prompt):
        if n==1:
            arrived.set()
            await asyncio.sleep(.24)
            return raw(reply="旧回复不能送")
        if n==2:
            assert "继续下一页" in prompt
            return TimeoutError()
        if n==3:
            return {"action":"WAIT_INPUT","reply":"已看到剧情，我应该接着做什么？"}
        if n==4:
            assert "打开关卡" in prompt
            return raw(reply="看到了关卡入口。")
        return {"action":"DONE"}

    def msg(kind,epoch,text):
        log.append((kind,epoch,text))
        if kind=="model" and "我应该" in text:note.set()
    b=FakeBrain(first)
    a=make(g,b,s,msg)
    task=asyncio.create_task(a.run())
    await asyncio.wait_for(arrived.wait(),2)
    s.pause()
    assert s.submit("继续下一页") is not None
    g.focus=False
    await asyncio.sleep(.35)
    assert not g.sent and b.calls==1
    g.focus=True
    await asyncio.wait_for(note.wait(),3)
    assert s.state()[0]=="editing" and not g.sent
    s.submit("打开关卡")
    assert await asyncio.wait_for(task,3)
    assert len(g.sent)==1 and a.discarded_decisions==1
    assert set(t for k,_,t in log if k=="model")=={"已看到剧情，我应该接着做什么？","看到了关卡入口。"}
    assert a.wait_counts["retry"]==1


async def critical_scope_and_pending():
    g=FakeGame()
    def seq(n,prompt):
        if n==1:return raw(effect="payment")
        if n==2:return raw(effect="account")
        if n==3:return raw(effect="unknown-charge")
        if n==4:return raw(effect="ordinary-resource")
        if n==5:
            assert "资源动作" in prompt
            return raw()  # unresolved same point: not re-sent
        if n==6:return raw(720,414) # different ordinary action, no global veto
        if n==7:
            r=raw(720,414);r["receipt"]="confirmed";return r
        return {"action":"DONE"}
    a=make(g,FakeBrain(seq))
    assert await asyncio.wait_for(a.run(),4)
    assert a.taps==3 and a.rejected["previous-receipt"]==1 and a.receipt_tally["model-confirmed"]==1
    assert a.outcome_code=="goal-complete"
    assert definite_sensitive([("普通确认",480,260,.99),("OK",605,440,.99),("商店",420,115,.97)]) is None
    assert definite_sensitive([("请输入验证码",480,260,.99)])=="account"
    assert definite_sensitive([("立即支付",585,428,.99),("实付金额",470,199,.99)])=="payment"


async def stop_without_focus():
    g=FakeGame();g.focus=False
    b=FakeBrain(lambda *_:{"action":"WAIT"})
    a=make(g,b)
    task=asyncio.create_task(a.run())
    await asyncio.sleep(.20)
    assert not b.calls
    a.stop.set()
    assert await asyncio.wait_for(task,1) is False and a.outcome_code=="user-stop"



def native_preflight_without_visual_gate():
    from types import SimpleNamespace
    from unittest.mock import patch
    import threading
    import devices
    points=[]
    cursor=[(550,410)]
    overlay=[False]
    stop=threading.Event()
    fake_hwnd=9
    gui=SimpleNamespace(
        GetCursorPos=lambda:cursor[0],WindowFromPoint=lambda pt:999 if overlay[0] else fake_hwnd,
        GetClientRect=lambda h:(0,0,960,538),ClientToScreen=lambda h,_:(100,100),
    )
    win=SimpleNamespace(GetAsyncKeyState=lambda key:0,SetCursorPos=lambda xy:cursor.__setitem__(0,xy),
                        mouse_event=lambda kind,*_:points.append(kind))
    fake=SimpleNamespace(gui=gui,win32api=win,find=lambda:fake_hwnd,dpi=lambda:None,abort=lambda _:None)
    dev=devices.PC.__new__(devices.PC)
    dev.rect=(0,0,960,538);dev.origin=(100,100)
    dev.input_checkpoint=None;dev.input_commit=None
    dev.cam=SimpleNamespace(h=fake_hwnd)
    captured=[]
    dev.vision_history=SimpleNamespace(clicked=lambda stamp:captured.append((stamp,list(points))))
    dev.ready=lambda:True
    im=Game().pix
    s=Scene(im,UNKNOWN);s.turbo_direct=True
    s.add("Y","普通点击",(551,431))
    with patch.object(devices,"p",fake),patch.object(devices,"wait",lambda *args:None),         patch.object(devices.time,"sleep",lambda _:None),         patch.object(devices,"frame_check",side_effect=AssertionError("Turbo used the old pixel gate")):
        dev.tap(s,s.controls["Y"],stop)
        assert points==[2,4]
        overlay[0]=True
        try:dev.tap(s,s.controls["Y"],stop)
        except RuntimeError:pass
        else:raise AssertionError("overlay should block actual input")
        assert points==[2,4]
        assert len(captured)==1 and captured[0][1]==[2], captured

def actual_panel():
    spec=importlib.util.spec_from_file_location("real_panel_pure_turbo",Path(__file__).with_name("panel.py"))
    pane=importlib.util.module_from_spec(spec);spec.loader.exec_module(pane)
    root=tk.Tk();root.withdraw()
    try:
        app=pane.Panel(root)
        assert pane.BUILD in root.title() and pane.TURBO in app.mode.cget("values")
        assert "WorkBuddy" in app.engine.cget("values")[pane.MODELS.index(pane.WORKBUDDY)]
        assert set(schema([CLICKONLY_SCHEMA_KEY])["properties"]["action"]["enum"])=={"CLICK","WAIT","WAIT_INPUT","STOP","DONE"}
    finally:
        root.destroy()


if __name__=="__main__":
    asyncio.run(no_caps_or_content_gates())
    asyncio.run(f9_focus_reply_and_backoff())
    asyncio.run(critical_scope_and_pending())
    asyncio.run(stop_without_focus())
    native_preflight_without_visual_gate()
    actual_panel()
    print("PASS pure Turbo: repeated unchanged ordinary clicks and waits; malformed/temporary provider retry; F9, focus, model ask/reply; only real sensitive and unresolved duplicate protected; F8")
