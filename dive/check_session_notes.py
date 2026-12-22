"""Offline tests of CLI note/prompt dispatch against real isolated stores."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from brain import MODELS
from gameplay_prompt import PromptSettings
from model_knowledge import KnowledgeStore
from session_notes import dispatch


def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        p = SimpleNamespace(gameplay_prompt=PromptSettings(root / "prompt.json"),
                            knowledge_store=KnowledgeStore(root / "knowledge"),
                            running=False, closing=False)
        def req(op, **kw):
            return dispatch(p, {"op": op, **kw})
        before = req("prompt-get")
        assert before["ok"] and before["mode"] == "default"
        assert not req("prompt-set", mode="custom", revision="wrong", text="Return after battle")["ok"]
        assert not req("prompt-set", mode="custom", revision=before["revision"], text="Password=private", share_remote=True)["ok"]
        assert not req("prompt-set", mode="custom", revision=before["revision"], text="密码：dummy")["ok"]
        changed = req("prompt-set", mode="custom", revision=before["revision"], text="Return after battle")
        assert changed["ok"] and changed["text"] == "Return after battle" and not changed["share_remote"]
        p.running = True
        assert req("prompt-get")["ok"]
        assert not req("prompt-set", mode="default", revision=changed["revision"])["ok"]
        p.running = False
        p.gameplay_prompt.save("custom", "Old shared game instruction", share_remote=True)
        shared = req("prompt-get")
        updated = req("prompt-set", mode="default", revision=shared["revision"])
        assert updated["ok"] and updated["share_remote"]
        disabled = req("prompt-set", mode="disabled", revision=updated["revision"])
        assert disabled["ok"] and not disabled["share_remote"] and not disabled["text"]

        model = MODELS[0]
        assert not req("notes-get", model="../arbitrary")["ok"]
        initial = req("notes-get", model=model)
        assert initial["ok"] and initial["revision"] == "initial"
        profile = p.knowledge_store.load(model)
        p.knowledge_store.edit(profile, "Claim mail from the gift page", True, True)
        n = req("notes-get", model=model)
        assert n["learn"] and n["include"]
        a = req("notes-edit", model=model, revision=n["revision"], action="append", text="Tap back from results")
        assert a["ok"] and a["learn"] and a["include"] and len(a["notes"]) == 2
        assert not req("notes-edit", model=model, revision=n["revision"], action="append", text="Stale")["ok"]
        assert not req("notes-edit", model=model, revision=a["revision"], action="append", text="Tap back from results")["ok"]
        assert not req("notes-edit", model=model, revision=a["revision"], action="append", text="https://example.com")["ok"]
        assert not req("notes-edit", model=model, revision=a["revision"], action="append", text="Wait", include=False)["ok"]
        ids = [item["id"] for item in a["notes"]]
        b = req("notes-edit", model=model, revision=a["revision"], action="replace", note_id=ids[1], text="Leave results after reward")
        assert b["ok"] and [item["id"] for item in b["notes"]] == ids
        c = req("notes-edit", model=model, revision=b["revision"], action="remove", note_id=ids[0])
        assert c["ok"] and c["notes"][0]["id"] == ids[1] and len(c["notes"]) == 1
        assert c["learn"] and c["include"]
        p.running = True
        assert req("notes-get", model=model)["ok"]
        assert not req("notes-edit", model=model, revision=c["revision"], action="remove", note_id=ids[1])["ok"]
        p.running = False
        p.gameplay_prompt.path.write_text("{corrupt", encoding="utf-8")
        assert not req("prompt-get")["ok"]
        assert not req("prompt-set", mode="default", revision="initial")["ok"]
        assert p.gameplay_prompt.path.read_text(encoding="utf-8") == "{corrupt"
    print("PASS prompt/notes schema, isolated real stores, stale conflicts, stable IDs, guards and preserved sharing")
if __name__ == "__main__":
    main()