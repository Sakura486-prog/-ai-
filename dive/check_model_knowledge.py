"""0.6.6 checks: simulated device, isolated profiles, no live model/network."""
import asyncio
import importlib.util
import json
from pathlib import Path
import tempfile
import tkinter as tk

from brain import Brain, DEEPSEEK, LOCAL, MODELS
from check_deepseek import Reply, KEY
from check_loading_prompt import Game
from check_model_pointer import click
from deepseek_vision import DeepSeekVision, URL
from gameplay_prompt import DEFAULT_HINT
from model_knowledge import KnowledgeStore, Learning, SUMMARY_PROMPT, SUMMARY_SCHEMA
from model_led import ModelLed
from runner import Options
from run_trace import BUILD
from scene import GIFT, HOME, Scene
from steering import RunSteering
from takeover import TAKEOVER


class Pages:
    def __init__(self, game):
        self.game=game
    def see(self, im, allow):
        if self.game.sent:
            return Scene(im,GIFT,note="个人OCR绝不可外发 901057329071")
        s=Scene(im,HOME,note="原始OCR游戏账号")
        s.add("G","礼物",(453,412),expected=GIFT)
        return s


class FakeBrain:
    def __init__(self, result=None):
        self.requests=[]
        self.vision=[]
        self.called=asyncio.Event()
        self.complete=None
        self.before_done=lambda:None
        self.result=result if result is not None else {"changes":[
            {"id":"","evidence":"e1","text":"从主页打开礼物页。"},
        ]}
    async def start(self):pass
    async def close(self):pass
    async def next_game_step(self,img,task):
        self.vision.append(task)
        if len(self.vision)==1:
            return click(453,412,label="模型输出 87654321099"),0,0
        self.before_done()
        return {"action":"DONE"},0,0
    async def learn_operations(self,data):
        self.requests.append(json.loads(data))
        self.called.set()
        if self.complete is not None:
            await self.complete.wait()
        if isinstance(self.result,Exception):
            raise self.result
        return self.result


def driver(g,b,k,steering=None):
    g.on_tap=lambda:g.pix.fill(202)
    return ModelLed(g,Options(DEEPSEEK,TAKEOVER,"这个私人目标勿总结 97788669944"),
                    reader=Pages(g),brain=b,knowledge=k,steering=steering,log=lambda _:None,cloud_allowed=True,
                    playbook=DEFAULT_HINT)


async def behavior(root):
    store=KnowledgeStore(root/"behavior")
    p=store.load(DEEPSEEK)
    g=Game()
    b=FakeBrain()
    a=driver(g,b,Learning(store,p,True))
    assert await a.run() and not b.requests and len(g.sent)==1
    assert not store.path(DEEPSEEK).exists()
    p=store.edit(p,"主页找礼物应先确认入口。\n日常切普通看实际标签。",True,False)
    older=[n.id for n in p.notes]

    g,b=Game(),FakeBrain({"changes":[
        {"id":older[0],"evidence":"e1","text":"主页的礼物入口会打开礼物页。"},
        {"id":"","evidence":"e1","text":"在礼物页查看内容，不默认领奖。"},
    ]})
    a=driver(g,b,Learning(store,p,True))
    assert await a.run() and a.taps==1 and len(b.vision)==2 and len(b.requests)==1
    assert a.knowledge_outcome=="saved" and a.diagnostics()["timings"]["knowledge_summary"]["calls"]==1
    contents=json.dumps(b.requests,ensure_ascii=False)
    assert all(word not in contents for word in ("个人OCR","原始OCR","模型输出","私人目标","97788669944","87654321099"))
    assert b.requests[0]["证据"]=={"e1":["观察到翻页","主页","礼物","导航","礼物"]}
    assert "日常切普通看实际标签" not in "\n".join(b.vision)
    p=store.load(DEEPSEEK)
    assert len(p.notes)==3 and [n.id for n in p.notes[:2]]==older
    assert [n.text for n in p.notes]==["主页的礼物入口会打开礼物页。","日常切普通看实际标签。","在礼物页查看内容，不默认领奖。"]
    assert not store.load(LOCAL).notes
    assert not store.load("gpt-6-luna").notes

    p=store.edit(p,"\n".join(n.text for n in p.notes),True,True)
    g=Game()
    b=FakeBrain()
    learn=Learning(store,p,False)
    steer=RunSteering()
    steer.pause()
    steer.submit("优先打开礼物，只查看。")
    a=driver(g,b,learn,steer)
    assert await a.run()
    assert not b.requests and "主页的礼物入口会打开礼物页" in b.vision[0]
    assert b.vision[0].index("优先打开礼物")<b.vision[0].index("主页的礼物入口会打开礼物页")
    assert len(b.vision[0].encode("utf8"))<=2190

    g,b=Game(),FakeBrain()
    a=driver(g,b,Learning(store,p,True))
    b.before_done=a.stop.set
    try:
        await a.run()
    except RuntimeError:
        pass
    else:
        raise AssertionError("F8 before DONE must stop the run")
    assert not b.requests and len(g.sent)==1

    g,b=Game(),FakeBrain()
    b.complete=asyncio.Event()
    a=driver(g,b,Learning(store,p,True))
    task=asyncio.create_task(a.run())
    await asyncio.wait_for(b.called.wait(),3)
    g.focus=False
    a.stop.set()
    assert await asyncio.wait_for(task,3)
    assert a.knowledge_outcome=="stopped" and store.load(DEEPSEEK)==p and len(b.requests)==1

    g,b=Game(),FakeBrain(RuntimeError("provider failure"))
    a=driver(g,b,Learning(store,p,True))
    assert await a.run()
    assert a.knowledge_outcome=="unavailable" and len(b.requests)==1 and store.load(DEEPSEEK)==p

    g,b=Game(),FakeBrain()
    a=driver(g,b,Learning(store,p,True))
    b.complete=asyncio.Event()
    task=asyncio.create_task(a.run())
    await asyncio.wait_for(b.called.wait(),3)
    other=KnowledgeStore(store.root)
    user=other.edit(other.load(DEEPSEEK),"日常先核对普通标签。",True,True)
    b.complete.set()
    assert await asyncio.wait_for(task,3) and a.knowledge_outcome=="changed"
    assert store.load(DEEPSEEK)==user


