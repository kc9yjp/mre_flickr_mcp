"""Group tool definitions and handlers."""

import asyncio
import datetime
import html
import json
import logging
import math
import re
import threading
import time

from mcp.types import TextContent, Tool

import flickr_api
from flickr_api import FlickrAPIError
from db import get_db, table_empty
from text_utils import html_to_text

TOOLS = [
    Tool(
        name="find_groups",
        description=(
            "Search the user's Flickr groups from the local database. Matches keywords against group "
            "name, description, saved research, and AI-generated summary/keywords (see 'sync' with "
            "type='groups'). A group matching any word is returned, best matches first, so later results "
            "may be loosely related. If semantic search is enabled on this server, some result slots go "
            "to thematically similar groups that share no keyword with the query, listed last under a "
            "'Semantically similar groups' heading."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Words to look for, separated by spaces or commas (e.g. 'wildlife sunset macro'). Exact phrases rank higher."},
                "limit": {"type": "integer", "description": "Max results in total, keyword and semantic matches combined (default 25)"},
            },
        },
    ),
    Tool(
        name="set_group_note",
        description=(
            "Set a personal note about a group (e.g. posting limits you've noticed, or a reminder). "
            "Incorporated into the group's AI-generated summary the next time groups are synced."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string", "description": "Flickr group NSID"},
                "note": {"type": "string", "description": "Freeform note text"},
            },
            "required": ["group_id", "note"],
        },
    ),
    Tool(
        name="update_group",
        description=(
            "Save what you've learned about one of the user's groups to the local database (nothing "
            "changes on Flickr). Only the fields you pass are changed. 'research' replaces the saved "
            "research, so read the current text with get_group_info and merge first. Setting summary, "
            "keywords or threshold fields corrects the AI-generated values until the group's name, "
            "description, note or research next changes. A group the user joined on Flickr's website "
            "is added automatically."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string", "description": "Flickr group NSID"},
                "research": {"type": "string", "description": (
                    "Markdown findings: posting limits in practice, what gets accepted, activity, "
                    "top posters. Empty string clears it"
                )},
                "summary": {"type": "string", "description": "Short markdown summary of the group and its rules"},
                "keywords": {"type": "array", "items": {"type": "string"}, "description": "Search keywords (replaces existing)"},
                "is_milestone": {"type": "boolean", "description": "Whether photos need a minimum view/fave count"},
                "fave_min": {"type": ["integer", "null"], "description": "Minimum faves to post, null for none"},
                "view_min": {"type": ["integer", "null"], "description": "Minimum views to post, null for none"},
                "open_subject": {"type": "boolean", "description": "True if any subject is allowed"},
            },
            "required": ["group_id"],
        },
    ),
    Tool(
        name="refresh_groups",
        description=(
            "Quickly re-read the user's joined-groups list from Flickr (~10 seconds), adding groups they "
            "joined and removing ones they left. Works while a sync is running. Use when the user says "
            "they joined or left groups on Flickr; for a single group, get_group_info is enough."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="add_to_group",
        description=(
            "Add a photo to one or more Flickr group pools. "
            "If the daily posting limit is hit for a group, that group's add is queued for automatic "
            "retry — other groups in the list are added normally and unaffected. "
            "Use retry_at to control when a queued retry fires: named times (morning, lunchtime, "
            "afternoon, evening, night, midnight) or HH:MM are resolved in Chicago time. "
            "If the photo/group pair is already waiting in the queue, retry_at updates its schedule. "
            "Set queue=true to skip the immediate Flickr call(s) and schedule the add for a future time — "
            "useful for drip-posting one photo per day. Combine with days_offset to spread adds across days "
            "(e.g. days_offset=2 with retry_at=morning schedules for morning two days from now)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "photo_id": {"type": "string", "description": "Flickr photo ID"},
                "group_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Flickr group NSIDs to add the photo to",
                },
                "retry_at": {
                    "type": "string",
                    "description": (
                        "When to retry if the daily limit is hit, or when to fire if queue=true. "
                        "Named times: morning (8am), lunchtime (12pm), afternoon (2pm), evening (6pm), "
                        "night (9pm), midnight. Or HH:MM (24h, Chicago time). Defaults to 5pm CT."
                    ),
                },
                "queue": {
                    "type": "boolean",
                    "description": (
                        "If true, skip the immediate Flickr API call and schedule the add for a future time. "
                        "Use with retry_at and days_offset for drip-posting across multiple days."
                    ),
                },
                "days_offset": {
                    "type": "integer",
                    "description": (
                        "Number of days from today to schedule the add (default 0 = today/tomorrow as needed). "
                        "Use with queue=true to spread adds: days_offset=1 = tomorrow, days_offset=2 = day after, etc."
                    ),
                },
            },
            "required": ["photo_id", "group_ids"],
        },
    ),
    Tool(
        name="remove_from_group",
        description="Remove a photo from a Flickr group pool.",
        inputSchema={
            "type": "object",
            "properties": {
                "photo_id": {"type": "string", "description": "Flickr photo ID"},
                "group_id": {"type": "string", "description": "Flickr group NSID"},
            },
            "required": ["photo_id", "group_id"],
        },
    ),
    Tool(
        name="join_group",
        description=(
            "Join a public Flickr group and save it to the local database. Reports whether membership "
            "actually took effect: groups with rules to accept or admin approval may need the user to "
            "finish on Flickr's website."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string", "description": "Flickr group NSID"},
                "accept_rules": {"type": "boolean", "description": (
                    "Set true only after showing the user the group's rules (see get_group_info) "
                    "and getting their agreement"
                )},
            },
            "required": ["group_id"],
        },
    ),
    Tool(
        name="leave_group",
        description=(
            "Leave a Flickr group you have joined. Also deletes it from the local database, including "
            "its note and saved research, and cancels its queued photo adds."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string", "description": "Flickr group NSID"},
            },
            "required": ["group_id"],
        },
    ),
    Tool(
        name="get_group_photos",
        description="List photos in a Flickr group pool.",
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string", "description": "Flickr group NSID"},
                "limit":    {"type": "integer", "description": "Max photos (default 50)"},
                "page":     {"type": "integer", "description": "Page number (default 1)"},
            },
            "required": ["group_id"],
        },
    ),
    Tool(
        name="search_all_groups",
        description="Search all Flickr groups (not just ones you've joined) by keyword.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword to search"},
                "limit": {"type": "integer", "description": "Max results (default 20)"},
            },
            "required": ["query"],
        },
    ),
    Tool(
        name="get_group_info",
        description=(
            "Fetch live info for any Flickr group by ID — name, description, rules, "
            "member count, and pool (photo) count — whether or not you've joined it. "
            "Also reports live from Flickr whether you're a member (updating the local database to "
            "match), posting limits, moderation, and any saved note/research. Use this for groups "
            "encountered outside your own joined-groups list, e.g. a group a photo you "
            "don't own belongs to."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string", "description": "Flickr group NSID"},
            },
            "required": ["group_id"],
        },
    ),
    Tool(
        name="get_photo_contexts",
        description="Return all group pools and albums a photo currently belongs to. Use this before add_to_group to skip groups the photo is already in.",
        inputSchema={
            "type": "object",
            "properties": {
                "photo_id":  {"type": "string",  "description": "Flickr photo ID"},
                "force_api": {"type": "boolean", "description": "Skip local DB and fetch live from Flickr API (default false)"},
            },
            "required": ["photo_id"],
        },
    ),
    Tool(
        name="get_threshold_groups",
        description=(
            "List joined groups that require a minimum fave or view count to post in, "
            "sorted by that threshold. Use metric='faves' for groups with a fave_min "
            "requirement or metric='views' for groups with a view_min requirement."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "metric": {"type": "string", "enum": ["faves", "views"], "description": "Which threshold to list: faves or views"},
                "order":  {"type": "string", "enum": ["asc", "desc"], "default": "asc", "description": "Sort order by threshold minimum (default: lowest first)"},
            },
            "required": ["metric"],
        },
    ),
    Tool(
        name="get_group_stats",
        description="Show how many of your photos are in each group you've joined, ranked by photo count. Requires groups sync to have run.",
        inputSchema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max groups to return (default 20)"},
            },
        },
    ),
    Tool(
        name="get_photo_group_count",
        description="List your photos ranked by how many groups they belong to. Useful for finding well-distributed or under-distributed photos. Requires groups sync to have run.",
        inputSchema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max photos to return (default 20)"},
            },
        },
    ),
    Tool(
        name="get_group_queue",
        description=(
            "Show status of the pending group-add queue. "
            "Returns counts for waiting, success, and error states, plus details of waiting and errored items. "
            "Also flushes any waiting items whose retry window has passed."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        name="remove_from_queue",
        description="Remove a waiting item from the group-add queue by photo ID and group ID.",
        inputSchema={
            "type": "object",
            "properties": {
                "photo_id": {"type": "string", "description": "Flickr photo ID"},
                "group_id": {"type": "string", "description": "Flickr group NSID"},
            },
            "required": ["photo_id", "group_id"],
        },
    ),
]


