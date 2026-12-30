# Contributing

Bugs, fixes and planned features for the application are tracked in
[GitHub Issues](https://github.com/kc9yjp/mre_flickr_mcp/issues). There is no
to-do file: if the code needs a change, open an issue.

## Application or deployment?

- **Application issues** are about the code, and would affect anyone running it.
  They go in GitHub Issues.
- **Deployment issues** are about one particular installation: its network,
  DNS, certificates, Cloudflare or Tailscale settings, or `.env` values. Keep
  them in a local `DEPLOYMENT.md`, which git ignores, and don't open a GitHub
  issue for them.

If the fix is a change to a file in this repository, it's an application issue.

## Opening an issue

1. Search the [existing issues](https://github.com/kc9yjp/mre_flickr_mcp/issues?q=is%3Aissue),
   open and closed, first.
2. Open one issue per problem or idea, with a title that says what is wrong or
   wanted.
3. Add a label: `bug` for something broken, `enhancement` for a new feature or
   improvement, `documentation` for docs. Maintainers add `security` and a
   `priority:` label where useful.

For a bug, include:

- what you did, what you expected, and what happened
- where it happened: the Workbench, an MCP client, or a sync
- any relevant lines from `docker compose logs flickr-mcp`

For a feature, say what it should do and why, and note any open decisions.

**Issues are public.** Remove API keys, OAuth tokens, private photo links and
other personal details from logs and screenshots. Don't open an issue for an
unfixed security vulnerability; contact the repository owner privately.

## Fixing an issue

1. Create a branch from `main`, such as `fix/late-publishes` or
   `feat/group-research`.
2. Make the change and run `pytest`. See [CLAUDE.md](CLAUDE.md) for local
   setup and how to check the frontend.
3. Open a pull request with `Fixes #123` in the description, so merging it
   closes the issue.

Found something unrelated along the way? Open a new issue for it rather than
adding it to the same pull request or leaving a `TODO` comment. If a comment in
the code is useful, include the issue number.
