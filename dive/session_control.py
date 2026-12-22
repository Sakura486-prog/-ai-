"""Typed, per-run-only controls for the current local game UI. Tk-thread use."""
import hashlib, json, re, secrets
from steering import _SECRET

KEYS={"source","mode","model","goal","resources","multiframe"}

def choices():
    from brain import MODELS,MODEL_LABELS
    from takeover import TAKEOVER,TURBO
    return [m for m in MODELS if m!="gpt-6.1-terra"],MODEL_LABELS,{"model":TAKEOVER,"turbo":TURBO}

def error(code,msg,**kw):
    return {"ok":False,"code":code,"error":msg,**kw}

class LocalControl:
    def __init__(self,b):
        self.b=b;self.p=b.panel;self.instance=secrets.token_hex(12);self.starts={}
    def current(self):
        from brain import MODELS
        _,_,modes=choices();p=self.p
        src={0:"replay",1:"replay-home",2:"pc",3:"android"}.get(p.src.current(),"unsupported")
        mode=next((k for k,v in modes.items() if v==p.mode.get()),"unsupported")
        return dict(source=src,mode=mode,model=MODELS[p.engine.current()],goal=p.goal.get("1.0","end-1c").strip()[:301],
                    resources=src=="pc" and (mode=="turbo" or bool(p.allow.get())),
                    multiframe=src=="pc" and mode in modes and bool(p.multiframe.get()))
    def grants(self,c):
        models,_,_=choices();out=[];m=c["model"]
        if c["source"]=="pc":out.append("control:pc")
        if c["mode"]=="turbo" and c["source"]=="pc":out.append("mode:turbo")
        if c["resources"]:out.append("resources:ordinary")
        if m in models and m!=models[0]:
            out+=["provider:"+m,"screens:"+m]
            if c["multiframe"]:out.append("multiframe:"+m)
            prof=self.p.knowledge_store.load(m)
            if self.p.gameplay_prompt.snapshot(external=True) or (prof.include and prof.notes):out.append("context:"+m)
            if prof.learn and c["source"]=="pc":out.append("summary:"+m)
        return sorted(out)
    def caps(self):
        from run_trace import BUILD
        models,labels,modes=choices()
        return dict(ok=True,version=BUILD,protocol=2,instance=self.instance,models=[dict(id=m,label=labels[m],external=i!=0) for i,m in enumerate(models)],sources=["pc","replay","replay-home"],modes=list(modes),fields=sorted(KEYS),operations=["capabilities","models","config","configure","start","status","send","preview","stop","prompt-get","prompt-set","notes-get","notes-edit"])
    def check(self,c):
        models,_,modes=choices()
        if set(c)!=KEYS or c["source"] not in ("pc","replay","replay-home") or c["mode"] not in modes or c["model"] not in models:raise ValueError("请选择 capabilities 列出的模型、来源和模式。")
        if type(c["resources"])!=bool or type(c["multiframe"])!=bool:raise ValueError("开关必须是布尔值。")
        if c["source"]!="pc" and (c["resources"] or c["multiframe"]):raise ValueError("本地回放不支持多帧或实际资源。")
        if c["source"]=="pc" and c["mode"]=="turbo" and not c["resources"]:raise ValueError("真实游戏 Turbo 需要本轮普通资源授权；如不同意请用 model。")
        g=c["goal"]
        if not isinstance(g,str) or not 1<=len(g.strip())<=300 or _SECRET.search(g) or any(ord(ch)<32 and ch not in "\r\n\t" for ch in g):raise ValueError("目标须为不含凭据的 1–300 字游戏指令。")
        return dict(c,goal=g.strip())
    def snapshot(self):
        c=self.current();gr=self.grants(c)
        rev=hashlib.sha256(json.dumps([self.instance,self.b.run_id,c,gr],sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]
        if _SECRET.search(c["goal"]):c=dict(c,goal="[已省略敏感内容]")
        return dict(ok=True,config=c,revision=rev,required_grants=gr,editable=not self.p.running and not self.p.closing)
    def apply(self,c):
        from brain import MODELS
        p=self.p;_,_,modes=choices()
        p.src.current({"replay":0,"replay-home":1,"pc":2}[c["source"]]);p.mode.set(modes[c["mode"]]);p.engine.current(MODELS.index(c["model"]))
        p.multiframe.set(c["multiframe"]);p.allow.set(c["resources"]);p.configure()
        p.goal.configure(state="normal");p.goal.delete("1.0","end");p.goal.insert("1.0",c["goal"])
    def dispatch(self,q):
        op=q["op"]
        if op in ("capabilities","models"):return self.caps()
        if op=="config":return self.snapshot()
        allowed={"op","v","revision","config"}|({"id","grants"} if op=="start" else set())
        if set(q)-allowed:return error("invalid","请求包含未知字段。")
        patch=q.get("config");rid=q.get("id");rev=q.get("revision")
        if not isinstance(patch,dict) or not patch or set(patch)-KEYS:return error("invalid","配置字段为空或未知。")
        if op=="start":
            if set(patch)!=KEYS or not isinstance(rid,str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}",rid) or not isinstance(rev,str) or not rev:return error("invalid","启动需要六项配置、id 和当前 revision。")
            grants=q.get("grants")
            if not isinstance(grants,list) or len(grants)>12 or not all(isinstance(x,str) for x in grants) or len(set(grants))!=len(grants):return error("invalid","请只提供本轮明确批准的 grants。")
            sig=json.dumps([patch,rev,sorted(grants)],sort_keys=True,ensure_ascii=False)
            if rid in self.starts:
                old,out=self.starts[rid]
                return out if old==sig else error("id_conflict","同一启动编号对应不同参数。")
        now=self.snapshot()
        if not now["editable"]:return error("busy","当前任务正在运行或关闭，不会重新启动。")
        if rev is not None and rev!=now["revision"]:return error("stale_config","配置或会话已变化，请重新读取 config。")
        try:c=self.check({**self.current(),**patch});needed=self.grants(c)
        except (ValueError,TypeError) as exc:return error("invalid",str(exc))
        if op=="configure":
            self.apply(c)
            return self.snapshot()
        if sorted(grants)!=needed:return error("consent","需要本轮的精确授权；未启动。",required_grants=needed)
        self.apply(c)
        if self.current()!=c or self.grants(c)!=needed:return error("changed","实际配置有变，未启动。")
        old=self.b.run_id;self.p._start_diagnostic=""
        self.p.begin(session_approval=(c,tuple(needed)))
        if self.b.run_id==old or not self.p.running:
            from steering import safe_reply
            return error("not_started",safe_reply(self.p._start_diagnostic) or "原面板未启动，请检查游戏和模型设置。")
        out=dict(ok=True,run=self.b.run_id,id=rid,state="started",model=c["model"],source=c["source"],mode=c["mode"],multiframe=c["multiframe"],resources=c["resources"])
        if len(self.starts)>=128:self.starts.pop(next(iter(self.starts)))
        self.starts[rid]=sig,out
        return out