# Columns _format_groups_markdown() renders — shared by the keyword search and
# the optional vector-search path so both return identically shaped rows.
_GROUP_COLUMNS = (
    "id, name, members, pool_count, description, summary_md, "
    "is_milestone, fave_min, view_min, open_subject, user_note, "
    "research_md, research_updated_at"
)


_SEARCH_COLUMNS = ("description", "ai_keywords", "summary_md", "research_md")  # plus name, weighted higher

# Too common to say anything about a group ("and" alone matches most of them).
_STOPWORDS = frozenset(
    "a an and are as at be by for from in is it of on or the to with".split()
)


def _search_variants(text: str) -> set[str]:
    """Lowercased forms of *text* to look for: as typed, and with
    hyphens/underscores as spaces and other punctuation removed."""
    text = text.strip().lower()
    normalized = re.sub(r"[^\w\s]", "", re.sub(r"[-_]", " ", text)).strip()
    return {v for v in (text, normalized) if v}


def _match_quality(variants: set[str], text: str) -> float:
    """1.0 for a whole-word hit, 0.8 at the start of a word (barn → barns),
    0.1 inside one (red → featured), 0 for none."""
    best = 0.0
    for v in variants:
        if v not in text:
            continue
        if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", text):
            return 1.0
        best = max(best, 0.8 if re.search(rf"(?<!\w){re.escape(v)}", text) else 0.1)
    return best


def _rank_groups(rows, query: str) -> list:
    """Groups matching any word of *query*, most relevant first.

    Any one word is enough to match (recall over precision), so ranking does
    the work of keeping good hits on top: rarer words count for more than ones
    in half the groups, the name counts for more than other text, and a whole
    phrase counts extra. An empty query returns everything, largest first.
    """
    by_size = sorted(rows, key=lambda r: -(r["members"] or 0))
    words = {w: _search_variants(w) for w in re.split(r"[\s,]+", query.lower()) if w}
    words = {w: v for w, v in words.items() if w not in _STOPWORDS} or words
    if not words:
        return by_size
    phrases = [_search_variants(p) for p in query.split(",") if len(p.split()) > 1]

    texts = [
        (html.unescape(r["name"] or "").lower(),
         html.unescape("\n".join(r[c] or "" for c in _SEARCH_COLUMNS)).lower())
        for r in by_size
    ]
    scores = [0.0] * len(by_size)
    for variants in words.values():
        qualities = [3 * _match_quality(variants, name) + _match_quality(variants, body) for name, body in texts]
        # Count only word-level hits, so "red" isn't judged common for
        # appearing inside "featured".
        hits = sum(q >= 0.8 for q in qualities)
        weight = math.log(1 + len(by_size) / max(hits, 1))
        for i, quality in enumerate(qualities):
            scores[i] += weight * quality
    for variants in phrases:
        for i, (name, body) in enumerate(texts):
            if scores[i]:
                scores[i] *= 1 + _match_quality(variants, name) + _match_quality(variants, body)

    order = sorted((i for i, score in enumerate(scores) if score), key=lambda i: -scores[i])
    return [by_size[i] for i in order]


