"""In-flight steering with fake model and game, including late responses."""
import asyncio
from pathlib import Path
import importlib.util
import sys
import tkinter as tk
import threading

sys.path.insert(0,str(Path(__file__).resolve().parent))
from model_led import ModelLed
from drive_protocol import parse_reply
from check_model_pointer import click
from brain import LOCAL
from runner import Options
from scene import Scene, UNKNOWN, RECEIPT, cv2, np
from steering import RunSteering, SteeringInterrupted
from takeover import TAKEOVER


class Game:
    kind="回放"
    def __init__(self):
        self.ready_now=True
        self.i=0
        self.clicks=[]

    def ready(self):
        return self.ready_now

    def idle_token(self):
        return None

    def screen(self):
        im=np.zeros((573,960,3),np.uint8)
        im[100:450,120:840]=30+self.i*30
        cv2.putText(im,str(self.i),(330,310),cv2.FONT_HERSHEY_SIMPLEX,2,(250,250,250),5)
        return im

    def tap(self,s,t,_stop):
        self.clicks.append(t.xy)
        self.i+=1


class Reader:
    def see(self,im,allow):
        return Scene(im,UNKNOWN)


def make(game,brain,steering,signal,stop=None):
    return ModelLed(game,Options(LOCAL,TAKEOVER,"打开关卡",False,None),
                    stop=stop,brain=brain,reader=Reader(),steering=steering,
                    message=lambda *ev:signal.append(ev),log=lambda _:None)


def with_reply(raw,msg):
    return {**raw,"reply":msg}


async def slow_intervention():
    game,steering=Game(),RunSteering()
    sent=[]
    began,emit=asyncio.Event(),asyncio.Event()
    class Brain:
        def __init__(self):
            self.prompts=[]
            self.active=0
            self.max_active=0
            self.closed=False
        async def start(self): pass
        async def close(self): self.closed=True
        async def next_game_step(self,img,task):
            self.active+=1
            self.max_active=max(self.active,self.max_active)
            self.prompts.append((task,img.getpixel((180,180))[0]))
            try:
                i=len(self.prompts)
                if i==1:
                    began.set()
                    await emit.wait()
                    return with_reply(click(220,404),"旧答复，不准展示"),0,0,0
                if i==2:
                    return with_reply(click(650,412),"按你刚给的指令打开另一入口。"),0,0,0
                return {"action":"DONE","reply":"已经打开。"},0,0,0
            finally:
                self.active-=1
    fake=Brain()
    led=make(game,fake,steering,sent)
    worker=asyncio.create_task(led.run())
    await asyncio.wait_for(began.wait(),2)
    steering.pause()
    game.ready_now=False
    steering.submit("先打开普通任务")
    steering.pause()
    steering.submit("改为打开右侧功能")
    # Simulate the real game having a different view while you wrote.
    game.i=2
    emit.set()
    await asyncio.sleep(.16)
    assert not game.clicks and len(fake.prompts)==1
    game.ready_now=True
    assert await asyncio.wait_for(worker,2)
    assert game.clicks==[(650,412)] and fake.max_active==1 and fake.closed
    assert fake.prompts[0][1]!=fake.prompts[1][1],fake.prompts
    new=fake.prompts[1][0]
    assert new.index("先打开普通任务")<new.index("改为打开右侧功能")
    assert not any("旧答复" in event[2] for event in sent)
    assert any(e[0]=="model" and "刚给" in e[2] for e in sent)
    assert led.discarded_decisions==1
    print("slow old decision/reply discarded; one request; two notes in order; new frame; focus required")


async def ask_then_user():
    game,steering=Game(),RunSteering()
    sent=[]
    class Brain:
        n=0
        async def start(self):pass
        async def close(self):pass
        async def next_game_step(self,img,task):
            self.n+=1
            if self.n==1:
                return {"action":"WAIT_INPUT","reply":"先打开哪一个入口？"},0,0,0
            if self.n==2:
                assert "去主页" in task and "先打开哪一个入口" in task
                return with_reply(click(650,412),"好，回主页。"),0,0,0
            return {"action":"DONE"},0,0,0
    brain=Brain()
    led=make(game,brain,steering,sent)
    worker=asyncio.create_task(led.run())
    for _ in range(40):
        if steering.state()[0]=="editing":
            break
        await asyncio.sleep(.02)
    assert steering.state()[0]=="editing"
    await asyncio.sleep(.13)
    assert brain.n==1 and not game.clicks
    assert any("先打开哪一个入口" in event[2] for event in sent)
    assert any("最近观察" in event[2] for event in sent)
    steering.submit("去主页")
    assert await asyncio.wait_for(worker,2)
    assert game.clicks==[(650,412)]
    print("WAIT_INPUT shows question and verified status, then resumes the same run")