async def guards(root):
    g=Game()
    store=KnowledgeStore(root/"rules")
    p=store.edit(store.load(DEEPSEEK),"先核对主页礼物。\n日常切普通。",True,True)
    p2=store.load(DEEPSEEK)
    learn=Learning(store,p2,True)

    async def invoke(coro):
        return await coro

    learn.rejected(GIFT,"changed")
    learn.moved(Scene(g.pix,"UID:随机账号"),Scene(g.pix,HOME),"navigate",(453,412))
    b=FakeBrain()
    assert (await learn.finish(b,invoke,lambda:False))[0]=="no-evidence" and not b.requests
    learn.moved(Scene(g.pix,HOME),Scene(g.pix,GIFT),"navigate",(453,412))
    b=FakeBrain({"changes":[
        {"id":p.notes[1].id,"evidence":"e2","text":"进入主页后直接打开礼物。"},
        {"id":"","evidence":"e1","text":"从礼物页某处成功拿到全部奖励。"},
    ]})
    assert (await learn.finish(b,invoke,lambda:False))[0]=="no-update" and store.load(DEEPSEEK)==p2
    assert (await learn.finish(b,invoke,lambda:False))[0]=="off" and len(b.requests)==1
    for invalid in ("内容"*100,"\n".join("知识"+str(i) for i in range(15)),"API Key:abcdefghi","主页打开礼物。\n主页打开礼物！"):
        try:
            store.edit(p2,invalid,True,True)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid user edit was saved")
    p=store.edit(p2,"\n".join(["主页进入礼物。","日常。","普通。","限时。","关卡选择。"]+
                              ["测试知识"+str(i) for i in range(9)]),True,True)
    k=Learning(store,p,True)
    k.receipt(HOME,GIFT,"R")
    b=FakeBrain({"changes":[
        {"id":"","evidence":"e1","text":"礼物可查看是否有回执。"},
        {"id":"","evidence":"e1","text":"礼物页联络我 uid:876543219"},
    ]})
    assert (await k.finish(b,invoke,lambda:False))[0]=="no-update"
    assert len(store.load(DEEPSEEK).notes)==14