async def _find_groups(args):
    import vector_search

    query = args.get("query") or ""
    limit = int(args.get("limit", 25))

    # Ranked in Python rather than SQL: the table holds one user's joined
    # groups, so reading it whole is cheap.
    with get_db() as conn:
        all_rows = conn.execute(f"SELECT {_GROUP_COLUMNS}, ai_keywords FROM groups").fetchall()
    groups_empty = not all_rows
    matches = _rank_groups(all_rows, query)

    # Optional second retrieval path — off by default, see vector_search.py.
    # Semantic hits are budgeted out of the caller's `limit` rather than added
    # on top of it, so the response never exceeds the size that was asked for.
    # A fifth of it is held back for them, since matching on any word would
    # otherwise nearly always fill the whole limit; unused slots go back to
    # keyword matches.
    reserved = limit // 5 if query.strip() and vector_search.enabled() else 0
    rows = matches[:max(limit - reserved, 0)]
    semantic_rows = await _vector_group_matches(
        query, limit - len(rows), {r["id"] for r in matches}
    )
    rows = matches[:max(limit - len(semantic_rows), 0)]

    if not rows and not semantic_rows:
        if groups_empty:
            return [TextContent(type="text", text="No groups found. Run 'sync groups' first via the web UI or the sync tool.")]
        return [TextContent(type="text", text=f"No groups match '{query}'.")]

    text = _format_groups_markdown(rows) if rows else ""
    if semantic_rows:
        # Keyword matches first (they're literal, so the caller can trust
        # them), semantic ones after under their own heading so it's obvious
        # why a group with no shared words is in the list.
        heading = "_Semantically similar groups (no keyword match):_"
        semantic_text = f"{heading}\n\n{_format_groups_markdown(semantic_rows)}"
        text = f"{text}\n\n---\n\n{semantic_text}" if text else semantic_text
    return [TextContent(type="text", text=text)]


async def _vector_group_matches(query: str, budget: int, exclude_ids: set[str]):
    """Up to *budget* semantic matches for *query*, minus the group ids the
    keyword search already found.

    Returns an empty list when the optional vector-search feature is off (the
    default), and also when it's on but the vector store or embedding backend
    can't be reached — that's logged and swallowed rather than failing the
    tool, since the keyword results are still worth returning.
    """
    import vector_search

    if budget <= 0 or not vector_search.enabled():
        return []

    from db import _current_user
    user = _current_user.get() or {}
    nsid, username = user.get("nsid"), user.get("username")

    try:
        # Both the embedding HTTP call and the Chroma query are blocking, so
        # they run off the event loop.
        #
        # Ask for `budget + len(exclude_ids)` neighbours, not `budget`: literal
        # keyword matches are usually also the *nearest* vectors, so asking for
        # only `budget` would see most of them filtered out below and return
        # fewer semantic groups than the budget allows — often none.
        #
        # exclude_ids holds every keyword match, including those cut by limit,
        # so nothing under the semantic heading shares a word with the query.
        hits = await asyncio.to_thread(
            vector_search.search_group_ids, query, budget + len(exclude_ids), nsid, username
        )
    except Exception as e:
        logging.warning("find_groups: vector search failed for %s: %s", nsid or "unknown user", e)
        return []

    ids = [gid for gid, _distance in hits if gid not in exclude_ids][:budget]
    if not ids:
        return []

    with get_db() as conn:
        placeholders = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT {_GROUP_COLUMNS} FROM groups WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    # Preserve nearest-first order, and drop any id the vector store still
    # holds for a group that's no longer in the local cache (e.g. a group left
    # since the last sync).
    by_id = {r["id"]: r for r in rows}
    return [by_id[gid] for gid in ids if gid in by_id]


_RESEARCH_PREVIEW_CHARS = 300


def _fmt_date(ts) -> str | None:
    """Unix timestamp as a YYYY-MM-DD (UTC) date, or None if unset."""
    return datetime.datetime.fromtimestamp(ts, datetime.UTC).strftime("%Y-%m-%d") if ts else None


def _format_groups_markdown(rows) -> str:
    """Render group rows as a markdown listing, one section per group,
    each headed by the group id so it can be passed straight to
    add_to_group/remove_from_group without a further lookup."""
    sections = []
    for r in rows:
        lines = [f"## {r['name']} (`{r['id']}`)"]
        lines.append(f"- Members: {r['members']} · Pool: {r['pool_count']}")

        flags = []
        if r["is_milestone"]:
            flags.append("milestone group")
        if r["fave_min"] is not None:
            flags.append(f"min faves: {r['fave_min']}")
        if r["view_min"] is not None:
            flags.append(f"min views: {r['view_min']}")
        if r["open_subject"] is not None:
            flags.append("open subject" if r["open_subject"] else "themed subject")
        if flags:
            lines.append(f"- {' · '.join(flags)}")

        if r["user_note"]:
            lines.append(f"- Your note: {r['user_note']}")
        if r["research_md"]:
            # Listings can hold dozens of groups; get_group_info has the full text.
            text = " ".join(r["research_md"].split())
            if len(text) > _RESEARCH_PREVIEW_CHARS:
                text = text[:_RESEARCH_PREVIEW_CHARS].rstrip() + "… (full text: get_group_info)"
            lines.append(f"- Research ({_fmt_date(r['research_updated_at'])}): {text}")

        if r["summary_md"]:
            lines.append("")
            lines.append(r["summary_md"])
        elif r["description"]:
            # No AI summary yet (e.g. group just synced) — fall back to the
            # raw Flickr description, which comes back as HTML.
            lines.append("")
            lines.append(html_to_text(r["description"]))

        sections.append("\n".join(lines))
    return "\n\n".join(sections)


async def _set_group_note(args):
    group_id = args["group_id"]
    note = args["note"]
    with get_db() as conn:
        updated = conn.execute(
            "UPDATE groups SET user_note=?, needs_summary=1 WHERE id=?",
            (note, group_id),
        ).rowcount
    if not updated:
        return [TextContent(type="text", text=f"Group {group_id} not found in local database.")]
    return [TextContent(type="text", text=(
        f"Note saved for group {group_id}. It will be incorporated into the group's AI summary "
        "the next time groups are synced."
    ))]


def _delete_local_group(conn, group_id: str) -> None:
    conn.execute("DELETE FROM photo_groups WHERE group_id=?", (group_id,))
    conn.execute("DELETE FROM groups WHERE id=?", (group_id,))


