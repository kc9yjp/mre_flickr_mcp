"""Starlette endpoints for the chat agent: /api/chat/*, /api/llm-settings, /api/llm-models,
/api/llm-connections, /api/llm-connection-presets, /api/commands."""

import asyncio
import json
import logging

from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from webapi import _session_user, _unauthorized

from agent import commands, compact, llm, loop, prompts_store, settings, store

_PING_INTERVAL = 15  # seconds between SSE keepalive comments


def _request_session_id(request: Request) -> str:
    """Per-browser-window session id (the X-Session-Id header the SPA sends).

    Scopes the ephemeral chat turn state — turn lock, active task, cancel —
    to one window, so two windows/devices on the same Flickr account run
    independent turns instead of blocking or cancelling each other. Empty
    when the header is absent, which collapses to the old per-user behavior.
    """
    return request.headers.get("x-session-id", "") or ""


async def _sse_events(inner, username: str, session_id: str) -> "asyncio.AsyncIterator[str]":
    """Wrap an event generator as SSE lines with keepalive pings.

    A producer task feeds a queue so pings flow even while the LLM or a
    pending confirmation keeps the inner generator silent. That task is
    registered under this browser session for the duration so /api/chat/cancel
    has something to actually cancel — cancelling it unwinds ``inner`` (which
    holds the turn lock) via CancelledError, releasing the lock instead of
    leaving it stuck.
    """
    queue: asyncio.Queue = asyncio.Queue()

    async def produce():
        try:
            async for event in inner:
                await queue.put(event)
        except asyncio.CancelledError:
            await queue.put({"type": "cancelled"})
            raise
        finally:
            await queue.put(None)

    async with loop.tracked(username, session_id, produce()) as task:
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=_PING_INTERVAL)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if event is None:
                    break
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            task.cancel()


