"""No live app/input. Unit verification of CLI operations + launch decision paths."""
from pathlib import Path
import sys
from unittest.mock import patch,Mock
from contextlib import nullcontext

sys.path.insert(0,str(Path(__file__).resolve().parent))
import session_ctl as c
import pywintypes

def parse(*argv):
    return c.payload(vars(c.parser().parse_args(argv)))

assert parse("models")=={"op":"capabilities"}
assert parse("prompt-get")=={"op":"prompt-get"}
assert parse("prompt-set","--mode","custom","--text","new","--revision","v1")=={"op":"prompt-set","mode":"custom","text":"new","revision":"v1"}
assert parse("notes-get","--model","Qwen3-VL-4B")=={"op":"notes-get","model":"Qwen3-VL-4B"}
assert parse("notes-edit","--model","Qwen3-VL-4B","--revision","r1","--action","append","--text","new")=={"op":"notes-edit","model":"Qwen3-VL-4B","revision":"r1","action":"append","text":"new"}
assert parse("notes-edit","--model","Qwen3-VL-4B","--revision","r2","--action","remove","--note-id","a")=={"op":"notes-edit","model":"Qwen3-VL-4B","revision":"r2","action":"remove","note_id":"a"}
assert parse("configure","--resources","off")=={"op":"configure","config":{"resources":False}}
assert parse("configure","--goal","one","--revision","3")=={"op":"configure","config":{"goal":"one"},"revision":"3"}
p=parse("start","--model","Qwen3-VL-4B","--source","pc","--mode","turbo","--goal","test","--resources","on","--multiframe","off","--id","sample-1","--revision","rev-a","--revision","rev-a","--grant","control:pc","--grant","mode:turbo","--grant","resources:ordinary")
assert p=={"op":"start","id":"sample-1","revision":"rev-a","grants":["control:pc","mode:turbo","resources:ordinary"],"config":{"model":"Qwen3-VL-4B","source":"pc","mode":"turbo","goal":"test","resources":True,"multiframe":False}}
assert parse("stop","--run","a")=={"op":"stop","run":"a"}
missing=pywintypes.error(2,"test","missing")
denied=pywintypes.error(5,"test","denied")
with patch.object(c,"launch_mutex",side_effect=lambda: nullcontext()),patch.object(c.subprocess,"Popen") as create:
    with patch.object(c,"request",return_value={"ok":True,"active":True}):
        assert c.launch()["state"]=="existing" and not create.called
    with patch.object(c,"request",side_effect=denied):
        try:c.launch();raise AssertionError("expected denied")
        except pywintypes.error as e:assert e.winerror==5
        assert not create.called
    with patch.object(c,"request",side_effect=missing),patch.object(c,"normal_level",return_value=False):
        assert not c.launch()["ok"] and not create.called
    with patch.object(c,"request",side_effect=missing),patch.object(c,"normal_level",return_value=True),patch.object(c,"panel_identity",return_value="existing panel"):
        assert not c.launch()["ok"] and not create.called
    with patch.object(c,"request",side_effect=[missing,{"ok":True,"active":False}]),patch.object(c,"normal_level",return_value=True),patch.object(c,"panel_identity",return_value=""):
        child=Mock(pid=98765);child.poll.return_value=None;create.return_value=child
        assert c.launch()["state"]=="launched"
        assert create.call_args.args[0]==[sys.executable,"-I","-B",str(c.PANEL)]
        assert create.call_args.kwargs["shell"]==False
        assert create.call_count==1
print("PASS CLI payloads and no duplicate/elevated launch; fixed ordinary spawn (mocked).")