def _reconcile_group(conn, group_id: str, group: dict) -> bool:
    """Make the local row match a live flickr.groups.getInfo *group*.

    Fetch *group* with ``fresh=True``: this deletes the row, note and research
    of a group the user isn't in, so it must not act on a cached answer.

    Users often join or leave on Flickr's website, so the local table can be
    hours behind; Flickr's ``is_member`` flag is authoritative. Returns
    whether the user is a member. Without the flag, the local row decides
    and nothing is written.
    """
    local = conn.execute("SELECT 1 FROM groups WHERE id=?", (group_id,)).fetchone() is not None
    if group.get("is_member") is None:
        return local
    member = bool(int(flickr_api.field(group["is_member"], 0) or 0))
    if member and not local:
        conn.execute(
            "INSERT OR IGNORE INTO groups (id, name, members, pool_count, description, synced_at, needs_summary) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            (
                group_id,
                flickr_api.field(group.get("name"), ""),
                int(flickr_api.field(group.get("members"), 0) or 0),
                int(flickr_api.field(group.get("pool_count"), 0) or 0),
                flickr_api.field(group.get("description"), "")[:2000],
                int(time.time()),
            ),
        )
        logging.info("Group %s added to the local database (now a member)", group_id)
    elif local and not member:
        _delete_local_group(conn, group_id)
        logging.info("Group %s removed from the local database (no longer a member)", group_id)
    return member


def group_info_payload(conn, group_id: str, group: dict) -> dict:
    """Describe a live getInfo *group* plus the user's saved data for it.

    Shared by the get_group_info tool and the Workbench's group endpoint.
    Reconciles local membership as a side effect.
    """
    joined = _reconcile_group(conn, group_id, group)
    saved = conn.execute(
        "SELECT user_note, research_md, research_updated_at FROM groups WHERE id = ?", (group_id,)
    ).fetchone()
    return {
        "id":          group_id,
        "name":        flickr_api.field(group.get("name"), ""),
        "description": flickr_api.field(group.get("description"), ""),
        "rules":       flickr_api.field(group.get("rules"), ""),
        "members":     int(flickr_api.field(group.get("members"), 0) or 0),
        "pool_count":  int(flickr_api.field(group.get("pool_count"), 0) or 0),
        "url":         f"https://www.flickr.com/groups/{group_id}/",
        "joined":      joined,
        "moderated":       bool(group.get("ispoolmoderated")),
        "invitation_only": bool(group.get("invitation_only")),
        "posting_limit":   group.get("throttle"),
        "your_note":   saved["user_note"] if saved else None,
        "research":    saved["research_md"] if saved else None,
        "research_updated": _fmt_date(saved["research_updated_at"]) if saved else None,
    }


async def _update_group(args):
    group_id = args["group_id"]
    now = int(time.time())
    fields: dict = {}
    if "research" in args:
        research = (args["research"] or "").strip()
        fields["research_md"] = research or None
        fields["research_updated_at"] = now if research else None

    curated: dict = {}
    if "summary" in args:
        curated["summary_md"] = args["summary"]
    if "keywords" in args:
        keywords = args["keywords"] or []
        curated["ai_keywords"] = keywords if isinstance(keywords, str) else " ".join(str(k) for k in keywords)
    for key in ("is_milestone", "open_subject"):
        if key in args:
            curated[key] = None if args[key] is None else int(bool(args[key]))
    for key in ("fave_min", "view_min"):
        if key in args:
            curated[key] = None if args[key] is None else int(args[key])

    if not fields and not curated:
        return [TextContent(type="text", text="Nothing to update — pass research, summary, keywords or a threshold field.")]

    with get_db() as conn:
        row = conn.execute("SELECT summary_md FROM groups WHERE id=?", (group_id,)).fetchone()
    if row is None:
        # Not cached: the user may have just joined on Flickr's website.
        try:
            data = flickr_api._api_get("flickr.groups.getInfo", {"group_id": group_id}, fresh=True)
        except FlickrAPIError as e:
            return [TextContent(type="text", text=f"Group {group_id} not found ({e.flickr_message}).")]
        with get_db() as conn:
            if not _reconcile_group(conn, group_id, data.get("group", {})):
                return [TextContent(type="text", text=f"Group {group_id} was not updated: Flickr says you're not a member.")]

    if curated:
        fields.update(curated)
    # Values written here come from a better-informed client than the sync
    # model, so don't let it overwrite them — unless there's no summary at
    # all yet. Research on its own is new input for the summary instead.
    has_summary = bool(curated.get("summary_md") or (row and row["summary_md"]))
    if curated and has_summary:
        fields["needs_summary"] = 0
        fields["summary_generated_at"] = now
        note = "The AI summary won't be regenerated until the group's details change."
    else:
        fields["needs_summary"] = 1
        note = "The AI summary will be regenerated at the next full groups sync."
    with get_db() as conn:
        # Column names come from the fixed keys above, never from the caller.
        conn.execute(
            f"UPDATE groups SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
            (*fields.values(), group_id),
        )
    changed = ", ".join(k for k in args if k != "group_id")
    return [TextContent(type="text", text=f"Updated group {group_id} ({changed}). {note}")]


def refresh_group_list(conn) -> tuple[list[str], list[str]]:
    """Re-read the joined-groups list; returns (added, removed) group labels.

    The cheap first step of a full groups sync, without the per-group calls
    that make one take many minutes.
    """
    from flickr_sync import sync_groups

    def snapshot():
        return {r["id"]: f"{r['name']} ({r['id']})" for r in conn.execute("SELECT id, name FROM groups")}

    before = snapshot()
    try:
        sync_groups(conn, log=lambda line: logging.info("[group refresh] %s", line.strip()))
    except SystemExit:
        # sync_groups is shared with the CLI scripts, which exit on API errors.
        raise RuntimeError("Could not fetch the group list from Flickr — see the server log.") from None
    after = snapshot()
    return (
        [label for gid, label in after.items() if gid not in before],
        [label for gid, label in before.items() if gid not in after],
    )


