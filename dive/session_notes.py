"""Narrow, revision-checked local prompt and model-knowledge editing.

This module uses the panel's existing stores and never accesses provider
settings. Start-run approval is separate; local edits cannot enable sharing.
"""
from hashlib import sha256
import json
from uuid import uuid4

from brain import MODELS
from gameplay_prompt import hint_safe
from model_knowledge import Note, limits, note_text


OPS = frozenset(("prompt-get", "prompt-set", "notes-get", "notes-edit"))


def reject(message):
    return {"ok": False, "error": message}


def _prompt(store):
    # The normal GUI returns defaults on corruption. Refuse to overwrite
    # ambiguous/corrupt files from the CLI instead of replacing saved data.
    try:
        with store.path.open("rb") as handle:
            raw = handle.read(4097)
    except FileNotFoundError:
        return "initial", ("default", "", False)
    if len(raw) > 4096:
        raise OSError("前置提示设置过大，原文件已保留。")
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict) or value.get("version") != 1 or value.get("mode") not in (
        "default", "custom", "disabled"
    ):
        raise OSError("前置提示设置无效，原文件已保留。")
    mode = value["mode"]
    text = hint_safe(value.get("text", "")) if mode == "custom" else ""
    if mode == "custom" and not text:
        raise OSError("前置提示设置无效，原文件已保留。")
    return sha256(raw).hexdigest(), (mode, text, value.get("share_remote") is True)


def _prompt_result(store):
    revision, (mode, text, share) = _prompt(store)
    return {
        "ok": True, "revision": revision, "mode": mode,
        "text": store.display(mode, text), "share_remote": share,
    }


def _notes_result(profile):
    return {
        "ok": True, "model": profile.model,
        "revision": profile.revision or "initial",
        "learn": profile.learn, "include": profile.include,
        "notes": [{"id": n.id, "text": n.text} for n in profile.notes],
    }


def _blocked_edit(panel):
    if panel.running or panel.closing:
        return True
    # Avoid conflicts with unsaved drafts in already-open GUI dialogs.
    app = getattr(panel, "app", None)
    if app is not None:
        existing = getattr(app, "_gameplay_prompt_dialog", None)
        if existing is not None and existing.winfo_exists():
            return True
        if app.grab_current() is not None:
            return True
    return False


def _allowed(req, fields):
    return not (set(req) - (fields | {"op", "v"}))


def dispatch(panel, req):
    op = req.get("op")
    if op not in OPS:
        return reject("不支持的操作。")
    if op.endswith(("set", "edit")) and _blocked_edit(panel):
        return reject("请先结束当前任务并关闭设置对话框。")
    try:
        if op == "prompt-get":
            if not _allowed(req, set()):
                return reject("参数无效。")
            return _prompt_result(panel.gameplay_prompt)
        if op == "prompt-set":
            if not _allowed(req, {"mode", "text", "revision"}):
                return reject("参数无效；CLI 不能更改共享开关。")
            store = panel.gameplay_prompt
            revision, (_, _, share) = _prompt(store)
            if req.get("revision") != revision:
                return reject("前置提示已修改，请重新读取 revision。")
            mode = req.get("mode")
            text = req.get("text", "")
            if mode not in ("default", "custom", "disabled") or not isinstance(text, str):
                return reject("请选择 default、custom 或 disabled。")
            if mode != "custom" and text:
                return reject("仅 custom 模式需要指定文字。")
            store.save(mode, text, share_remote=share)
            return _prompt_result(store)
        if not _allowed(req, {"model"} if op == "notes-get" else {
            "model", "revision", "action", "note_id", "text"
        }):
            return reject("参数无效；CLI 不能更改学习或共享开关。")
        model = req.get("model")
        if model not in MODELS:
            return reject("未知模型。请从 capabilities 获取模型 ID。")
        store = panel.knowledge_store
        profile = store.load(model)
        if op == "notes-get":
            return _notes_result(profile)
        if req.get("revision") != (profile.revision or "initial"):
            return reject("操作知识已修改，请重新读取 revision。")
        action = req.get("action")
        note_id = req.get("note_id")
        notes = list(profile.notes)
        if action == "append":
            if note_id not in (None, ""):
                return reject("append 不接受 note_id。")
            notes.append(Note(uuid4().hex[:12], note_text(req.get("text"), limits(model))))
        elif action in ("replace", "remove"):
            idx = next((i for i, note in enumerate(notes) if note.id == note_id), None)
            if idx is None:
                return reject("未知 note_id，请重新读取。")
            if action == "replace":
                notes[idx] = Note(note_id, note_text(req.get("text"), limits(model)))
            else:
                if req.get("text") not in (None, ""):
                    return reject("remove 不接受 text。")
                notes.pop(idx)
        else:
            return reject("请选择 append、replace 或 remove。")
        # Use the store's existing lock, revision guard, size/dedupe validators
        # and atomic replacement; keep unchanged note IDs and sharing settings.
        result = store._save(profile, notes, profile.learn, profile.include)
        if result is None:
            return reject("操作知识已修改，请重新读取 revision。")
        return _notes_result(result)
    except (OSError, ValueError, TypeError):
        return reject("无法读取或保存：内容、格式或大小无效，或有其他编辑正在进行；原设置已保留。")