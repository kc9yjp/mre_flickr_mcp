"""MCP server instance, tool definitions, and tool dispatch."""

import asyncio
import logging
import sqlite3

from mcp.server import Server
from mcp.types import TextContent

import flickr_api
from db import get_db  # noqa: F401 — imported so tests can patch db.get_db
from flickr_api import _api_get, _api_post, _load_credentials, _load_env  # noqa: F401
from tools import albums, contacts, galleries, groups, memory, photos, publish_queue
from tools import sync as sync_tools

# Sent to MCP clients in the initialize handshake, which add it to the
# model's context. External clients only — the Workbench chat agent has its
# own system prompt (agent/). Keep it short; some clients truncate.
INSTRUCTIONS = """\
Tools for managing the logged-in user's own Flickr account: their photos, albums, \
group pools, contacts, and galleries.

- Before starting work, call get_memory for the user's rules and workflows, and follow \
them. When a task matches a workflow, use get_workflow. Save lasting facts and \
preferences with save_note.
- The local cache (search_photos, find_albums, find_groups, and the stats tools) only \
holds the user's own library, synced periodically. A cache miss is not "not found": \
get_photo, get_photo_contexts, and get_group_info fall back to the live API and work \
for anyone's photos and groups. Use search_all_groups to discover groups beyond the cache. \
Run `sync` if cached data looks stale.
- Users often join groups on Flickr's website. Before saying they aren't in a group, \
check get_group_info, which reports membership live. If they say they joined or left \
groups, call refresh_groups. Save what you learn about a group with update_group.
- Keyword search tools favor recall (query words are OR-ed across fields), so expect \
extra results and filter them yourself.
- NSIDs (e.g. 12345678@N00) are the only stable user identifiers. Usernames and URL \
aliases can be renamed, so resolve unfamiliar or ambiguous names with get_person_info.
- add_to_group queues adds that hit a group's posting limit for automatic retry \
(see get_group_queue). "Awaiting approval" from a moderated group and "already in \
pool" both count as success.
- People tags (who appears in a photo: get_photo_people, add_person_to_photo, \
get_photos_of_person) are separate from keyword tags (search_photos).
- Tools that change Flickr (editing metadata, visibility, comments, faves, group/album \
membership, follows) act publicly on the user's account. Confirm with the user before \
calling them unless they already asked for that specific change.
"""

server = Server("flickr", instructions=INSTRUCTIONS)

# Re-export sync infrastructure so web.py can import from here without change.
SYNC_SCRIPT = sync_tools.SYNC_SCRIPT
_user_locks = sync_tools._user_locks
_get_user_lock = sync_tools._get_user_lock
_active_syncs = sync_tools._active_syncs
_sync_phase = sync_tools._sync_phase
_sync_user = sync_tools._sync_user
_sync_progress = sync_tools._sync_progress
_run_sync_script = sync_tools._run_sync_script
_background_refresh = sync_tools._background_refresh
_background_queues = sync_tools._background_queues
_background_group_refresh = sync_tools._background_group_refresh
cancel_sync = sync_tools.cancel_sync

_ALL_MODULES = [photos, albums, groups, contacts, galleries, publish_queue, memory, sync_tools]

_HANDLERS: dict = {}
for _mod in _ALL_MODULES:
    _HANDLERS.update(_mod.HANDLERS)

# Sync tools use loop-bound asyncio primitives (subprocesses, per-user Locks
# shared with the background refresh) and must stay on the main event loop.
_MAIN_LOOP_HANDLERS = frozenset(sync_tools.HANDLERS)


@server.list_tools()
async def list_tools():
    tools = []
    for mod in _ALL_MODULES:
        tools.extend(mod.TOOLS)
    return tools


@server.call_tool()
async def call_tool(name: str, arguments: dict):
    handler = _HANDLERS.get(name)
    if handler is None:
        return [TextContent(type="text", text=f"Unknown tool: {name}")]
    try:
        if name in _MAIN_LOOP_HANDLERS:
            return await handler(arguments)
        # Handlers do blocking sqlite/HTTP work; run them in a worker thread so
        # one slow call can't stall the shared event loop for every session.
        # asyncio.to_thread copies the contextvars context, so _current_user
        # still resolves inside the thread.
        return await asyncio.to_thread(lambda: asyncio.run(handler(arguments)))
    except (FileNotFoundError, RuntimeError) as e:
        return [TextContent(type="text", text=str(e))]
    except sqlite3.OperationalError as e:
        # Almost always "database is locked" — a sync held the write lock past
        # the busy timeout. Say so plainly: most write tools call Flickr before
        # touching the local DB, so the Flickr change may well have happened.
        logging.warning("Tool %s hit a local database error: %s", name, e)
        return [TextContent(type="text", text=(
            f"The server's local database was busy ({e}), so {name} could not finish. "
            "If this tool changes things on Flickr, that change may already have been applied — "
            "check the current state (e.g. with get_photo) before retrying."
        ))]
    except Exception as e:
        logging.exception("Unexpected error in tool %s", name)
        return [TextContent(type="text", text=f"Unexpected error: {type(e).__name__}")]


# Re-export handler functions so tests can call mcp_tools._search_photos etc.
from tools.photos import (  # noqa: E402, F401
    _search_photos, _get_photo, _get_summary, _list_recent_syncs, _update_photo,
    _fetch_photo_image, _get_photo_comments, _add_comment, _delete_comment,
    _fave_photo, _remove_fave, _get_photo_stats, _find_weak_photos,
    _set_visibility, _set_location, _remove_location, _set_safety_level,
    _set_content_type, _set_dates, _get_exif, _get_upload_status,
    _get_person_info, _get_user_photos, _get_photostream_stats, _get_popular_photos,
    _get_photo_faves, _get_faves, _get_recent_activity,
    _get_photo_people, _add_person_to_photo, _remove_person_from_photo, _get_photos_of_person,
)
from tools.albums import (  # noqa: E402, F401
    _find_albums, _get_all_albums, _get_album_photos, _add_to_album,
    _remove_from_album, _create_album, _edit_album, _delete_album,
)
from tools.groups import (  # noqa: E402, F401
    _find_groups, _set_group_note, _update_group, _refresh_groups, _add_to_group, _remove_from_group,
    _join_group, _leave_group, _get_group_photos, _search_all_groups,
    _get_group_info, _get_photo_contexts, _get_group_stats, _get_photo_group_count,
    _get_group_queue, _remove_from_queue,
)
from tools.contacts import (  # noqa: E402, F401
    _get_contacts_summary, _find_unfollow_candidates, _protect_contact,
    _follow_contact, _unfollow_contact, _get_contact_uploads,
    _find_follow_candidates, _add_to_never_follow,
)
from tools.galleries import (  # noqa: E402, F401
    _get_galleries, _create_gallery, _add_to_gallery, _get_gallery_photos,
)
from tools.publish_queue import (  # noqa: E402, F401
    _schedule_publish, _get_publish_queue, _cancel_scheduled_publish,
)
from tools.sync import _sync  # noqa: E402, F401
