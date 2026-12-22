"""Frontend-only verification via isolated headless Edge: route all requests to mocks."""
from pathlib import Path
import io
import json
from PIL import Image
from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent / "mobile_static"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
ORIGIN = "https://phantom-monitor.test"
STATIC = {"/":"index.html","/monitor.css":"monitor.css","/monitor.js":"monitor.js","/manifest.webmanifest":"manifest.webmanifest","/icon.svg":"icon.svg"}
MIMES = {"html":"text/html; charset=utf-8","css":"text/css; charset=utf-8","js":"application/javascript; charset=utf-8","webmanifest":"application/manifest+json","svg":"image/svg+xml"}

def test():
    state = {"paired":False,"active":True,"run":"fake-session","frames":0,"dialogue":[["模型","已进入模拟地图。"]],"blocked":False,"sent":[],"stops":[]}
    jpeg=io.BytesIO();Image.new("RGB",(320,180),(42,101,110)).save(jpeg,"JPEG")
    def handler(route):
        from urllib.parse import urlsplit
        req=route.request;url=urlsplit(req.url);path=url.path
        assert url.hostname=="phantom-monitor.test", req.url
        def reply(payload, code=200): route.fulfill(status=code,json=payload,headers={"Cache-Control":"no-store"})
        if path in STATIC:
            f=BASE/STATIC[path];route.fulfill(body=f.read_bytes(),content_type=MIMES[f.suffix[1:]]);return
        if path=="/api/pair":
            assert req.method=="POST" and req.post_data_json=={"code":"test-code"}
            state["paired"]=True;reply({"ok":True,"csrf":"mock-csrf"});return
        if not state["paired"]:reply({"ok":False,"error":"需要配对"},401);return
        if path=="/api/session":reply({"ok":True,"csrf":"mock-csrf"})
        elif path=="/api/status":
            reply({"ok":True,"active":state["active"],"model":"Helium","run":state["run"],"phase":"running" if state["active"] else "closed","status":"● 运行中" if state["active"] else "● 已停止","goal":"推进主线","page":"模拟关卡","last_step":"打开任务","dialogue":state["dialogue"]})
        elif path=="/api/frame":
            state["frames"]+=1
            if state["blocked"]:reply({"ok":False,"error":"当前游戏画面不可用：blocked"},409)
            else:route.fulfill(body=jpeg.getvalue(),content_type="image/jpeg",headers={"Cache-Control":"no-store"})
        elif path=="/api/send":
            assert req.headers["x-csrf-token"]=="mock-csrf";v=req.post_data_json;assert v["run"]==state["run"] and v["id"] and v["text"]=="汇报当前进度"
            state["sent"].append(v);state["dialogue"] += [["远程",v["text"]],["模型","模拟进度已经到达第二步。"]];reply({"ok":True,"state":"queued"})
        elif path=="/api/stop":
            assert req.headers["x-csrf-token"]=="mock-csrf";assert req.post_data_json=={"run":"fake-session"};state["stops"].append(True);state["active"]=False;reply({"ok":True})
        else:reply({"ok":False},404)

    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=str(EDGE),headless=True,args=["--disable-background-networking","--disable-component-update","--no-first-run","--no-default-browser-check"])
        context=browser.new_context(**p.devices["iPhone 13"],ignore_https_errors=False)
        page=context.new_page();page.route("**/*",handler);errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(ORIGIN);page.locator("#pair").wait_for(state="visible")
        page.fill("#code","test-code");page.click("#pair-btn");page.locator("#game").wait_for(state="visible")
        assert page.locator("#goal").inner_text()=="推进主线"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(Path(__file__).resolve().parent/"mobile_ui_test.png"),full_page=True)
        page.get_by_role("button",name="汇报进度").click();assert page.locator("#instruction").input_value()=="汇报当前进度"
        page.click("#send");page.get_by_text("模拟进度已经到达第二步。").wait_for(state="visible")
        assert len(state["sent"])==1
        page.wait_for_timeout(1200);assert state["frames"]>=3
        state["blocked"]=True;page.get_by_text("当前游戏画面不可用：blocked").wait_for(state="visible");assert not page.locator("#game").is_visible()
        state["blocked"]=False;page.locator("#game").wait_for(state="visible")
        page.once("dialog",lambda d:d.dismiss());page.click("#stop");assert not state["stops"]
        page.once("dialog",lambda d:d.accept());page.click("#stop");page.wait_for_function("document.getElementById('stop').disabled && document.getElementById('run-state').textContent.includes('已停止')")
        assert len(state["stops"])==1 and not page.locator("#game").is_visible()
        assert not errors,errors
        browser.close()
    print("PASS iPhone viewport: pair, preview, model dialogue and steering, blocked frame clear/recovery, explicit stop and no horizontal overflow. Mocked HTTPS routes only.")

if __name__=="__main__":test()