async def manual_stop():
    game,steering=Game(),RunSteering()
    stop=threading.Event()
    called=asyncio.Event()
    class Brain:
        cancelled=False
        async def start(self):pass
        async def close(self):pass
        async def next_game_step(self,image,task):
            called.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled=True
    brain=Brain()
    led=make(game,brain,steering,[],stop)
    work=asyncio.create_task(led.run())
    await asyncio.wait_for(called.wait(),2)
    steering.pause()
    stop.set()
    try:
        await asyncio.wait_for(work,2)
    except RuntimeError as exc:
        assert "停止" in str(exc)
    else:
        raise AssertionError("F8 stop may not resume")
    assert not game.clicks and brain.cancelled
    print("stop aborts an in-flight response even during an intervention")


async def committed_receipt():
    game,steering=Game(),RunSteering()
    events=[]
    pause_during_receipt=asyncio.Event()
    class RewardReader:
        def see(self,im,allow):
            if game.clicks:
                return Scene(im,RECEIPT)
            s=Scene(im,"日常")
            s.add("R","领取免费奖励",(420,404),claim=True)
            return s
    class Brain:
        n=0
        async def start(self): pass
        async def close(self): pass
        async def next_game_step(self,im,task):
            self.n+=1
            return ({"action":"VERIFIED","key":"R"} if self.n==1 else {"action":"DONE"}),0,0,0
    class Driver(ModelLed):
        def frame(self):
            if self._resource_sent and not pause_during_receipt.is_set():
                steering.pause()
                game.ready_now=False
                pause_during_receipt.set()
            return super().frame()
    led=Driver(game,Options(LOCAL,TAKEOVER,"领取奖励",True,None),reader=RewardReader(),
               brain=Brain(),steering=steering,message=lambda *e:events.append(e),log=lambda _:None)
    work=asyncio.create_task(led.run())
    await asyncio.wait_for(pause_during_receipt.wait(),2)
    assert game.clicks==[(420,404)]
    steering.submit("只看已经领取的回执")
    await asyncio.sleep(.1)
    assert led._resource_sent and led.brain.n==1
    game.ready_now=True
    assert await asyncio.wait_for(work,2)
    assert not led._resource_sent and game.clicks==[(420,404)] and len(led.sent)==1
    assert "回执已核实" in led.last_checked
    print("one committed reward survives a steering pause; original receipt rechecked, no duplicate tap")


def atomic_gate_and_dialog():
    steering=RunSteering()
    old=steering.ticket(True)
    steering.pause()
    try:
        with steering.commit(old):
            raise AssertionError("old click reached commit")
    except SteeringInterrupted:
        pass
    try:
        steering.pause(old)
    except SteeringInterrupted:
        pass
    else:
        raise AssertionError("old model question cannot replace the user's intervention")
    reply,why,_=parse_reply({"action":"WAIT_INPUT","reply":"继续吗？"})
    assert reply["reply"]=="继续吗？" and why is None
    spec=importlib.util.spec_from_file_location("steer_panel_test",Path(__file__).with_name("panel.py"))
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root=tk.Tk()
    root.withdraw()
    root.deiconify=lambda:None
    try:
        p=mod.Panel(root)
        p.running=True
        p.steering=steering
        p.steering_target=mod.DESK
        p.open_steering()
        dialog=p.steering_dialog
        dialog.withdraw()
        def children(w):
            for u in w.winfo_children():
                yield u
                yield from children(u)
        entry=next(w for w in children(dialog) if isinstance(w,tk.Entry))
        submit=next(w for w in children(dialog) if isinstance(w,tk.Button) and w.cget("text")=="发送并继续")
        entry.insert(0,"回到任务页")
        submit.invoke()
        assert p.steering_dialog is None and steering.state()[0]=="waiting"
        assert p.steering_log[0]==("你","回到任务页") and steering.ticket(False) is None
        assert steering.ticket(True).notes==("回到任务页",)
    finally:
        root.destroy()
    print("original panel: pause, text, Send/Enter, wait for user to re-focus")


if __name__=="__main__":
    asyncio.run(slow_intervention())
    asyncio.run(ask_then_user())
    asyncio.run(manual_stop())
    asyncio.run(committed_receipt())
    atomic_gate_and_dialog()