async def transports():
    req=[]
    class Session:
        def post(self,url,**options):
            req.append((url,options))
            return Reply(200,json.dumps({"choices":[{"message":{"content":json.dumps({"changes":[]})},"finish_reason":"stop"}],
                                         "usage":{"prompt_tokens":17,"completion_tokens":4}}).encode())
        async def close(self): pass
    b=Brain(DEEPSEEK,external_key=KEY,external_approved=True)
    b.external=DeepSeekVision(KEY,approved=True,session_factory=lambda **_:Session())
    await b.start()
    assert await b.learn_operations('{"证据":{}}')=={"changes":[]}
    await b.close()
    assert len(req)==1 and req[0][0]==URL and req[0][1]["allow_redirects"] is False
    request=req[0][1]["json"]
    assert request["model"]==DEEPSEEK and request["messages"][1]["content"]=='{"证据":{}}'
    assert "image" not in json.dumps(request) and b.totals==[1,17,4]

    local=Brain(LOCAL)
    local.provider=object()
    class Alive:
        def poll(self):return None
    local.proc=Alive()
    local.port=123
    local._key=KEY
    local._post=lambda *args:(req.append(json.loads(args[2])) or '{"changes":[]}',9,4)
    assert await local.learn_operations('{"证据":{}}')=={"changes":[]}
    assert req[-1]["model"]=="pilot-local" and req[-1]["messages"][1]["content"]=='{"证据":{}}'
    assert "image" not in json.dumps(req[-1])

    luna=Brain("gpt-6-luna")
    class Server:
        def __init__(self):
            self.events=asyncio.Queue()
        async def request(self,method,data):
            req.append((method,data))
            if method=="thread/start":
                return {"thread":{"id":"test"},"model":luna.model,"modelProvider":"openskydive",
                        "sandbox":{"type":"readOnly","networkAccess":False}}
            if method=="turn/start":
                for e in (
                    {"method":"item/completed","params":{"threadId":"test","turnId":"turn",
                     "item":{"type":"agentMessage","text":'{"changes":[]}'}}},
                    {"method":"turn/completed","params":{"threadId":"test",
                     "turn":{"id":"turn","status":"completed"}}},
                ):
                    self.events.put_nowait(e)
                return {"turn":{"id":"turn"}}
    luna.server=Server()
    assert await luna.learn_operations('{"证据":{}}')=={"changes":[]}
    assert req[-2][1]["input"]==[{"type":"text","text":'{"证据":{}}',"text_elements":[]}]
    assert req[-2][1]["outputSchema"]==SUMMARY_SCHEMA
    assert req[-3][1]["baseInstructions"].startswith(SUMMARY_PROMPT)


def panel(root):
    spec=importlib.util.spec_from_file_location("real_panel",Path(__file__).with_name("panel.py"))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    window=tk.Tk()
    window.withdraw()
    try:
        panel=module.Panel(window)
        panel.knowledge_store=KnowledgeStore(root/"panel")
        panel.engine.current(MODELS.index(DEEPSEEK))
        panel.knowledge_button.invoke()
        dialog=window._knowledge_dialog
        assert "DeepSeek" in dialog.title() and BUILD in window.title()
        body=dialog.winfo_children()[0]
        controls=body.winfo_children()
        text=next(w for w in controls if isinstance(w,tk.Text))
        toggles=[w for w in controls if isinstance(w,tk.Checkbutton)]
        assert not any(int(window.getvar(w.cget("variable"))) for w in toggles)
        text.insert("1.0","主页中打开礼物。")
        for w in toggles:w.invoke()
        row=next(w for w in controls if isinstance(w,tk.Frame))
        buttons={w.cget("text"):w for w in row.winfo_children()}
        buttons["保存"].invoke()
        profile=panel.knowledge_store.load(DEEPSEEK)
        assert profile.learn and profile.include and profile.notes[0].text=="主页中打开礼物。"
        import model_knowledge_dialog
        model_knowledge_dialog.messagebox.askyesno=lambda *_a,**_kw:True
        buttons["清空笔记"].invoke()
        assert not panel.knowledge_store.load(DEEPSEEK).notes
        dialog.destroy()
        panel.engine.current(0)
        panel.knowledge_button.invoke()
        assert "Qwen" in window._knowledge_dialog.title()
        assert not panel.knowledge_store.load(LOCAL).learn
    finally:
        window.destroy()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as path:
        root=Path(path)
        asyncio.run(behavior(root))
        asyncio.run(guards(root))
        asyncio.run(transports())
        panel(root)
    print("PASS: defaults, done/F8/abort/concurrent edit, proof-based add/fix/cap, model isolation, text-only transports, original panel edit/toggle/clear")