async def _refresh_groups(args):
    with get_db() as conn:
        added, removed = refresh_group_list(conn)
        total = conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
    lines = [f"Group list refreshed: {total} groups."]
    if added:
        lines.append("Added: " + "; ".join(added))
    if removed:
        lines.append("Removed: " + "; ".join(removed))
    if not added and not removed:
        lines.append("No changes.")
    return [TextContent(type="text", text="\n".join(lines))]


# TODO: read _RETRY_TZ from DB settings key "group_queue_retry_tz" (see db.SETTINGS_DEFAULTS)
_RETRY_TZ = "America/Chicago"

_NAMED_TIMES: dict[str, tuple[int, int]] = {
    "midnight":  (0,  0),
    "morning":   (8,  0),
    "lunchtime": (12, 0),
    "lunch":     (12, 0),
    "afternoon": (14, 0),
    "evening":   (18, 0),
    "night":     (21, 0),
}


def _next_midnight_utc() -> int:
    """Unix timestamp for the start of tomorrow UTC."""
    now = datetime.datetime.now(datetime.timezone.utc)
    tomorrow = (now + datetime.timedelta(days=1)).date()
    return int(datetime.datetime(tomorrow.year, tomorrow.month, tomorrow.day,
                                 tzinfo=datetime.timezone.utc).timestamp())


def _parse_retry_time(retry_at: str | None, days_offset: int = 0) -> int:
    """Convert a named time or HH:MM string to a UTC Unix timestamp.

    Times are resolved in Chicago time (_RETRY_TZ).  If *days_offset* is 0 and
    the target time has already passed today, the next day's instance is used.
    If *days_offset* > 0, the result is always that many days from today at the
    given time (regardless of whether it has passed today).  Defaults to 5pm
    Chicago time when *retry_at* is None; falls back to next midnight UTC for
    unrecognised strings.
    """
    if retry_at is None:
        # TODO: read default from DB settings key "group_queue_default_retry" (see db.SETTINGS_DEFAULTS)
        return _parse_retry_time("17:00", days_offset)

    from zoneinfo import ZoneInfo
    tz = ZoneInfo(_RETRY_TZ)
    now_local = datetime.datetime.now(tz)
    token = retry_at.lower().strip()

    hour, minute = _NAMED_TIMES.get(token, (None, None))

    if hour is None and ":" in token:
        try:
            h, m = token.split(":", 1)
            hour, minute = int(h), int(m)
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                return _next_midnight_utc()
        except ValueError:
            return _next_midnight_utc()

    if hour is None:
        return _next_midnight_utc()

    candidate = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if days_offset > 0:
        candidate += datetime.timedelta(days=days_offset)
    elif candidate <= now_local:
        candidate += datetime.timedelta(days=1)
    return int(candidate.timestamp())


def _fmt_chicago(ts: int) -> str:
    """Format a Unix timestamp as a human-readable Chicago local time."""
    from zoneinfo import ZoneInfo
    dt = datetime.datetime.fromtimestamp(ts, ZoneInfo(_RETRY_TZ))
    return dt.strftime("%Y-%m-%d %I:%M %p CT")


# flickr.groups.pools.add error code, per Flickr's API docs: "Group limit
# reached — the group throttle limit is currently reached; try again later."
# This is the one retryable case (a per-group daily pool-add quota that
# resets) — every other code (group/photo not found, blacklisted, already
# in the group, permissions) is a permanent failure and must not be queued.
_GROUP_THROTTLE_ERROR_CODE = 5

# Moderated groups answer flickr.groups.pools.add with code 6 ("Added to
# pending queue") or 7 ("Already in pending queue"). Flickr reports these as
# errors, but the submission went through — it's just awaiting the group
# admins' approval — so they're recorded as successes with this note.
_GROUP_PENDING_CODES = frozenset({6, 7})
GROUP_PENDING_NOTE = "Awaiting approval by the group's admins (in the pool's pending queue)."

# Code 3 ("Photo already in pool"): the goal — photo in the pool — is already
# met, so it's a success too (and the membership is recorded locally).
_GROUP_ALREADY_IN_POOL_CODE = 3
GROUP_ALREADY_IN_POOL_NOTE = "Already in this group's pool."


_flush_locks: dict[tuple[str, str], threading.Lock] = {}


def flush_lock(conn, queue: str) -> threading.Lock:
    """Lock allowing one flush at a time of *queue* in this user's database.

    The background loop, tools and Workbench can all flush at once, and two
    that read the same waiting row would both send it to Flickr. Commits
    first, since waiting while holding the database write lock would block
    the flush being waited for.
    """
    conn.commit()
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    return _flush_locks.setdefault((path, queue), threading.Lock())


def _flush_group_queue(conn, force: bool = False, item_id: int | None = None) -> list[dict]:
    """Process waiting queue items whose retry_after has passed.

    When *force* is True, all waiting items are retried regardless of schedule;
    *item_id* limits the run to that one waiting row (implies force).
    Returns a list of result dicts.
    """
    with flush_lock(conn, "group_adds"):
        return _flush_group_queue_locked(conn, force, item_id)


