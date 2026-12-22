"""Hidden original panel, latest-frame replay only. No desktop input or real provider traffic."""
import asyncio
import importlib.util
from pathlib import Path
from statistics import median
import sys
import threading
import time
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parent))
from brain import LOCAL
from live_preview import LivePreview
from model_led import ModelLed
from runner import Options
from scene import BLOCKED, HOME, UNKNOWN, Scene, np
from steering import RunSteering
from takeover import TAKEOVER


def fixture_privacy():
    from acceptance import load
    game=load()
    dims=game["warm"]
    assert not LivePreview.private_transition(LivePreview.luminance(dims),LivePreview.luminance(game["cyan"]))
    assert LivePreview.private_transition(LivePreview.luminance(dims),LivePreview.luminance(dims//2))
    now=[.2]
    raw=[(.2,dims)]
    def pull(last):
        t,image=raw[0]
        return t,None if last==t else image
    feed=LivePreview(pull,clock=lambda:now[0])
    assert feed.poll()[0]=="pending"
    feed.classify(Scene(dims,HOME))
    mode,page,im=feed.poll()
    assert mode=="live" and page==HOME and im.getpixel((20,14))==(0,0,0)
    now[0]+=.1
    assert feed.poll()[2] is None, "same frame may not repaint"
    raw[0]=(now[0],dims//2)
    now[0]+=.1
    assert feed.poll()[0]=="checking"
    feed.classify(Scene(dims,BLOCKED,risk_code="payment"))
    assert feed.poll()[0:3]==("blocked","",None)
    feed.classify(Scene(dims,HOME))
    raw[0]=(now[0],dims)
    now[0]+=.1
    assert feed.poll()[2] is not None
    # Several incoming frames while the UI was busy are replaced, not queued.
    raw[0]=(now[0]+.1,dims)
    newest=dims.copy()
    newest[228:240,220:230]=(41,51,61)
    raw[0]=(now[0]+.2,newest)
    now[0]+=.22
    assert feed.poll()[2].getpixel((223,199))==(61,51,41)
    now[0]+=.7
    assert feed.poll()[0]=="stale"
    feed.close()
    assert feed.poll()[0]=="closed"


def original_window_replay():
    spec=importlib.util.spec_from_file_location("preview_panel_test",Path(__file__).with_name("panel.py"))
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root=tk.Tk()
    root.withdraw()
    panel=mod.Panel(root)
    panel.running=True
    steering=RunSteering()
    panel.steering=steering
    calls=[]
    fault=[]
    stop=threading.Event()
    panel.stop=stop
    start=time.monotonic()
    rendered=[]

    class ReplayGame:
        kind="回放"
        def __init__(self):
            self.current=None
            self.seq=0
        def ready(self):
            return True
        def idle_token(self):
            return None
        def preview_frame(self,last):
            if self.current is None:
                return None,None
            stamp,im=self.current
            return stamp,None if last==stamp else im
        def screen(self):
            return self.current[1]
    game=ReplayGame()
    feed=LivePreview(game.preview_frame)
    panel.live_preview=feed
    game.preview_classified=feed.classify

    def producer():
        while not stop.is_set():
            idx=game.seq+1
            im=np.full((573,960,3),125,np.uint8)
            im[204:286,201:361]=(100+idx%30,125,135)
            im[300:320,300:320]=idx%250
            game.current=(time.monotonic(),im)
            game.seq=idx
            stop.wait(.1)
    src=threading.Thread(target=producer,daemon=True)
    src.start()

    class Brain:
        calls=0
        async def start(self):
            calls.append(("startup",time.monotonic()))
            await asyncio.sleep(1.18)
        async def close(self):
            pass
        async def next_game_step(self,img,task):
            self.calls+=1
            calls.append(("inference",time.monotonic()))
            if self.calls==1:
                await asyncio.sleep(1.1)
                calls.append(("wait-response",time.monotonic()))
                return {"action":"WAIT_INPUT","reply":"暂停检查。"},0,0,0
            return {"action":"DONE"},0,0,0
    class Reader:
        def see(self,img,allow):
            return Scene(img,UNKNOWN)
    brain=Brain()
    led=ModelLed(game,Options(LOCAL,TAKEOVER,"预览验收",False,None),
                 stop=stop,reader=Reader(),brain=brain,steering=steering,log=lambda _:None)
    def run():
        try:
            asyncio.run(led.run())
        except RuntimeError as e:
            if not stop.is_set():
                fault.append(str(e))
    worker=threading.Thread(target=run,daemon=True)
    worker.start()
    original=panel.paint
    def record(img):
        t=time.monotonic()
        stamp,_=game.current
        elapsed=t-stamp
        drawing=time.perf_counter()
        original(img)
        rendered.append((t,stamp,time.perf_counter()-drawing,elapsed))
    panel.paint=record
    try:
        while time.monotonic()-start<3.35 and not fault:
            root.update()
            time.sleep(.007)
        assert not fault,fault
        checkpoints=dict(calls)
        before_inference=[p for p in rendered if checkpoints["startup"]<p[0]<checkpoints["inference"]]
        during_inference=[p for p in rendered if checkpoints["inference"]<=p[0]<checkpoints["wait-response"]]
        paused=[p for p in rendered if p[0]>checkpoints["wait-response"]+.1]
        assert len(before_inference)>=6,len(before_inference)
        assert len(during_inference)>=7,len(during_inference)
        assert len(paused)>=5,len(paused)
        assert steering.state()[0]=="editing" and brain.calls==1
        assert "接管暂停" in panel.pagetitle.cget("text")
        assert len({p[1] for p in rendered})==len(rendered)
        assert sum(p[2] for p in rendered)<.9
        rate=(len(rendered)-1)/(rendered[-1][0]-rendered[0][0])
        print(f"hidden Tk / 10 Hz source: render={rate:.2f}fps; boot={len(before_inference)} frames; slow inference={len(during_inference)} frames; paused={len(paused)} frames")
        print(f"median frame age before paint={median(p[3] for p in rendered)*1000:.1f}ms; median Tk paint={median(p[2] for p in rendered)*1000:.1f}ms; model requests={brain.calls}")
        count=len(rendered)
        stop.set()
        worker.join(1.2)
        panel.tick_live_preview()
        assert not worker.is_alive() and len(rendered)==count and "已停止" in panel.pagetitle.cget("text")
        feed.close()
    finally:
        stop.set()
        worker.join(1.2)
        src.join(1.2)
        root.destroy()


if __name__=="__main__":
    fixture_privacy()
    original_window_replay()

