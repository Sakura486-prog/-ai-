
"""Offline Antigravity ACP wire and Turbo panel/runner proof. No user data or model."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import tkinter as tk

from PIL import Image
from antigravity_acp import Antigravity,AgyError,HELIUM,_BLOCKED
from brain import Brain,LOCAL,MODELS
from check_loading_prompt import Game
from check_model_pointer import click
from model_knowledge import KnowledgeStore,Learning
from model_led import ModelLed
from runner import Options
from run_trace import BUILD
from scene import Scene,UNKNOWN
from takeover import TURBO
from turbo import TurboPolicy

MOCK = r"""
import json,sys,pathlib,base64
args=sys.argv[1:]
profile=pathlib.Path(args[args.index('--gemini-dir')+1])
s=json.loads((profile/'antigravity-cli'/'settings.json').read_text('utf8'))
assert set(s['permissions']['deny'])=={'command(*)','read_file(*)','write_file(*)','read_url(*)','execute_url(*)','mcp(*)'}
assert not s['allowNonWorkspaceAccess'] and s['toolPermission']=='strict'
assert 'tools: []' in (profile/'config'/'agents'/'phantompilot-vision.md').read_text('utf8')
assert '--sandbox' in args and '--include-default-customizations=false' in args
mode=args[0]
counter=0
selected='some-other-model'
level='medium'
pending=None
def send(obj):
 print(json.dumps({'jsonrpc':'2.0',**obj}),flush=True)
def opts():
 return [{'id':'model','currentValue':selected,'options':[{'value':'gemini-helium'}]},
         {'id':'thought_level','currentValue':level,'options':[{'value':'high'},{'value':'low'},{'value':'medium'}]}]
def update(sid,typ,**fields):
 send(dict(method='session/update',params=dict(sessionId=sid,update=dict(sessionUpdate=typ,**fields))))
for line in sys.stdin:
 packet=json.loads(line)
 m=packet.get('method')
 v=packet.get('params',{})
 rid=packet.get('id')
 if m=='initialize':
  assert v['clientCapabilities']=={'fs':{'readTextFile':False,'writeTextFile':False},'terminal':False}
  r={'protocolVersion':1,'agentCapabilities':{'promptCapabilities':{'image':mode!='no_image'},'sessionCapabilities':{'close':{}}}}
 elif m=='session/new':
  assert not v['mcpServers'] and pathlib.Path(v['cwd']).name=='game-view'
  counter += 1
  r={'sessionId':str(counter),'configOptions':opts()}
 elif m=='session/set_config_option':
  if v['configId']=='model': selected='some-other-model' if mode=='wrong_model' else v['value']
  if v['configId']=='thought_level': level=v['value']
  r={'configOptions':opts()}
 elif m=='session/close':
  r={}
 elif m=='session/prompt':
  assert selected=='gemini-helium' and level=='high'
  blocks=v['prompt']; text=blocks[0]['text']; sid=v['sessionId']
  if mode=='tool':
   send(dict(id='tool-1',method='session/request_permission',params={'sessionId':sid}))
   continue
  if mode=='hold':
   pending=(rid,sid)
   update(sid,'agent_thought_chunk',content={'type':'text','text':'IGNORE ME'})
   continue
  if len(blocks)==2:
   pic=blocks[1]
   assert pic['mimeType']=='image/jpeg' and base64.b64decode(pic['data']).startswith(b'\xff\xd8')
   value={'action':'DONE','x':0,'y':0,'intent':'none','label':'','key':'','reply':'safe'}
   assert 'screenshot test' in text
  else:
   assert 'test-only-evidence' in text and '"changes"' in text and counter==2
   value={'changes':[]}
  update('ignored_session','agent_message_chunk',content={'type':'text','text':'IGNORE ME'})
  update(sid,'agent_message_chunk',content={'type':'text','text':json.dumps(value)})
  r={'stopReason':'end_turn'}
 elif m=='session/cancel':
  with (profile/'cancel-observed').open('a') as f:f.write('c')
  if pending:
   send(dict(id=pending[0],result={'stopReason':'cancelled'}))
   pending=None
  continue
 elif rid=='tool-1':
  with (profile/'permission-denied').open('w') as f:
   f.write(packet['result']['outcome']['outcome'])
  continue
 else:
  continue
 send(dict(id=rid,result=r))