def _flush_group_queue_locked(conn, force: bool, item_id: int | None) -> list[dict]:
    now = int(time.time())
    if item_id is not None:
        rows = conn.execute(
            "SELECT id, photo_id, group_id FROM pending_group_adds WHERE status='waiting' AND id=?",
            (item_id,),
        ).fetchall()
    elif force:
        rows = conn.execute(
            "SELECT id, photo_id, group_id FROM pending_group_adds WHERE status='waiting'",
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, photo_id, group_id FROM pending_group_adds WHERE status='waiting' AND retry_after <= ?",
            (now,),
        ).fetchall()
    flushed = []
    for row in rows:
        # Save the previous item now: syncs may be writing to this database,
        # so the write lock must not be held across a Flickr call.
        conn.commit()
        try:
            flickr_api._api_post("flickr.groups.pools.add",
                                 {"photo_id": row["photo_id"], "group_id": row["group_id"]})
            conn.execute(
                "UPDATE pending_group_adds SET status='success', completed_at=? WHERE id=?",
                (now, row["id"]),
            )
            conn.execute(
                "INSERT OR IGNORE INTO photo_groups (photo_id, group_id) VALUES (?, ?)",
                (row["photo_id"], row["group_id"]),
            )
            flushed.append({"photo_id": row["photo_id"], "group_id": row["group_id"], "result": "success"})
        except FlickrAPIError as e:
            if e.code in _GROUP_PENDING_CODES:
                conn.execute(
                    "UPDATE pending_group_adds SET status='success', error_msg=?, completed_at=? WHERE id=?",
                    (GROUP_PENDING_NOTE, now, row["id"]),
                )
                flushed.append({"photo_id": row["photo_id"], "group_id": row["group_id"], "result": "pending_approval"})
            elif e.code == _GROUP_ALREADY_IN_POOL_CODE:
                conn.execute(
                    "UPDATE pending_group_adds SET status='success', error_msg=?, completed_at=? WHERE id=?",
                    (GROUP_ALREADY_IN_POOL_NOTE, now, row["id"]),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO photo_groups (photo_id, group_id) VALUES (?, ?)",
                    (row["photo_id"], row["group_id"]),
                )
                flushed.append({"photo_id": row["photo_id"], "group_id": row["group_id"], "result": "already_in_pool"})
            elif e.code == _GROUP_THROTTLE_ERROR_CODE:
                conn.execute(
                    "UPDATE pending_group_adds SET retry_after=? WHERE id=?",
                    (_next_midnight_utc(), row["id"]),
                )
                flushed.append({"photo_id": row["photo_id"], "group_id": row["group_id"], "result": "still_limited"})
            else:
                conn.execute(
                    "UPDATE pending_group_adds SET status='error', error_msg=?, completed_at=? WHERE id=?",
                    (e.flickr_message, now, row["id"]),
                )
                flushed.append({"photo_id": row["photo_id"], "group_id": row["group_id"],
                                "result": f"error: {e.flickr_message}"})
        except RuntimeError as e:
            logging.exception("Unexpected error flushing queue item photo=%s group=%s", row["photo_id"], row["group_id"])
            conn.execute(
                "UPDATE pending_group_adds SET status='error', error_msg=?, completed_at=? WHERE id=?",
                (str(e), now, row["id"]),
            )
            flushed.append({"photo_id": row["photo_id"], "group_id": row["group_id"], "result": f"error: {e}"})
    conn.commit()
    return flushed


def _queue_group_add(conn, photo_id: str, group_id: str, retry_at_str, days_offset: int) -> tuple[str, int]:
    """Insert or reschedule a pending_group_adds row. Returns (action, retry_after)."""
    retry_after = _parse_retry_time(retry_at_str, days_offset)
    existing = conn.execute(
        "SELECT id FROM pending_group_adds WHERE photo_id=? AND group_id=? AND status='waiting'",
        (photo_id, group_id),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE pending_group_adds SET retry_after=? WHERE id=?",
            (retry_after, existing["id"]),
        )
        return "rescheduled", retry_after
    conn.execute(
        "INSERT INTO pending_group_adds (photo_id, group_id, status, retry_after, queued_at) "
        "VALUES (?, ?, 'waiting', ?, ?)",
        (photo_id, group_id, retry_after, int(time.time())),
    )
    return "queued", retry_after


def _add_photo_to_one_group(conn, photo_id: str, group_id: str, retry_at_str, queue_immediately: bool, days_offset: int) -> str:
    """Add *photo_id* to a single *group_id*, returning a human-readable result line.

    Errors other than the daily throttle are reported per-group rather than
    raised, so one bad group in a list doesn't abort the rest of the batch.
    """
    if queue_immediately:
        action, retry_after = _queue_group_add(conn, photo_id, group_id, retry_at_str, days_offset)
        eta = _fmt_chicago(retry_after)
        return f"Photo {photo_id} {action} for group {group_id} — scheduled for {eta}."

    try:
        flickr_api._api_post("flickr.groups.pools.add", {"photo_id": photo_id, "group_id": group_id})
        conn.execute(
            "INSERT OR IGNORE INTO photo_groups (photo_id, group_id) VALUES (?, ?)",
            (photo_id, group_id),
        )
        return f"Photo {photo_id} added to group {group_id}."
    except FlickrAPIError as e:
        if e.code in _GROUP_PENDING_CODES:
            return (
                f"Photo {photo_id} submitted to group {group_id} — it's in the group's pending queue, "
                "awaiting the admins' approval."
            )
        if e.code == _GROUP_ALREADY_IN_POOL_CODE:
            conn.execute(
                "INSERT OR IGNORE INTO photo_groups (photo_id, group_id) VALUES (?, ?)",
                (photo_id, group_id),
            )
            return f"Photo {photo_id} is already in group {group_id}'s pool — nothing to do."
        if e.code == _GROUP_THROTTLE_ERROR_CODE:
            action, retry_after = _queue_group_add(conn, photo_id, group_id, retry_at_str, days_offset)
            eta = _fmt_chicago(retry_after)
            return (
                f"Daily posting limit reached for group {group_id}. "
                f"{action.capitalize()} for retry at {eta}."
            )
        logging.warning("add_to_group: failed to add photo %s to group %s: %s", photo_id, group_id, e.flickr_message)
        return f"Photo {photo_id} NOT added to group {group_id}: {e.flickr_message}"


async def _add_to_group(args):
    photo_id = args["photo_id"]
    group_ids = args["group_ids"]
    if isinstance(group_ids, str):
        group_ids = [group_ids]
    retry_at_str = args.get("retry_at")
    queue_immediately = bool(args.get("queue", False))
    days_offset = int(args.get("days_offset", 0))

    with get_db() as conn:
        _flush_group_queue(conn)
        results = []
        for group_id in group_ids:
            results.append(
                _add_photo_to_one_group(conn, photo_id, group_id, retry_at_str, queue_immediately, days_offset)
            )
            # Don't hold the write lock across the next group's Flickr call.
            conn.commit()

    return [TextContent(type="text", text="\n".join(results))]


async def _remove_from_group(args):
    flickr_api._api_post("flickr.groups.pools.remove", {"photo_id": args["photo_id"], "group_id": args["group_id"]})
    with get_db() as conn:
        conn.execute(
            "DELETE FROM photo_groups WHERE photo_id=? AND group_id=?",
            (args["photo_id"], args["group_id"]),
        )
    return [TextContent(type="text", text=f"Photo {args['photo_id']} removed from group {args['group_id']}.")]


