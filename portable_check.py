# Read-only dependency and optional resource checks; no model requests or clicks.
import importlib, json, os, pathlib, shutil, sys
root=pathlib.Path(__file__).resolve().parent
deps={}
for name in ('tkinter','aiohttp','numpy','cv2','PIL','psutil','win32gui','win32pipe','win32cred','windows_capture','rapidocr_onnxruntime','onnxruntime'):
    try: importlib.import_module(name); deps[name]='ok'
    except Exception as exc: deps[name]=type(exc).__name__
local=[root/'dive/model/runtime/llama-server.exe',root/'dive/model/Qwen3-VL-4B-Instruct-Q4_K_M.gguf',root/'dive/model/mmproj-F16.gguf']
app=pathlib.Path(os.environ.get('LOCALAPPDATA',''))
result={'python':sys.version.split()[0],'dependencies':deps,'agy_cli_detected':bool(shutil.which('agy') or (app/'agy/bin/agy.exe').is_file()),'codex_cli_on_path':bool(shutil.which('codex.exe') or shutil.which('codex')),'node_on_path':bool(shutil.which('node')),'workbuddy_cli_detected':(app/'PhantomPilot/workbuddy-cli/node_modules/@tencent-ai/codebuddy-code/bin/codebuddy').is_file(),'deepseek_env_present':bool(os.environ.get('DEEPSEEK_API_KEY')),'local_model_files_present':all(p.is_file() for p in local),'replay_fixtures_present':(root/'dive/samples/home.png').is_file()}
print(json.dumps(result,ensure_ascii=False,indent=2))
sys.exit(0 if all(v=='ok' for v in deps.values()) else 1)
