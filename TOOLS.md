# MCP Tools

Full catalog of the 83 MCP tools exposed by this server, grouped by the
module that defines them under `scripts/tools/`. See
[ARCHITECTURE.md](ARCHITECTURE.md#mcp-tool-layer) for how these are
aggregated, dispatched, and threaded.

MCP clients also receive a short block of usage guidance in the initialize
handshake (`INSTRUCTIONS` in `scripts/mcp_tools.py`). Update it when a change
here alters something it describes; `tests/test_stdio.py` fails if it names
a tool that no longer exists.

Every tool here is available identically to:

- **AI clients** connected over MCP (`/sse`, `/mcp`, or stdio),
- the **Workbench chat agent** (`scripts/agent/`), which calls the same
  handlers in-process, and
- the **workflow command buttons** in the Workbench Commands panel, which
  are prompt templates that ask the chat agent to use these tools.

**Write** column: tools marked ✍️ mutate Flickr or local state. When called
from the Workbench chat agent, these pause the conversation for explicit
user approval (`schema.WRITE_TOOLS`, see
[ARCHITECTURE.md](ARCHITECTURE.md#the-workbench)) before executing. When
called from an MCP client, approval is whatever that client's own tool-use
confirmation UI provides.

---

## Photos (`tools/photos.py`) — 37 tools

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `search_photos` | | *(all optional: `query`, `tag`, `date_from`, `date_to`, `sort`, `limit`)* | Search and filter the photo collection. Supports keyword search on title, tag filtering, date range, and sorting by date or popularity (views). |
| `get_photo` | | `id`* | Return full metadata for a single photo by its Flickr ID. |
| `get_summary` | | | Total count, total views, date range, last sync time, and top 20 tags by frequency. |
| `list_recent_syncs` | | | Show sync history — when photo data was last fetched from Flickr. |
| `update_photo` | ✍️ | `id`*, `title`*, `description`*, `tags`* | Update title/description/tags on Flickr and locally. **All four fields are required on every call** — pass the unchanged value for any field not being updated. |
| `fetch_photo_image` | | `id`* | Download a photo and return it as an image for visual inspection (subject to the vision-gate setting in the Workbench chat). |
| `get_photo_comments` | | `photo_id`* | Fetch all comments on a photo. |
| `add_comment` | ✍️ | `photo_id`*, `comment_text`* | Post a comment on a photo. |
| `delete_comment` | ✍️ | `comment_id`* | Delete a comment. |
| `fave_photo` | ✍️ | `photo_id`* | Add a photo to your favorites. |
| `remove_fave` | ✍️ | `photo_id`* | Remove a photo from your favorites. |
| `get_photo_stats` | | `photo_id`*, `date` (default today) | View/favorite/comment stats for a specific date. |
| `find_weak_photos` | | *(optional `include_private`, etc.)* | Rank photos by a weakness score combining low views-per-day, zero favorites, and zero comments. Public-only by default. |
| `set_visibility` | ✍️ | `id`*, `is_public`*, `is_friend`, `is_family` | Make a photo public or private right now. Making it public also cancels any scheduled publish for it; to publish later instead, see `schedule_publish`. |
| `set_location` | ✍️ | `id`*, `lat`*, `lon`*, `accuracy` (1–16, default 16) | Set geolocation. |
| `remove_location` | ✍️ | `id`* | Remove geolocation. |
| `set_safety_level` | ✍️ | `id`*, `safety_level`* | `safe` / `moderate` / `restricted`. |
| `set_content_type` | ✍️ | `id`*, `content_type`* | `photo` / `screenshot` / `other`. |
| `set_dates` | ✍️ | `id`*, `date_taken`, `granularity`, `date_posted` | Set the date taken (e.g. camera clock errors) and/or date posted (Unix timestamp). Only the dates given are changed; at least one is required. |
| `get_exif` | | `photo_id`* | Camera, lens, exposure settings, etc. |
| `get_upload_status` | | | Upload bandwidth and storage status for the current month. |
| `get_person_info` | | `user_id`* (NSID or username) | Public profile info for any Flickr user. |
| `get_user_photos` | | `user_id`*, `limit` (default 30, max 100) | List any Flickr user's public photostream, live from the API — most recent uploads first. Useful for previewing someone before deciding to follow them. |
| `get_photo_people` | | `photo_id`* | People tagged in a photo (Flickr people tags, not keyword tags), live from the API, with an `is_you` flag and region box if set. |
| `add_person_to_photo` | ✍️ | `photo_id`*, `user_id` (default: you), `person_x`/`person_y`/`person_w`/`person_h` | Tag a person in a photo. Tagging others requires being their contact and their privacy settings allowing it. Already-tagged counts as success. |
| `remove_person_from_photo` | ✍️ | `photo_id`*, `user_id` (default: you) | Remove a person tag from a photo. |
| `get_photos_of_person` | | `user_id` (default: you), `owner_id`, `limit` (default 50, max 500), `page` | Photos a person is tagged in, from any owner, live via `flickr.people.getPhotosOf`. `owner_id` restricts to one photographer. |
| `get_photostream_stats` | | | Total view counts across all photos, sets, and galleries for a given date. |
| `get_popular_photos` | | | Most popular photos sorted by favorites, comments, or views. |
| `get_photo_faves` | | `photo_id`*, `limit` (default 50) | Who favorited a photo, with a `you_follow` flag from the local contacts DB. |
| `get_faves` | | | Photos you have favorited. |
| `get_photos_with_comments` | | | Photos with ≥1 comment, most recently uploaded first (id/title/URL/count only — use `get_photo_comments` for the thread). |
| `get_recent_activity` | | | Recent comments and faves on your photos. |
| `get_unreplied_comments` | | `timeframe` (default `7d`, max `7d`) | Scan recent activity (`flickr.activity.userPhotos`) and return photos with comments you haven't replied to yet, within the given window. |
| `add_to_keeper_list` | ✍️ | `photo_id`*, `note` | Flag a photo as worth preserving even if weak on stats. |
| `get_keeper_list` | | | List the keeper list. |
| `remove_from_keeper_list` | ✍️ | `photo_id`* | Remove a photo from the keeper list. |

## Albums (`tools/albums.py`) — 8 tools

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `find_albums` | | *(optional keyword)* | Search your albums from the local database — matches any individual word of the query against title or description (recall over precision). |
| `get_all_albums` | | `sort` (`title` default / `count_photos` / `count_views`), `limit` | List all your albums from the local database. |
| `get_album_photos` | | `album_id`*, `limit` (default 50), `page` (default 1) | List photos in an album. |
| `add_to_album` | ✍️ | `photo_id`*, `album_id`* | Add a photo to an album. |
| `remove_from_album` | ✍️ | `photo_id`*, `album_id`* | Remove a photo from an album. |
| `create_album` | ✍️ | `title`*, `primary_photo_id`*, `description` | Create a new album with an initial cover photo. |
| `edit_album` | ✍️ | `album_id`*, `title`, `description`, `primary_photo_id` | Rename, redescribe, or re-cover an album. |
| `delete_album` | ✍️ | `album_id`* | Delete an album (photos themselves are not deleted). |

## Groups (`tools/groups.py`) — 17 tools

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `find_groups` | | *(optional keyword)* | Search your joined groups by name, description, saved research, or AI-generated summary/keywords. Any word matches, most relevant first (see `sync` with `type='groups'`). Returns a markdown listing, one section per group headed by its id. When the optional semantic search is enabled (`WORKBENCH_VECTOR_SEARCH_ENABLED`), a fifth of the result slots, plus any the keyword matches leave unused, go to thematically similar groups, appended under a "Semantically similar groups" heading — `limit` caps the two combined. |
| `set_group_note` | ✍️ | `group_id`*, `note`* | Personal note about a group, incorporated into its AI summary the next time groups are synced. |
| `update_group` | ✍️ | `group_id`*, `research`, `summary`, `keywords`, `is_milestone`, `fave_min`, `view_min`, `open_subject` | Save findings about a group locally (nothing changes on Flickr). `research` replaces the saved research, which sync never overwrites and which feeds the AI summary and search. The other fields correct the AI-generated values. Adds the group first if you joined it on Flickr's website. |
| `refresh_groups` | | | Re-read your joined-groups list from Flickr (~10s), adding and removing groups to match. Works while a sync is running; also runs automatically every 30 minutes. |
| `add_to_group` | ✍️ | `photo_id`*, `group_ids`*, `retry_at`, `queue`, `days_offset` | Add a photo to one or more group pools. If the daily posting limit is hit for a group, that group's add is queued for automatic retry while the rest of the list proceeds normally; `queue=true` schedules a future add deliberately (drip-posting); `retry_at` accepts named times (`morning`, `lunchtime`, `afternoon`, `evening`, `night`, `midnight`) or `HH:MM`, resolved in Chicago time; `days_offset` shifts the schedule by N days. |
| `remove_from_group` | ✍️ | `photo_id`*, `group_id`* | Remove a photo from a group pool. |
| `join_group` | ✍️ | `group_id`*, `accept_rules` | Join a public group and save it locally. Checks that membership took effect, and if not returns the rules and a link to finish on Flickr. |
| `leave_group` | ✍️ | `group_id`* | Leave a group, delete it locally (with its note and research), and cancel its queued adds. |
| `get_group_photos` | | `group_id`*, `limit` (default 50), `page` (default 1) | List photos in a group pool. |
| `search_all_groups` | | `query`*, `limit` (default 20) | Search all Flickr groups, not just ones you've joined. |
| `get_group_info` | | `group_id`* | Live lookup for any group by ID — name, description, rules, member/pool counts, posting limits, moderation, your saved note/research, and whether you're a member (live, correcting the local database if it's behind). Use for groups outside your own joined-groups list, e.g. one a photo you don't own belongs to. |
| `get_photo_contexts` | | `photo_id`*, `force_api` | All group pools and albums a photo currently belongs to — check before `add_to_group` to skip duplicates. |
| `get_group_stats` | | | How many of your photos are in each joined group, ranked by count. Requires a groups sync. |
| `get_threshold_groups` | | `metric`* (`faves` / `views`), `order` (`asc` default / `desc`) | Joined groups that require a minimum fave or view count to post, sorted by that threshold. |
| `get_photo_group_count` | | | Your photos ranked by how many groups they belong to — finds under/over-distributed photos. Requires a groups sync. |
| `get_group_queue` | | | Status of the pending group-add queue (waiting/success/error counts + details); also flushes anything whose retry window has passed. |
| `remove_from_queue` | ✍️ | `photo_id`*, `group_id`* | Remove a waiting item from the queue. |

## Contacts (`tools/contacts.py`) — 8 tools

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `get_contacts_summary` | | | Total followed, friend/family breakdown, engagement stats, top engagers. |
| `find_unfollow_candidates` | | | Contacts ranked by lowest engagement (faves + comments on your photos); excludes the do-not-unfollow list. |
| `protect_contact` | ✍️ | `contact_id`*, `reason` | Add to the do-not-unfollow whitelist. |
| `follow_contact` | ✍️ | `contact_id`*, `is_friend`, `is_family` | Follow a user by NSID, optionally tagging friend/family. |
| `unfollow_contact` | ✍️ | `contact_id`* | Unfollow via the API (returns their profile URL regardless of outcome). |
| `get_contact_uploads` | | | Recent uploads from people you follow. |
| `find_follow_candidates` | | | People who faved/commented on your photos that you don't follow yet, ranked by engagement; excludes the never-follow list. |
| `add_to_never_follow` | ✍️ | `contact_id`*, `reason` | Permanently exclude a contact from follow suggestions. |

## Galleries (`tools/galleries.py`) — 4 tools

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `get_galleries` | | | List galleries you've created (curated collections, distinct from albums). |
| `create_gallery` | ✍️ | `title`*, `description`*, `primary_photo_id` | Create a new gallery. |
| `add_to_gallery` | ✍️ | `gallery_id`*, `photo_id`*, `comment` | Add a photo to a gallery, with an optional annotation. |
| `get_gallery_photos` | | `gallery_id`*, `limit` (default 50), `page` (default 1) | List photos in a gallery. |

## Scheduled publishing (`tools/publish_queue.py`) — 3 tools

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `schedule_publish` | ✍️ | `photo_id`*, `publish_at` (`YYYY-MM-DD HH:MM`, `YYYY-MM-DD` = 5pm that day, a named time, or `HH:MM`; Chicago time; default next 5pm), `days_offset` (named time / `HH:MM` only) | Queue a photo to be made public later. At publish time its date posted is reset to just before then, so it surfaces as new in the photostream and contacts' feeds. Calling again changes a waiting photo's time or retries a failed one. Past or unrecognised times are rejected. |
| `get_publish_queue` | | | Waiting photos (soonest first, with time and time-until), failures with Flickr's reason, and recent publishes; also publishes anything now due. |
| `cancel_scheduled_publish` | ✍️ | `photo_id`* | Take a photo out of the publish queue (waiting or failed); it stays private. |

In the Workbench, schedule a private photo from the **Publishing** section of the Photo Viewer, and manage the queue (change time, publish now, unschedule, retry or dismiss failures) on the **Publish Queue** page. Queued group adds have a matching **Group Queue** page.

## Memory (`tools/memory.py`) — 5 tools

Shares the Workbench's Standing memory (the user's rules) and workflow prompts
with every connected agent. Both are read-only here: agents save **notes**,
which are returned as background information rather than instructions, and only
the user can turn a note into a rule (Workbench → Prompts → Agent notes).

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `get_memory` | | | The user's rules, the list of workflows, and saved notes. Agents are told to call it before starting work. |
| `get_workflow` | | `code`, `photo_id` | One workflow's instructions with placeholders filled in. Omit `code` to list them. |
| `save_note` | ✍️ | `text`* | Save a note for later sessions (up to 2,000 characters, 200 notes). |
| `update_note` | ✍️ | `note_id`*, `text`* | Replace a note's text. |
| `delete_note` | ✍️ | `note_id`* | Delete a note. |

## Sync (`tools/sync.py`) — 1 tool

| Tool | Write | Parameters | Description |
|---|:---:|---|---|
| `sync` | ✍️ | `type` (`photos` default / `groups` / `contacts` / `albums` / `all` / `backfill`), `full` | Trigger a sync from within an MCP session. `full=true` re-fetches all photos instead of just updates; `type=backfill` walks the full upload history in date-range windows — the only way to reach accounts with more than ~4000 photos. |

*(`*` marks a required parameter.)*
