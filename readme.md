# Flickr MCP Server

A Flickr [MCP (Model Context Protocol)](https://modelcontextprotocol.io/) server that lets AI clients search, update, and manage your Flickr photo library via natural language — designed for ongoing portfolio maintenance.

- Search photos, find missing metadata, update titles/descriptions/tags
- Add photos to albums and groups, track group membership, manage contacts
- Find weak performers, suggest unfollows, fetch stats, set geolocation, post comments

> **Experimental** — built with [Claude Code](https://claude.ai/code). Functional, use at your own risk.  
> Source: [github.com/kc9yjp/mre_flickr_mcp](https://github.com/kc9yjp/mre_flickr_mcp) · Docker: [hub.docker.com/repositories/ejwettstein](https://hub.docker.com/repositories/ejwettstein) · Author: [Mr. E Photos](https://www.flickr.com/photos/ejwettstein/)

---

## How it works

The server always runs in SSE/web mode — one container serves both the MCP endpoint and **Mr. E's Photo Workbench**, a browser-based dashboard for login, sync, stats, and an LLM chat agent that can call every MCP tool directly.

| URL | Purpose |
|-----|---------|
| `http://localhost:8000/login` | Browser-based Flickr OAuth login |
| `http://localhost:8000/app` | The Workbench — Photo Browser, Sync, Stats, Setup, Chat, and more, each a dockable panel |
| `http://localhost:8000/sse` | MCP SSE endpoint (AI clients connect here) |

Logged-in visits to `/` redirect straight to `/app`.

---

## Prerequisites

**Flickr API key** — create an app at [flickr.com/services/apps/create](https://www.flickr.com/services/apps/create/) to get your `FLICKR_API_KEY` and `FLICKR_API_SECRET`.

---

## Quick start

**1. Create a `.env` file:**

```bash
FLICKR_API_KEY=your_api_key
FLICKR_API_SECRET=your_api_secret
```

**2. Start the server:**

```bash
docker run -d \
  --env-file .env \
  -e MCP_PORT=8000 \
  -v flickr-creds:/home/app/.flickr_mcp \
  -v flickr-data:/app/data \
  -p 8000:8000 \
  ejwettstein/flickr-mcp
```

Or with Docker Compose — save this as `docker-compose.yml`:

```yaml
services:
  flickr-mcp:
    image: ejwettstein/flickr-mcp
    env_file: .env
    environment:
      - MCP_PORT=8000
    volumes:
      - flickr-creds:/home/app/.flickr_mcp
      - flickr-data:/app/data
    ports:
      - "8000:8000"
    restart: unless-stopped

volumes:
  flickr-creds:
  flickr-data:
```

```bash
docker compose up -d
```

**3. Log in to Flickr:**

Open `http://localhost:8000/login` in your browser and click **Login with Flickr**. This completes OAuth and saves credentials to the `flickr-creds` volume. You only need to do this once.

**4. Run your first sync:**

Open `http://localhost:8000/app`, go to the **Sync** panel, and click **Photos** to sync your library to the local database.

**5. Connect your AI client:**

Open the **Setup** panel in the Workbench for a ready-to-paste `.mcp.json` config with your personal API key already filled in, or use this template (get `your_secret_token` from that panel — it's generated per-user on first login, not something you choose):

```json
{
  "mcpServers": {
    "flickr": {
      "type": "sse",
      "url": "http://localhost:8000/sse",
      "headers": {
        "Authorization": "Bearer your_secret_token"
      }
    }
  }
}
```

Add this to your project's `.mcp.json` (Claude Code), `~/.cursor/mcp.json` (Cursor), or `~/.codeium/windsurf/mcp_config.json` (Windsurf).

---

## Stdio mode

Stdio transport is available for clients that require it. It identifies you
by your personal API key rather than a session, so you must log in via the
SSE container first (see Quick start above) and copy your key from the
Workbench's Setup panel. Set `MCP_TRANSPORT=stdio` and `MCP_API_KEY=<your
personal key>`, and pipe through docker:

```bash
docker run -i --rm \
  --env-file .env \
  -e MCP_TRANSPORT=stdio \
  -e MCP_API_KEY=your_personal_api_key \
  -v flickr-creds:/home/app/.flickr_mcp \
  -v flickr-data:/app/data \
  ejwettstein/flickr-mcp
```

`.mcp.json` for stdio:

```json
{
  "mcpServers": {
    "flickr": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "-e", "FLICKR_API_KEY=your_api_key",
        "-e", "FLICKR_API_SECRET=your_api_secret",
        "-e", "MCP_TRANSPORT=stdio",
        "-e", "MCP_API_KEY=your_personal_api_key",
        "-v", "flickr-creds:/home/app/.flickr_mcp",
        "-v", "flickr-data:/app/data",
        "ejwettstein/flickr-mcp"
      ]
    }
  }
}
```

Note: stdio mode has no web UI — login and sync must be done via the SSE container.

---

## Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `FLICKR_API_KEY` | Yes | Your Flickr API key |
| `FLICKR_API_SECRET` | Yes | Your Flickr API secret |
| `MCP_PORT` | No | Port for the web/SSE server (default: `8000`) |
| `MCP_API_KEY` | Only for stdio | Personal API key (from the Workbench Setup panel) identifying which user's stdio session this is. Not used by SSE mode — each user's own key, issued at login, authenticates their SSE/streamable-HTTP connections instead. |
| `MCP_TRANSPORT` | No | `sse` (default) or `stdio` |
| `WORKBENCH_VECTOR_SEARCH_ENABLED` | No | `false` (default) — see [Group semantic search](#group-semantic-search-optional) |

## Group semantic search (optional)

Off by default. With the flag off, nothing changes: no vector store, no
embedding calls, no extra dependency — group search is the same keyword
search over the local SQLite cache it has always been.

Turned on, group sync gains a final phase that embeds each group's name +
description + AI summary into a [Chroma](https://www.trychroma.com/)
collection, and `find_groups` gains a second retrieval path that embeds the
query and appends nearest-neighbour groups the keyword search missed — so a
photo described as "golden hour brick path" can surface a group called
"Fleeting Light" that shares no literal word with it. Embeddings come from
any OpenAI-compatible `/v1/embeddings` endpoint, typically the same LM Studio
instance already used for chat and group summaries.

```yaml
# docker-compose.yml
services:
  flickr-mcp:
    build:
      context: .
      args:
        INSTALL_VECTOR_SEARCH: "true"   # installs chromadb into the image
    environment:
      - WORKBENCH_VECTOR_SEARCH_ENABLED=true
      - WORKBENCH_EMBEDDING_BASE_URL=http://host.docker.internal:1234/v1
      - WORKBENCH_EMBEDDING_MODEL=nomic-embed-text
```

```bash
docker compose build && docker compose up -d
# backfill the groups you already have (once):
docker compose exec flickr-mcp \
  python scripts/sync_groups.py --rebuild-vectors --nsid <nsid> --username <username>
```

See **[VECTOR_SEARCH.md](VECTOR_SEARCH.md)** for the full setup walkthrough,
the standalone-Chroma variant, every configuration variable, and
troubleshooting.

## Volumes

| Mount | Purpose |
|-------|---------|
| `flickr-creds:/home/app/.flickr_mcp` | OAuth credentials (written by web login) |
| `flickr-data:/app/data` | SQLite database of your photo metadata |

---

## Playwright tests

A `playwright/` directory contains smoke tests and an interactive OAuth login
helper.  They work against any running instance of the server.

```bash
cd playwright
npm install
npx playwright install --with-deps chromium

# Smoke tests (no login required)
npm test

# Complete OAuth once to save a session for any future authenticated tests
npm run login   # opens a browser — log in on Flickr, script saves session
```

To run the tests inside Docker against the running container:

```bash
docker compose -f docker-compose.yml -f docker-compose.playwright.yml \
  run --rm playwright
```

See [`playwright/README.md`](playwright/README.md) for details.

---

## Resources

- [ARCHITECTURE.md](ARCHITECTURE.md) — technical deep dive: server layout, multi-user model, data layer, sync pipeline, MCP tool dispatch, and the Workbench SPA/chat agent
- [TOOLS.md](TOOLS.md) — full catalog of all MCP tools
- [FLICKR_API.md](FLICKR_API.md) — Flickr API methods: what we call, where, and what is not implemented
- [WORKBENCH.md](WORKBENCH.md) / [MODEL_CONFIG.md](MODEL_CONFIG.md) — Workbench build log and LLM settings reference
- [VECTOR_SEARCH.md](VECTOR_SEARCH.md) — optional group semantic search: setup, configuration, and troubleshooting
- [RELEASING.md](RELEASING.md) — how to tag a release and what the Docker Hub publish workflow does
- [GitHub Issues](https://github.com/kc9yjp/mre_flickr_mcp/issues) — bugs, fixes and planned features
- [CONTRIBUTING.md](CONTRIBUTING.md) — how to report a bug, suggest a feature, or submit a fix
- [Docker Hub](https://hub.docker.com/repositories/ejwettstein)
- [Flickr API docs](https://www.flickr.com/services/api/)
- [Model Context Protocol](https://modelcontextprotocol.io/)