async def _join_group(args):
    group_id = args["group_id"]
    url = f"https://www.flickr.com/groups/{group_id}/"
    params = {"group_id": group_id}
    if args.get("accept_rules"):
        params["accept_rules"] = "1"
    error = None
    try:
        flickr_api._api_post("flickr.groups.join", params)
    except FlickrAPIError as e:
        error = e.flickr_message
        logging.warning("join_group: Flickr refused group %s: %s", group_id, error)

    # Accepting the request doesn't guarantee membership (rules, approval),
    # and a refusal can mean the user is already in, so ask Flickr.
    try:
        group = flickr_api._api_get("flickr.groups.getInfo", {"group_id": group_id}, fresh=True).get("group", {})
        with get_db() as conn:
            member = _reconcile_group(conn, group_id, group)
    except RuntimeError as e:
        logging.warning("join_group: could not confirm membership of %s: %s", group_id, e)
        if error:
            return [TextContent(type="text", text=f"Could not join group {group_id}: {error}")]
        return [TextContent(type="text", text=(
            f"Flickr accepted the request to join group {group_id}, but membership couldn't be confirmed. "
            "Check with get_group_info."
        ))]
    if member:
        return [TextContent(type="text", text=f"Joined group {group_id}.")]
    reason = f"Flickr said: {error}" if error else "Flickr accepted the request, but you're not a member yet"
    text = (
        f"Not a member of group {group_id}. {reason}. It may need its rules accepted or an admin's "
        f"approval; the user can finish at {url}. After that, get_group_info will pick up the membership."
    )
    rules = html_to_text(flickr_api.field(group.get("rules"), ""))
    if rules:
        text += f"\n\nGroup rules:\n{rules}"
    return [TextContent(type="text", text=text)]


async def _leave_group(args):
    group_id = args["group_id"]
    flickr_api._api_post("flickr.groups.leave", {"group_id": group_id})
    with get_db() as conn:
        _delete_local_group(conn, group_id)
        cancelled = conn.execute(
            "DELETE FROM pending_group_adds WHERE group_id=? AND status='waiting'", (group_id,)
        ).rowcount
    text = f"Left group {group_id}."
    if cancelled:
        text += f" Cancelled {cancelled} queued photo add(s)."
    return [TextContent(type="text", text=text)]


async def _get_group_photos(args):
    group_id = args["group_id"]
    limit = int(args.get("limit", 50))
    page = int(args.get("page", 1))
    data = flickr_api._api_get("flickr.groups.pools.getPhotos", {
        "group_id": group_id,
        "per_page": str(limit),
        "page":     str(page),
        "extras":   "views,date_taken",
    })
    container = data.get("photos", {})
    photos = container.get("photo", [])
    return [TextContent(type="text", text=json.dumps({
        "total": container.get("total", 0),
        "page":  page,
        "photos": [{"id": p["id"], "title": p.get("title", ""), "owner": p.get("owner", ""),
                    "url": f"https://www.flickr.com/photos/{p.get('owner', '')}/{p['id']}/"}
                   for p in photos],
    }, indent=2))]


async def _search_all_groups(args):
    query = args["query"]
    limit = int(args.get("limit", 20))
    data = flickr_api._api_get("flickr.groups.search", {"text": query, "per_page": str(limit)})
    groups = data.get("groups", {}).get("group", [])
    return [TextContent(type="text", text=json.dumps([{
        "nsid":       g.get("nsid", ""),
        "name":       g.get("name", ""),
        "members":    g.get("members", 0),
        "pool_count": g.get("pool_count", 0),
        "url":        f"https://www.flickr.com/groups/{g.get('nsid', '')}/",
    } for g in groups], indent=2))]


async def _get_group_info(args):
    group_id = args["group_id"]
    try:
        data = flickr_api._api_get("flickr.groups.getInfo", {"group_id": group_id}, fresh=True)
    except FlickrAPIError as e:
        return [TextContent(type="text", text=f"Group {group_id} not found ({e.flickr_message}).")]
    group = data.get("group", {})
    with get_db() as conn:
        payload = group_info_payload(conn, group_id, group)
    return [TextContent(type="text", text=json.dumps(payload, indent=2))]


async def _get_photo_contexts(args):
    photo_id = args["photo_id"]
    force_api = args.get("force_api", False)
    with get_db() as conn:
        # photo_groups only ever maps the caller's OWN photo ids to group ids
        # (see the schema comment on that table), so the local fast path must
        # never be trusted for a photo that isn't in the caller's own library
        # — otherwise every group pool/contact photo silently comes back with
        # an empty group_pools list instead of falling back to the live API.
        is_own = conn.execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone() is not None
        synced = conn.execute(
            "SELECT COUNT(*) FROM sync_log WHERE type='groups'"
        ).fetchone()[0] > 0
        if is_own and synced and not force_api:
            rows = conn.execute(
                "SELECT g.id, g.name FROM photo_groups pg "
                "JOIN groups g ON pg.group_id = g.id WHERE pg.photo_id = ?",
                (photo_id,),
            ).fetchall()
            # photo-album membership isn't tracked locally yet — fetch from API
            albums_error = None
            try:
                api_data = flickr_api._api_get("flickr.photos.getAllContexts", {"photo_id": photo_id})
                sets = [{"id": s["id"], "title": s.get("title", "")} for s in api_data.get("set", [])]
            except RuntimeError as e:
                logging.warning("get_photo_contexts: failed to fetch album contexts for photo %s: %s", photo_id, e)
                sets = []
                albums_error = f"Album lookup failed ({e}); 'albums' does NOT mean the photo is in no albums."
            payload = {
                "photo_id":    photo_id,
                "source":      "local_db",
                "group_pools": [{"id": r["id"], "title": r["name"]} for r in rows],
                "albums":      sets,
            }
            if albums_error:
                payload["albums_error"] = albums_error
            return [TextContent(type="text", text=json.dumps(payload, indent=2))]
    # No local data yet — fall back to API for everything
    data = flickr_api._api_get("flickr.photos.getAllContexts", {"photo_id": photo_id})
    pools = [{"id": p["id"], "title": p.get("title", "")} for p in data.get("pool", [])]
    sets  = [{"id": s["id"], "title": s.get("title", "")} for s in data.get("set",  [])]
    return [TextContent(type="text", text=json.dumps({
        "photo_id":    photo_id,
        "source":      "flickr_api",
        "group_pools": pools,
        "albums":      sets,
        "note":        "Run 'sync groups' to enable faster local group lookups",
    }, indent=2))]


