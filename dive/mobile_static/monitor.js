"use strict";
const $=id=>document.getElementById(id);
const ui={csrf:"",status:null,viewRun:null,knownRun:null,version:0,statusTimer:0,frameTimer:0,expiry:0,
  frameUrl:"",dialogue:"",sending:false,stopping:false,frameBusy:false,statusBusy:false,pending:null,frameAbort:null,statusAbort:null};
const endpoint=(path,options={})=>fetch(path,{cache:"no-store",credentials:"same-origin",...options});
const put=(id,value)=>{$(id).textContent=value||"—"};
const setPill=(id,text,state)=>{const el=$(id);el.lastChild.textContent=text;el.className="pill "+state};
const message=(text,error=false,id="notice")=>{$(id).textContent=text;$(id).className="notice"+(error?" error":"")};
const phases={idle:"待机",running:"执行中",active:"执行中",waiting:"等待处理指令",editing:"本机正在编辑",wait_input:"等待回复",closed:"已结束"};
const models={"helium":"Antigravity · Helium","agy":"Antigravity · Helium","local":"本地 Qwen","codex":"Codex · Luna","deepseek":"DeepSeek","workbuddy":"WorkBuddy"};
function disposeUrl(){if(ui.frameUrl){URL.revokeObjectURL(ui.frameUrl);ui.frameUrl=""}}
function clearPicture(note){
  clearTimeout(ui.expiry);disposeUrl();$("game").hidden=true;$("game").removeAttribute("src");
  $("game").onload=null;$("game").onerror=null;$("placeholder").hidden=false;
  $("frame-dot").className="dot";put("fps","等待更新");put("frame-time","—");put("frame-text",note);
}
function controls(){
  const active=Boolean(ui.status?.active&&ui.status?.run&&ui.csrf);
  $("instruction").disabled=!active||ui.sending;$("stop").disabled=!active||ui.stopping;
  $("send").disabled=!active||ui.sending||!$("instruction").value.trim();
  document.querySelectorAll(".chip").forEach(el=>el.disabled=!active||ui.sending);
}
function dial(rows){
 const safe=Array.isArray(rows)?rows.filter(r=>Array.isArray(r)&&r.length===2&&typeof r[0]==="string"&&typeof r[1]==="string"):[];
 const key=JSON.stringify(safe);if(key===ui.dialogue)return;ui.dialogue=key;
 const log=$("dialogue"),nearBottom=log.scrollHeight-log.scrollTop-log.clientHeight<65;
 log.replaceChildren();
 for(const [role,text] of safe){
  const m=document.createElement("div");m.className="message"+(["远程","你","用户","本机","指令"].includes(role)?" remote":"");
  const name=document.createElement("div");name.className="message-name";name.textContent=role;
  const bubble=document.createElement("div");bubble.className="bubble";bubble.textContent=text;
  m.append(name,bubble);log.append(m);
 }
 if(!safe.length){const p=document.createElement("p");p.className="empty";p.textContent="当前会话暂无对话。";log.append(p)}
 put("log-count",safe.length?"最近 "+safe.length+" 条":"当前会话");
 if(nearBottom)log.scrollTop=log.scrollHeight;
}
function stopPolling(){
 clearTimeout(ui.statusTimer);clearTimeout(ui.frameTimer);
 ui.statusAbort?.abort();ui.frameAbort?.abort();ui.version++;clearPicture("监看已暂停");
}
function unpair(note=""){
 stopPolling();ui.csrf="";ui.status=null;ui.viewRun=null;ui.knownRun=null;ui.pending=null;
 $("dashboard").hidden=true;$("pair").hidden=false;
 setPill("connection","未配对","muted");message(note,true,"pair-error");controls();
}
function acceptAuth(data){
 if(typeof data.csrf!=="string"||!data.csrf)throw Error("配对回复无效");
 ui.csrf=data.csrf;$("code").value="";$("pair").hidden=true;$("dashboard").hidden=false;message("",false,"pair-error");setPill("connection","已连接","");
 startPolling();
}
async function json(path,opts={}){
 const res=await endpoint(path,opts);const obj=await res.json();
 if(!res.ok||!obj.ok){const err=Error(obj.error||("请求失败："+res.status));err.auth=res.status===401||res.status===403;throw err}return obj;
}
function post(path,data,paired=true){return json(path,{method:"POST",headers:{"Content-Type":"application/json",...(paired?{"X-CSRF-Token":ui.csrf}:{})},body:JSON.stringify(data)})}
async function checkAuth(){
 try{const data=await json("/api/session");acceptAuth(data)}catch{unpair()}
}
$("pair-form").addEventListener("submit",async ev=>{
 ev.preventDefault();const code=$("code").value.trim();if(!code)return;
 $("pair-btn").disabled=true;message("正在连接…",false,"pair-error");
 try{acceptAuth(await post("/api/pair",{code},false))}catch(e){message(e.message,true,"pair-error")}
 finally{$("code").value="";$("pair-btn").disabled=false}
});
function showStatus(s){
 const oldRun=ui.viewRun;ui.status=s;ui.viewRun=s.active?s.run:null;
 if(oldRun!==ui.viewRun){ui.version++;ui.frameAbort?.abort();clearPicture("等待当前任务新画面")}
 if(ui.knownRun!==s.run){ui.knownRun=s.run;ui.pending=null;$("instruction").value="";$("count").textContent="0 / 260";message("")}
 setPill("connection","已连接","");setPill("run-state",s.status|| (s.active?"运行中":"待机"),s.active?"":"muted");
 put("goal",s.goal||(s.active?"当前任务":"尚无任务"));put("model",models[s.model]||s.model);put("phase",phases[s.phase]||s.phase);put("step",s.last_step);put("page",s.page);
 dial(s.dialogue);controls();
 if(!ui.viewRun)clearPicture("当前没有可监看的 AI 接管任务");
}
async function statusTick(){
 if(!ui.csrf||document.hidden||ui.statusBusy)return;
 ui.statusBusy=true;const ctl=new AbortController();ui.statusAbort=ctl;const timeout=setTimeout(()=>ctl.abort(),4500);
 try{const s=await json("/api/status",{signal:ctl.signal});if(ui.csrf&&!document.hidden&&!ctl.signal.aborted)showStatus(s)}
 catch(e){if(e.auth){unpair("会话已过期，请重新配对。")}
 else if(!document.hidden&&ui.csrf){ui.status=null;ui.viewRun=null;ui.version++;ui.frameAbort?.abort();setPill("connection","助手未连接","bad");setPill("run-state","状态未知","muted");clearPicture("无法获取游戏助手状态");put("goal","无法读取当前任务");put("model","—");put("phase","—");put("step","—");put("page","—");dial([]);controls()}}
 finally{clearTimeout(timeout);ui.statusBusy=false;if(ui.csrf&&!document.hidden)ui.statusTimer=setTimeout(statusTick,1250)}
}
async function frameTick(){
 if(!ui.csrf||document.hidden||ui.frameBusy)return;
 ui.frameBusy=true;
 const run=ui.viewRun,version=ui.version,start=performance.now();
 if(run){
 const ctl=new AbortController();ui.frameAbort=ctl;const timeout=setTimeout(()=>ctl.abort(),1800);
 try{
  const res=await endpoint("/api/frame?run="+encodeURIComponent(run),{signal:ctl.signal});
  if(res.status===401||res.status===403){if(version===ui.version)unpair("会话已过期，请重新配对。");return}
  if(!res.ok){const obj=await res.json();throw Error(obj.error||"暂无游戏画面")}
  if(!(res.headers.get("Content-Type")||"").startsWith("image/jpeg"))throw Error("无效的预览格式");
  const b=await res.blob();if(b.size>1048576)throw Error("预览画面过大");
  if(version===ui.version&&run===ui.viewRun&&!document.hidden){
    disposeUrl();ui.frameUrl=URL.createObjectURL(b);const currentUrl=ui.frameUrl;
    const img=$("game");
    img.onload=()=>{
      if(currentUrl!==ui.frameUrl||version!==ui.version||document.hidden)return;
      img.hidden=false;$("placeholder").hidden=true;
      $("frame-dot").className="dot live";put("fps","画面已更新");put("frame-time",new Date().toLocaleTimeString("zh-CN",{hour12:false}));
    };
    img.onerror=()=>{if(version===ui.version&&currentUrl===ui.frameUrl)clearPicture("画面无法解码")};
    img.src=currentUrl;clearTimeout(ui.expiry);ui.expiry=setTimeout(()=>clearPicture("画面超时，等待恢复"),2200)
  }
 }catch(e){if(version===ui.version&&!document.hidden)clearPicture(e.name==="AbortError"?"预览响应超时":e.message)}
 finally{clearTimeout(timeout);ui.frameBusy=false;if(ui.csrf&&!document.hidden)ui.frameTimer=setTimeout(frameTick,Math.max(30,334-(performance.now()-start)))}
 } else{ui.frameBusy=false;ui.frameTimer=setTimeout(frameTick,500)}
}
function startPolling(){clearTimeout(ui.statusTimer);clearTimeout(ui.frameTimer);if(!document.hidden&&ui.csrf){statusTick();frameTick()}}
document.addEventListener("visibilitychange",()=>{if(document.hidden)stopPolling();else if(ui.csrf){ui.status=null;ui.viewRun=null;controls();startPolling()}});
window.addEventListener("pagehide",stopPolling);
window.addEventListener("pageshow",()=>{if(ui.csrf)startPolling()});
$("refresh").onclick=()=>{clearTimeout(ui.statusTimer);statusTick()};
$("instruction").addEventListener("input",()=>{$("count").textContent=$("instruction").value.length+" / 260";controls()});
document.querySelectorAll(".chip").forEach(el=>el.onclick=()=>{$("instruction").value=el.dataset.instruction;$("instruction").dispatchEvent(new Event("input"));$("instruction").focus()});
$("send-form").addEventListener("submit",async ev=>{
 ev.preventDefault();const run=ui.viewRun,text=$("instruction").value.trim();if(!run||!text||ui.sending||!ui.csrf)return;
 ui.sending=true;controls();message("正在发送…");
 let req=ui.pending?.run===run&&ui.pending?.text===text?ui.pending:{run,text,id:crypto.randomUUID()};ui.pending=req;
 try{await post("/api/send",req);
 if(ui.viewRun===run){$("instruction").value="";$("count").textContent="0 / 260";ui.pending=null;message("指令已送入当前任务，等待模型处理。")}
 }catch(e){if(e.auth)unpair("会话已过期，请重新配对。");else if(ui.viewRun===run)message(e.message+"。如需重试，请保留原指令。",true)}
 finally{ui.sending=false;controls();clearTimeout(ui.statusTimer);statusTick()}
});
$("stop").addEventListener("click",async()=>{
 const run=ui.viewRun;if(!run||ui.stopping||!ui.csrf||!window.confirm("确定停止当前 AI 接管任务？"))return;
 if(run!==ui.viewRun)return;ui.stopping=true;controls();message("正在请求停止…");
 try{await post("/api/stop",{run});message("已请求停止，等待助手状态更新。")}
 catch(e){if(e.auth)unpair("会话已过期，请重新配对。");else message(e.message,true)}
 finally{ui.stopping=false;controls();clearTimeout(ui.statusTimer);statusTick()}
});
checkAuth();