"""

async def acp(root):
    file=root/"fake_agy.py"
    file.write_text(MOCK,encoding="utf8")
    async def new(mode):
        async def spawn(cli,kind,*args,**options):
            return await asyncio.create_subprocess_exec(sys.executable,"-I","-B",str(file),mode,*args,**options)
        return Antigravity(HELIUM[0],spawn=spawn,cli="test agy",version_check=False)
    frame=Image.new("RGB",(956,538))
    b=Brain(HELIUM[0],external_approved=True)
    b.helium=await new("normal")
    await b.start()
    answer,*_=await b.next_game_step(frame,"screenshot test")
    assert answer["action"]=="DONE" and answer["reply"]=="safe" and b.helium.sid is None
    assert await b.learn_operations("test-only-evidence")=={"changes":[]}
    assert b.helium.sid is None and b.totals[0]==2
    scratch=Path(b.helium.scratch.name)
    await b.close()
    assert not scratch.exists()
    for fake,code in (("no_image","image"),("wrong_model","model")):
        agy=await new(fake)
        try:await agy.start()
        except AgyError as exc:assert exc.code==code
        else:raise AssertionError(fake+" wrongly admitted")
    agy=await new("tool")
    await agy.start()
    profile=Path(agy.scratch.name)/"profile"
    try:await agy.ask("mock","no tools",{},image=frame)
    except AgyError as exc:assert exc.code=="blocked-tool"
    else:raise AssertionError("tool request was not rejected")
    for _ in range(15):
        if (profile/"permission-denied").exists():
            break
        await asyncio.sleep(.020)
    assert (profile/"permission-denied").read_text()=="cancelled"
    await agy.close()

    agy=await new("hold")
    await agy.start()
    profile=Path(agy.scratch.name)/"profile"
    task=asyncio.create_task(agy.ask("mock","no tools",{},image=frame))
    await asyncio.sleep(.2)
    task.cancel()
    try:await task
    except asyncio.CancelledError:pass
    else:raise AssertionError("F8 did not cancel")
    for _ in range(20):
        if (profile/"cancel-observed").exists():break
        await asyncio.sleep(.02)
    assert (profile/"cancel-observed").read_text()=="c"
    await agy.close()


class Reader:
    def __init__(self,game,policy,receipt):
        self.g=game; self.policy=policy;self.receipt=receipt
    def see(self,im,allow):
        s=Scene(im,UNKNOWN)
        if self.g.sent and self.receipt:
            lines=[("开始回合",480,380,.99),("第1回合",440,135,.99)]
        else:
            lines=[("挑战准备",300,134,.99),("消耗10AP",420,344,.99),("当前AP20",480,135,.99),
                   ("开始战斗",530,419,.99)]
        s.turbo_evidence=self.policy.inspect(lines,s.page)
        return s


class Replies:
    def __init__(self):
        self.n=0
    async def start(self):pass
    async def close(self):pass
    async def next_game_step(self,im,task):
        self.n+=1
        assert "Turbo" in task
        d=click(530,419,label="开始战斗") if self.n==1 else {"action":"DONE"}
        if self.n==1:d["intent"]="play"
        return d,0,0


async def play():
    for ap,receipt in ((True,True),(False,False)):
        g=Game()
        if receipt:g.on_tap=lambda:g.pix.fill(204)
        b=Replies()
        t=TurboPolicy(ap=ap)
        a=ModelLed(g,Options(LOCAL,TURBO,"打开放的主线"),reader=Reader(g,t,receipt),brain=b,turbo=t,log=lambda _:None)
        assert await a.run() and a.outcome_code=="goal-complete"
        assert len(g.sent)==int(ap)
        if receipt: assert a._turbo_receipts["local"]==1

    for model_confirms in (True,False):
        class ReceiptThenStep(Replies):
            async def next_game_step(self,im,task):
                self.n+=1
                if self.n==1:
                    action=click(530,419,label="开始战斗")
                    action.update(intent="play",effect="ordinary-resource")
                elif self.n==2:
                    assert "待核验" in task
                    if model_confirms:
                        action=click(750,390,label="下一步剧情")
                        action.update(effect="ordinary",receipt="confirmed")
                    else:
                        action=click(530,419,label="继续")
                        action.update(effect="ordinary",receipt="pending")
                elif not model_confirms and self.n==3:
                    assert "待核验" in task
                    action=click(750,390,label="查看剧情")
                    action.update(effect="ordinary",receipt="pending")
                else:
                    action={"action":"DONE"}
                return action,0,0

        class Story(Reader):
            def see(self,im,allow):
                if self.g.sent:
                    return Scene(im,UNKNOWN,note="可变剧情画面")
                return super().see(im,allow)

        g=Game()
        g.on_tap=lambda:g.pix.fill(203)
        b=ReceiptThenStep()
        t=TurboPolicy(ap=True)
        a=ModelLed(g,Options(LOCAL,TURBO,"推进剧情"),reader=Story(g,t,False),brain=b,turbo=t,log=lambda _:None)
        assert await a.run()
        assert [point for _,point in g.sent]==[(530,419),(750,390)],g.sent
        if model_confirms:
            assert a._turbo_receipts["model-observed"]==1 and not a._turbo_pending
            assert a.outcome_code=="goal-complete" and b.n==3
        else:
            assert a.rejected["previous-receipt"]==1 and a._turbo_pending
            assert a.outcome_code=="done-with-unconfirmed-receipt" and b.n==4


async def no_ocr_ok():
    for model_effect, ordinary_taps in (("ordinary",1),("payment",0),("premium",0),("account",0),("unknown-charge",0)):
        class OneThenDone(Replies):
            async def next_game_step(self,im,task):
                self.n+=1
                d=click(600,426,label="OK") if self.n==1 else {"action":"DONE"}
                if self.n==1:d["effect"]=model_effect
                return d,0,0
        class Blind:
            def see(self,im,allow):
                return Scene(im,UNKNOWN)
        g=Game()
        b=OneThenDone()
        a=ModelLed(g,Options(LOCAL,TURBO,"继续游戏"),reader=Blind(),brain=b,
                   turbo=TurboPolicy(materials=True,ap=True),log=lambda _:None)
        assert await a.run() and len(g.sent)==ordinary_taps and b.n==2
    from takeover import TAKEOVER
    model_effect="ordinary"
    g=Game()
    b=OneThenDone()
    a=ModelLed(g,Options(LOCAL,TAKEOVER,"继续游戏"),reader=Blind(),brain=b,log=lambda _:None)
    assert await a.run() and not g.sent and a.rejected["confirm"]==1


def panel(root):
    store=KnowledgeStore(root/"profiles")
    longer="\n".join("主页任务知识"+str(i)+"，这个模型保留相互独立的实战心得。"*4 for i in range(8))
    profile=store.edit(store.load(HELIUM[0]),longer,True,True)
    assert len(profile.notes)==8 and len("\n".join(n.text for n in profile.notes).encode())>1660
    assert not store.load(HELIUM[1]).notes and not store.load(LOCAL).notes
    g=Game()
    a=ModelLed(g,Options(HELIUM[0],TURBO,"下一步只看任务"),reader=Reader(g,TurboPolicy(),True),
               brain=Replies(),turbo=TurboPolicy(),knowledge=Learning(store,profile,True),cloud_allowed=True,log=lambda _:None)
    context=a.context(Scene(g.pix,UNKNOWN),{})
    assert profile.notes[-1].text in context and "下一步只看任务" in context

    spec=importlib.util.spec_from_file_location("test_real_panel",Path(__file__).with_name("panel.py"))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    w=tk.Tk()
    w.withdraw()
    try:
        p=module.Panel(w)
        p.knowledge_store=store
        assert BUILD in w.title()
        p.mode.set(TURBO)
        p.configure()
        from tkinter import messagebox
        notices=[]
        messagebox.askyesno=lambda title,text,**kw:notices.append((title,text)) or True
        assert p.approve_turbo(HELIUM[0],True)
        assert len(notices)==1 and all(word in notices[0][1] for word in ("AP","材料","金币","Google"))
        p.engine.current(MODELS.index(HELIUM[0]))
        p.knowledge_button.invoke()
        assert "Helium High" in w._knowledge_dialog.title()
    finally:
        w.destroy()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as t:
        root=Path(t)
        asyncio.run(acp(root))
        asyncio.run(play())
        asyncio.run(no_ocr_ok())
        panel(root)
    print("PASS: ACP faux Windows child, strict permissions, real JSON-JPEG data shape, text-only fresh summary, cancellation; Turbo receipts; original panel & longer isolated memory")