async def _get_threshold_groups(args):
    metric = args.get("metric")
    if metric not in ("faves", "views"):
        return [TextContent(type="text", text="metric must be 'faves' or 'views'.")]
    column = "fave_min" if metric == "faves" else "view_min"
    order = "DESC" if args.get("order") == "desc" else "ASC"
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT id, name, members, pool_count, fave_min, view_min, user_note "
            f"FROM groups WHERE {column} IS NOT NULL ORDER BY {column} {order}"
        ).fetchall()
        if not rows:
            if table_empty(conn, "groups"):
                return [TextContent(type="text", text="No groups found. Run 'sync groups' first via the web UI or the sync tool.")]
            return [TextContent(type="text", text=f"No groups with a {metric} threshold found.")]
    return [TextContent(type="text", text=json.dumps([dict(r) for r in rows], indent=2))]


async def _get_group_stats(args):
    limit = int(args.get("limit", 20))
    with get_db() as conn:
        rows = conn.execute(
            "SELECT g.name, g.id, g.pool_count, g.members, COUNT(pg.photo_id) AS my_count "
            "FROM groups g LEFT JOIN photo_groups pg ON g.id = pg.group_id "
            "GROUP BY g.id ORDER BY my_count DESC LIMIT ?",
            (limit,),
        ).fetchall()
    if not rows:
        return [TextContent(type="text", text="No group data found. Run 'sync groups' first.")]
    return [TextContent(type="text", text=json.dumps([dict(r) for r in rows], indent=2))]


async def _get_group_queue(args):
    with get_db() as conn:
        flushed = _flush_group_queue(conn)

        waiting_rows = conn.execute(
            "SELECT pga.photo_id, pga.group_id, g.name AS group_name, p.title AS photo_title, pga.retry_after "
            "FROM pending_group_adds pga "
            "LEFT JOIN groups g ON pga.group_id = g.id "
            "LEFT JOIN photos p ON pga.photo_id = p.id "
            "WHERE pga.status='waiting' ORDER BY pga.retry_after ASC",
        ).fetchall()

        error_rows = conn.execute(
            "SELECT pga.photo_id, pga.group_id, g.name AS group_name, p.title AS photo_title, "
            "pga.error_msg, pga.queued_at "
            "FROM pending_group_adds pga "
            "LEFT JOIN groups g ON pga.group_id = g.id "
            "LEFT JOIN photos p ON pga.photo_id = p.id "
            "WHERE pga.status='error' ORDER BY pga.queued_at DESC LIMIT 20",
        ).fetchall()

        counts = conn.execute(
            "SELECT status, COUNT(*) AS n FROM pending_group_adds GROUP BY status"
        ).fetchall()

    summary = {row["status"]: row["n"] for row in counts}
    summary.setdefault("waiting", 0)
    summary.setdefault("success", 0)
    summary.setdefault("error", 0)

    def fmt_waiting(row):
        eta = _fmt_chicago(row["retry_after"]) if row["retry_after"] else "anytime"
        return {
            "photo_id": row["photo_id"],
            "photo_title": row["photo_title"],
            "group_id": row["group_id"],
            "group_name": row["group_name"],
            "retry_after": eta,
        }

    def fmt_error(row):
        return {
            "photo_id": row["photo_id"],
            "photo_title": row["photo_title"],
            "group_id": row["group_id"],
            "group_name": row["group_name"],
            "error": row["error_msg"],
        }

    result = {
        "summary": summary,
        "waiting": [fmt_waiting(r) for r in waiting_rows],
        "errors":  [fmt_error(r) for r in error_rows],
    }
    if flushed:
        result["flushed_this_call"] = flushed

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


async def _get_photo_group_count(args):
    limit = int(args.get("limit", 20))
    with get_db() as conn:
        rows = conn.execute(
            "SELECT p.title, p.id, p.views, p.favorites, COUNT(pg.group_id) AS group_count "
            "FROM photos p JOIN photo_groups pg ON p.id = pg.photo_id "
            "GROUP BY p.id ORDER BY group_count DESC LIMIT ?",
            (limit,),
        ).fetchall()
        if not rows:
            if table_empty(conn, "photo_groups"):
                return [TextContent(type="text", text="No photo-group data found. Run 'sync groups' first.")]
            return [TextContent(type="text", text="No synced photos with group memberships found (run a photo sync if photos are missing locally).")]
    return [TextContent(type="text", text=json.dumps([dict(r) for r in rows], indent=2))]


async def _remove_from_queue(args):
    photo_id = args["photo_id"]
    group_id = args["group_id"]
    with get_db() as conn:
        deleted = conn.execute(
            "DELETE FROM pending_group_adds WHERE photo_id=? AND group_id=? AND status='waiting'",
            (photo_id, group_id),
        ).rowcount
    if deleted:
        return [TextContent(type="text", text=f"Removed photo {photo_id} / group {group_id} from queue.")]
    return [TextContent(type="text", text=f"No queue entry found for photo {photo_id} / group {group_id}.")]


HANDLERS = {
    "find_groups":       _find_groups,
    "set_group_note":    _set_group_note,
    "update_group":      _update_group,
    "refresh_groups":    _refresh_groups,
    "add_to_group":      _add_to_group,
    "remove_from_group": _remove_from_group,
    "join_group":        _join_group,
    "leave_group":       _leave_group,
    "get_group_photos":  _get_group_photos,
    "search_all_groups":    _search_all_groups,
    "get_group_info":       _get_group_info,
    "get_photo_contexts":   _get_photo_contexts,
    "get_threshold_groups": _get_threshold_groups,
    "get_group_stats":      _get_group_stats,
    "get_photo_group_count": _get_photo_group_count,
    "get_group_queue":      _get_group_queue,
    "remove_from_queue":    _remove_from_queue,
}