async def chat_stream(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()

    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    resume = bool(body.get("resume"))
    message = (body.get("message") or "").strip()
    # Pasted images from the composer — data URLs, loosely validated here
    # (real decoding/downsampling/cap enforcement happens in
    # loop._build_user_content, which also owns the per-model vision gate).
    images_in = body.get("images")
    images = [u for u in images_in if isinstance(u, str) and u.startswith("data:image/")] if isinstance(images_in, list) else []
    # A resume ("Continue" button) picks an existing, already-cut-off turn
    # back up — there's no new user text, and run_turn(resume=True) ignores
    # `message`/`images` entirely. A fresh turn still needs real content,
    # same as before (now: text OR at least one image).
    if not message and not images and not resume:
        return JSONResponse({"error": "message is required"}, status_code=400)

    nsid = user["nsid"]
    username = user["username"]
    session_id = _request_session_id(request)
    connection_override = (body.get("connection") or body.get("provider") or "").strip() or None
    model_override = (body.get("model") or "").strip() or None

    cfg = settings.resolve_cfg(nsid, connection_override, model_override)
    if not cfg.get("model") or not cfg.get("base_url"):
        return JSONResponse(
            {"error": "No LLM model configured — open the models panel first."},
            status_code=400,
        )

    # Resolve (or create) the conversation before taking the lock — the turn
    # lock is keyed by conversation_id, so we need it first.
    conversation_id = body.get("conversation_id") or ""
    if conversation_id:
        if not store.conversation_exists(username, conversation_id):
            return JSONResponse({"error": "conversation not found"}, status_code=404)
        # Use per-conversation connection/model unless caller explicitly overrides.
        meta = store.get_conversation_meta(username, conversation_id)
        if not connection_override and not model_override:
            if meta:
                cconn = meta.get("provider") or None
                cmodel = meta.get("model") or None
                if cconn or cmodel:
                    cfg = settings.resolve_cfg(nsid, cconn, cmodel)
        elif meta and cfg.get("connection_id") and (
            (meta.get("provider"), meta.get("model")) != (cfg["connection_id"], cfg.get("model", ""))
        ):
            # Switched connection/model mid-conversation in the chat header —
            # persist it so reopening the conversation doesn't snap back to
            # the one it was started on.
            store.set_conversation_model(username, conversation_id, cfg["connection_id"], cfg.get("model", ""))
    elif resume:
        return JSONResponse({"error": "conversation_id is required to resume"}, status_code=400)
    else:
        conv_connection = connection_override or settings.load_settings(nsid).get("active_connection", "")
        conv_model = model_override or cfg.get("model", "")
        # An image-only first message (no typed text) still needs a title —
        # store.create_conversation truncates whatever it's given to 80 chars.
        title = message or ("1 image" if len(images) == 1 else f"{len(images)} images")
        conversation_id = store.create_conversation(
            username, title, conv_connection, conv_model
        )
        store.prune_conversations(username)

    # Keyed by conversation, not by browser session: this is what serializes
    # two windows that happen to have the SAME conversation open, so they
    # can't interleave writes into its history. A brand-new conversation is
    # never running, so this only ever 409s an existing conversation that
    # already has a turn in flight (from this or another window).
    if loop.is_turn_running(username, conversation_id):
        return JSONResponse({"error": "A chat turn is already running."}, status_code=409)

    focused_photo_id = (body.get("focused_photo_id") or "").strip() or None

    async def events():
        async with loop.conversation_turn_lock(username, conversation_id):
            yield {"type": "start", "conversation_id": conversation_id}
            async for event in loop.run_turn(
                user, conversation_id, message, cfg, focused_photo_id,
                session_id=session_id, resume=resume, images=images,
            ):
                yield event

    return StreamingResponse(
        _sse_events(events(), username, session_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def chat_cancel(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    # Scope to this window's session so cancelling a stuck/orphaned turn only
    # tears down THIS window's turn, never a sibling window's in-flight one.
    cancelled = loop.cancel_turn(user["username"], session_id=_request_session_id(request))
    return JSONResponse({"ok": cancelled})


async def chat_inject(request: Request):
    """Fold text into the NEXT LLM call of the user's currently-running turn.

    Requires a turn to actually be in flight — otherwise there's nothing to
    inject into and the caller should just send a normal new message instead.
    """
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    message = (body.get("message") or "").strip()
    conversation_id = (body.get("conversation_id") or "").strip()
    if not message or not conversation_id:
        return JSONResponse({"error": "message and conversation_id are required"}, status_code=400)
    if not store.conversation_exists(user["username"], conversation_id):
        return JSONResponse({"error": "conversation not found"}, status_code=404)
    # Inject into the turn running THIS conversation — a direct "is a turn in
    # flight here?" check, keyed by conversation.
    if not loop.is_turn_running(user["username"], conversation_id):
        return JSONResponse({"error": "no turn is currently running"}, status_code=409)
    loop.add_injection(conversation_id, message)
    return JSONResponse({"ok": True})


async def chat_confirm(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    ok = loop.resolve_confirm(
        str(body.get("confirm_id", "")),
        bool(body.get("approve")),
        body.get("reason"),
        username=user["username"],
    )
    if not ok:
        return JSONResponse({"error": "unknown or expired confirmation"}, status_code=404)
    return JSONResponse({"ok": True})


async def chat_answer(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    ok = loop.resolve_question(
        str(body.get("question_id", "")),
        str(body.get("answer", "")),
        username=user["username"],
    )
    if not ok:
        return JSONResponse({"error": "unknown or expired question"}, status_code=404)
    return JSONResponse({"ok": True})


async def chat_conversations(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    return JSONResponse({"conversations": store.list_conversations(user["username"])})


async def chat_conversation_detail(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    conversation_id = request.path_params["id"]
    if not store.conversation_exists(user["username"], conversation_id):
        return JSONResponse({"error": "conversation not found"}, status_code=404)
    meta = store.get_conversation_meta(user["username"], conversation_id) or {}
    return JSONResponse({
        "id": conversation_id,
        "provider": meta.get("provider", ""),
        "model": meta.get("model", ""),
        "messages": store.get_messages(user["username"], conversation_id),
    })


async def chat_conversation_llm_calls(request: Request):
    """Logged request/response detail for every LLM call in this conversation
    — the chat transparency ("inspect this call") view. See store.get_llm_calls."""
    user = _session_user(request)
    if not user:
        return _unauthorized()
    conversation_id = request.path_params["id"]
    if not store.conversation_exists(user["username"], conversation_id):
        return JSONResponse({"error": "conversation not found"}, status_code=404)
    return JSONResponse({"calls": store.get_llm_calls(user["username"], conversation_id)})


async def chat_conversation_delete(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    conversation_id = request.path_params["id"]
    # If this conversation's turn is still in flight, stop it before deleting
    # — otherwise the backend keeps calling the LLM/tools and writing message
    # rows for a conversation that no longer exists. Cancel by conversation
    # id, not session: another window may be the one running it.
    loop.cancel_turn(user["username"], conversation_id=conversation_id)
    store.delete_conversation(user["username"], conversation_id)
    return JSONResponse({"ok": True})


async def chat_conversation_compact(request: Request):
    """Manually compact one conversation: summarize its stored history via
    the LLM and replace it in place. Shares the same code path as
    loop.run_turn's auto-compact — see agent/compact.py."""
    user = _session_user(request)
    if not user:
        return _unauthorized()
    nsid = user["nsid"]
    username = user["username"]
    session_id = _request_session_id(request)
    conversation_id = request.path_params["id"]
    if not store.conversation_exists(username, conversation_id):
        return JSONResponse({"error": "conversation not found"}, status_code=404)

    # Keyed by conversation (see chat_stream) — a compaction rewrites the
    # conversation's whole history, so it must not run while a turn on the
    # same conversation is mid-flight, no matter which window started either.
    if loop.is_turn_running(username, conversation_id):
        return JSONResponse({"error": "A chat turn is already running."}, status_code=409)

    meta = store.get_conversation_meta(username, conversation_id) or {}
    cfg = settings.resolve_cfg(nsid, meta.get("provider") or None, meta.get("model") or None)
    if not cfg.get("model") or not cfg.get("base_url"):
        return JSONResponse(
            {"error": "No LLM model configured — open the models panel first."},
            status_code=400,
        )

    async def _do_compact():
        async with loop.conversation_turn_lock(username, conversation_id):
            return await compact.compact(username, nsid, conversation_id, cfg)

    try:
        async with loop.tracked(username, session_id, _do_compact()) as task:
            summary = await task
    except asyncio.CancelledError:
        return JSONResponse({"error": "cancelled"}, status_code=409)
    if not summary:
        return JSONResponse({"error": "Nothing to compact, or the LLM call failed."}, status_code=400)
    store.reset_context_stats(username, conversation_id)
    return JSONResponse({"ok": True, "summary": summary})


async def llm_settings(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    if request.method == "POST":
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)
        try:
            saved = settings.save_settings(user["nsid"], body)
        except (OSError, ValueError) as e:
            logging.warning("llm_settings: save failed for %s: %s", user["nsid"], e)
            return JSONResponse({"error": "could not save settings"}, status_code=500)
        return JSONResponse(settings.masked(saved))
    return JSONResponse(settings.masked(settings.load_settings(user["nsid"])))


async def llm_models(request: Request):
    """Fetch available models for a connection's base_url/api_key, filtered
    by that connection's persisted ``disabled_models``."""
    user = _session_user(request)
    if not user:
        return _unauthorized()
    connection_id = request.query_params.get("connection") or request.query_params.get("provider") or ""
    if not connection_id:
        return JSONResponse({"error": "connection query param required"}, status_code=400)

    s = settings.load_settings(user["nsid"])
    connections = s.get("connections") or {}
    conn = connections.get(connection_id)
    if not conn:
        return JSONResponse({"error": f"unknown connection: {connection_id}"}, status_code=404)

    base_url = conn.get("base_url", "")
    api_key = conn.get("api_key", "")
    if not base_url:
        return JSONResponse({"error": "connection has no base_url"}, status_code=400)

    try:
        all_models = await llm.list_models(base_url, api_key)
    except llm.LLMError as e:
        logging.warning("llm_models: failed for connection %s (%s): %s", connection_id, user["nsid"], e)
        return JSONResponse({"error": str(e)}, status_code=502)

    # Best-effort enrichment from LM Studio's own REST API, when this
    # connection happens to be one — see lmstudio_context_hints's docstring
    # for why this always probes rather than checking a stored "kind".
    # Never lets the main model list fail because of it.
    try:
        context_hints = await llm.lmstudio_context_hints(base_url, api_key)
    except Exception as e:
        logging.debug("llm_models: lmstudio_context_hints failed for connection %s: %s", connection_id, e)
        context_hints = {}

    disabled = set(conn.get("disabled_models") or [])
    models = [m for m in all_models if m not in disabled]
    return JSONResponse({"models": models, "all_models": all_models, "context_hints": context_hints})


async def llm_connection_presets(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    return JSONResponse({"presets": settings.CONNECTION_PRESETS})


async def llm_connections_create(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    name = (body.get("name") or "").strip()
    kind = (body.get("kind") or "").strip()
    base_url = (body.get("base_url") or "").strip()
    if not name or not kind or not base_url:
        return JSONResponse({"error": "name, kind, and base_url are required"}, status_code=400)
    try:
        cid, saved = settings.create_connection(
            user["nsid"], name, kind, base_url,
            api_key=body.get("api_key", ""),
            api_mode=body.get("api_mode", "chat_completions"),
            timeout_seconds=body.get("timeout_seconds"),
            tool_set=body.get("tool_set", "all"),
        )
    except (OSError, ValueError) as e:
        logging.warning("llm_connections_create: failed for %s: %s", user["nsid"], e)
        return JSONResponse({"error": "could not save connection"}, status_code=500)
    return JSONResponse({"id": cid, **saved})


async def llm_connections_update(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    updated = settings.update_connection(user["nsid"], request.path_params["id"], body)
    if updated is None:
        return JSONResponse({"error": "unknown connection"}, status_code=404)
    return JSONResponse(updated)


async def llm_connections_delete(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    deleted = settings.delete_connection(user["nsid"], request.path_params["id"])
    if deleted is None:
        return JSONResponse({"error": "unknown connection"}, status_code=404)
    return JSONResponse(deleted)


async def llm_model_settings_update(request: Request):
    """Patch a model's per-model settings (vision/max_tokens/sampling/tool_choice).

    The model id is carried in the body rather than the URL path — model ids
    such as ``qwen/qwen3.5-9b`` (LM Studio) contain slashes.
    """
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    model = (body.get("model") or "").strip()
    if not model:
        return JSONResponse({"error": "model is required"}, status_code=400)
    updated = settings.update_model_settings(user["nsid"], request.path_params["id"], model, body)
    if updated is None:
        return JSONResponse({"error": "unknown connection"}, status_code=404)
    return JSONResponse(updated)


async def llm_model_settings_reset(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    model = (body.get("model") or "").strip()
    if not model:
        return JSONResponse({"error": "model is required"}, status_code=400)
    updated = settings.reset_model_settings(user["nsid"], request.path_params["id"], model)
    if updated is None:
        return JSONResponse({"error": "unknown connection"}, status_code=404)
    return JSONResponse(updated)


async def api_commands(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    return JSONResponse({"commands": commands.commands_for_api(user["nsid"], user["username"])})


async def prompts_collection(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    if request.method == "GET":
        return JSONResponse(prompts_store.all_data(user["nsid"]))
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    for field in ("code", "name", "category_id", "text"):
        if not (body.get(field) or "").strip():
            return JSONResponse({"error": f"{field} is required"}, status_code=400)
    try:
        prompt = prompts_store.create_prompt(
            user["nsid"],
            code=body["code"].strip(),
            name=body["name"].strip(),
            category_id=body["category_id"],
            text=body["text"],
            description=body.get("description", ""),
        )
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse(prompt)


async def prompts_update(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    prompt_id = request.path_params["id"]
    updated = prompts_store.update_prompt(
        user["nsid"],
        prompt_id,
        name=body.get("name"),
        description=body.get("description"),
        category_id=body.get("category_id"),
        text=body.get("text"),
        enabled=body.get("enabled"),
    )
    if updated is None:
        return JSONResponse({"error": "prompt not found"}, status_code=404)
    return JSONResponse(updated)


async def prompts_delete(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    ok, error = prompts_store.delete_prompt(user["nsid"], request.path_params["id"])
    if not ok:
        return JSONResponse({"error": error}, status_code=400)
    return JSONResponse({"ok": True})


async def prompts_reset(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    reset = prompts_store.reset_prompt(user["nsid"], request.path_params["id"])
    if reset is None:
        return JSONResponse({"error": "prompt not found or not built-in"}, status_code=400)
    return JSONResponse(reset)


async def prompts_reset_all(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        body = {}
    include_user_memory = bool(body.get("include_user_memory"))
    prompts = prompts_store.reset_all_prompts(user["nsid"], include_user_memory=include_user_memory)
    return JSONResponse({"prompts": prompts})


async def notes_collection(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    return JSONResponse({"notes": prompts_store.list_notes(user["nsid"])})


async def notes_delete(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    if not prompts_store.delete_note(user["nsid"], request.path_params["id"]):
        return JSONResponse({"error": "note not found"}, status_code=404)
    return JSONResponse({"ok": True})


async def notes_promote(request: Request):
    """Turn an agent's note into a standing rule. Body: {"text": the note as shown}."""
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str):
        return JSONResponse({"error": "text required"}, status_code=400)
    if prompts_store.promote_note(user["nsid"], request.path_params["id"], text) is None:
        return JSONResponse(
            {"error": "This note was changed or deleted since you loaded it. Review it again."}, status_code=409)
    return JSONResponse({"ok": True})


async def prompt_categories_create(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    name = (body.get("name") or "").strip()
    if not name:
        return JSONResponse({"error": "name is required"}, status_code=400)
    category = prompts_store.create_category(user["nsid"], name, body.get("description", ""))
    return JSONResponse(category)


async def prompt_categories_update(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    updated = prompts_store.update_category(
        user["nsid"], request.path_params["id"],
        name=body.get("name"), description=body.get("description"),
    )
    if updated is None:
        return JSONResponse({"error": "category not found"}, status_code=404)
    return JSONResponse(updated)


async def prompt_categories_delete(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    ok, error = prompts_store.delete_category(user["nsid"], request.path_params["id"])
    if not ok:
        return JSONResponse({"error": error}, status_code=400)
    return JSONResponse({"ok": True})


async def prompt_variables_create(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)
    code = (body.get("code") or "").strip()
    label = (body.get("label") or "").strip()
    if not code or not label:
        return JSONResponse({"error": "code and label are required"}, status_code=400)
    try:
        variable = prompts_store.create_variable(user["nsid"], code, label, body.get("description", ""))
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse(variable)


async def prompt_variables_delete(request: Request):
    user = _session_user(request)
    if not user:
        return _unauthorized()
    ok, error = prompts_store.delete_variable(user["nsid"], request.path_params["code"])
    if not ok:
        return JSONResponse({"error": error}, status_code=400)
    return JSONResponse({"ok": True})


async def chat_stats(request: Request):
    """Get accumulated stats for a conversation session, plus the active
    model's context_window so the frontend can compute a "context used" %
    from ``last_prompt_tokens`` without a second round trip."""
    user = _session_user(request)
    if not user:
        return _unauthorized()
    conversation_id = request.query_params.get("conversation_id") or ""
    if not conversation_id:
        return JSONResponse({"error": "conversation_id query param required"}, status_code=400)

    stats = store.get_session_stats(user["username"], conversation_id)
    meta = store.get_conversation_meta(user["username"], conversation_id) or {}
    cfg = settings.resolve_cfg(user["nsid"], meta.get("provider") or None, meta.get("model") or None)
    stats["context_window"] = cfg.get("context_window") or loop.DEFAULT_CONTEXT_WINDOW
    return JSONResponse(stats)


def api_routes() -> list[Route]:
    return [
        Route("/api/chat/stream",  endpoint=chat_stream, methods=["POST"]),
        Route("/api/chat/cancel",  endpoint=chat_cancel, methods=["POST"]),
        Route("/api/chat/inject",  endpoint=chat_inject, methods=["POST"]),
        Route("/api/chat/confirm", endpoint=chat_confirm, methods=["POST"]),
        Route("/api/chat/answer",  endpoint=chat_answer, methods=["POST"]),
        Route("/api/chat/conversations", endpoint=chat_conversations),
        Route("/api/chat/conversations/{id}", endpoint=chat_conversation_detail),
        Route("/api/chat/conversations/{id}/llm-calls", endpoint=chat_conversation_llm_calls),
        Route("/api/chat/conversations/{id}/delete", endpoint=chat_conversation_delete, methods=["POST"]),
        Route("/api/chat/conversations/{id}/compact", endpoint=chat_conversation_compact, methods=["POST"]),
        Route("/api/chat/stats",    endpoint=chat_stats),
        Route("/api/llm-settings", endpoint=llm_settings, methods=["GET", "POST"]),
        Route("/api/llm-models",   endpoint=llm_models),
        Route("/api/llm-connection-presets", endpoint=llm_connection_presets),
        Route("/api/llm-connections", endpoint=llm_connections_create, methods=["POST"]),
        Route("/api/llm-connections/{id}/update", endpoint=llm_connections_update, methods=["POST"]),
        Route("/api/llm-connections/{id}/delete", endpoint=llm_connections_delete, methods=["POST"]),
        Route("/api/llm-connections/{id}/model-settings", endpoint=llm_model_settings_update, methods=["POST"]),
        Route("/api/llm-connections/{id}/model-settings/reset", endpoint=llm_model_settings_reset, methods=["POST"]),
        Route("/api/commands",     endpoint=api_commands),
        Route("/api/prompts",            endpoint=prompts_collection, methods=["GET", "POST"]),
        # Must precede "/api/prompts/{id}" — otherwise that route's {id}
        # param would swallow "reset-all" as a (nonexistent) prompt id.
        Route("/api/prompts/reset-all",  endpoint=prompts_reset_all, methods=["POST"]),
        Route("/api/prompts/{id}",       endpoint=prompts_update, methods=["POST"]),
        Route("/api/prompts/{id}/delete", endpoint=prompts_delete, methods=["POST"]),
        Route("/api/prompts/{id}/reset", endpoint=prompts_reset, methods=["POST"]),
        Route("/api/notes",              endpoint=notes_collection, methods=["GET"]),
        Route("/api/notes/{id:int}/delete",  endpoint=notes_delete, methods=["POST"]),
        Route("/api/notes/{id:int}/promote", endpoint=notes_promote, methods=["POST"]),
        Route("/api/prompt-categories",  endpoint=prompt_categories_create, methods=["POST"]),
        Route("/api/prompt-categories/{id}", endpoint=prompt_categories_update, methods=["POST"]),
        Route("/api/prompt-categories/{id}/delete", endpoint=prompt_categories_delete, methods=["POST"]),
        Route("/api/prompt-variables",   endpoint=prompt_variables_create, methods=["POST"]),
        Route("/api/prompt-variables/{code}/delete", endpoint=prompt_variables_delete, methods=["POST"]),
    ]
