"""AI 接管 continuation checks. Synthetic gameplay only, no provider calls."""
import asyncio
import importlib.util
from pathlib import Path
import sys
import threading
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check_model_pointer import click, Fake
from brain import LOCAL
from model_led import ModelLed
from runner import DIRECT, Options
from scene import Scene, UNKNOWN, cv2, np
from takeover import TAKEOVER


class Reader:
    def see(self,image,_):
        return Scene(image,UNKNOWN)


class Flow:
    kind="回放"

    def __init__(self, pattern="rolling", pause_at=None, focus_at=None):
        self.i=0
        self.pattern=pattern
        self.pause_at=pause_at
        self.focus_at=focus_at
        self.sent=[]

    def ready(self):
        return self.focus_at is None or len(self.sent)<self.focus_at

    def idle_token(self):
        return None

    def screen(self):
        image=np.zeros((573,960,3),np.uint8)
        i=self.i if self.pattern=="rolling" else self.i%2 if self.pattern=="alternating" else 0
        # Equivalent to successive distinct task/section screens, not a
        # per-step status file or mocked progress signal.
        for j in range(9):
            y=90+(j//3)*144
            x=96+(j%3)*292
            col=219 if (i+1)&(1<<j) else 35
            image[y:y+105,x:x+146]=col
        cv2.putText(image,f"Chapter {i}",(332,526),cv2.FONT_HERSHEY_SIMPLEX,.9,(255,255,255),2)
        return image

    def tap(self, scene, target, stop):
        assert target.key=="Y" and scene.model_pointer
        self.sent.append(target.xy)
        self.i+=1
        if self.pause_at is not None and len(self.sent)==self.pause_at:
            stop.set()


class Record(Fake):
    def __init__(self,*args):
        super().__init__(*args)
        self.disposed=False

    async def close(self):
        self.disposed=True


def run(flow, answers, *, fault=None, legacy_limit=24):
    model=Record(*answers)
    driver=ModelLed(
        flow,Options(LOCAL,TAKEOVER,"连续推进直到最后一章",False,legacy_limit,-1),
        reader=Reader(),brain=model,log=lambda _:None,
    )
    try:
        result=asyncio.run(driver.run())
    except RuntimeError as exc:
        assert fault and fault in str(exc), (fault,str(exc))
    else:
        assert fault is None and result is True
    assert model.disposed
    return driver


def routes():
    done={"action":"DONE"}
    # The old budget and old 180 s deadline are not part of this mode:
    # options deliberately carry an already expired timeout and even a one-turn budget.
    advancing=Flow()
    driver=run(advancing,[click(581,411)]*76+[done],legacy_limit=1)
    assert len(advancing.sent)==76 and driver.decisions==77
    print("76 valid clicks / 77 decisions, old budget and expired timeout ignored")

    user_stopped=Flow(pause_at=31)
    run(user_stopped,[click(578,411)]*40,fault="用户已停止")
    assert len(user_stopped.sent)==31
    unfocused=Flow(focus_at=29)
    run(unfocused,[click(578,411)]*40,fault="离开前台")
    assert len(unfocused.sent)==29
    print("stop still interrupts after 31 clicks; loss of focus interrupts after 29")

    stalled=Flow("static")
    walk=[click(115+i*85,465) for i in range(12)]
    driver=run(stalled,walk,fault="没有推进")
    assert driver.outcome_code=="same-screen" and len(stalled.sent)==6

    cycle=Flow("alternating")
    driver=run(cycle,[click(581,411)]*17,fault="同一段路线")
    assert driver.outcome_code=="route-loop" and len(cycle.sent)==6

    fighting=Flow("alternating")
    actions=[click(581,411,label="普通技能",intent="play")]*28+[done]
    driver=run(fighting,actions)
    assert len(fighting.sent)==28

    waiting=Flow("static")
    driver=run(waiting,[{"action":"WAIT"}]*9,fault="持续等待")
    assert not waiting.sent and driver.outcome_code=="waiting-without-change"

    bad_tool=Flow("static")
    run(bad_tool,[{"action":"VERIFIED","key":"A"}]*10,fault="仍无可执行动作")
    assert not bad_tool.sent
    print("stops on static view, short navigation cycle or no authorized action; combat turns can continue")


def panel_smoke():
    spec=importlib.util.spec_from_file_location(
        "vision_panel_limit_check", Path(__file__).with_name("panel.py")
    )
    panel=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(panel)
    root=tk.Tk()
    root.withdraw()
    try:
        ui=panel.Panel(root)
        ui.mode.set(TAKEOVER)
        ui.configure()
        from run_trace import BUILD
        assert panel.BUILD==BUILD
        assert ui.limit.winfo_manager()=="" and ui.limit_label.winfo_manager()==""
        assert ui.continue_label.winfo_manager()=="place"
        ui.mode.set(DIRECT)
        ui.configure()
        assert ui.limit.winfo_manager()=="place" and ui.limit_label.winfo_manager()=="place"
        assert ui.continue_label.winfo_manager()==""
        print("original panel hides the legacy budget only in AI takeover")
    finally:
        root.destroy()


if __name__=="__main__":
    routes()
    panel_smoke()

