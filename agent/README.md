# engineericly agent API and MCP server

This directory holds the stdio MCP server (`engineericly_mcp.py`) that lets an AI agent manage post links on `https://admin.engineericly.com` and verify live deployments on `https://links.engineericly.com` without a browser.

## Setup

1. Generate an API token:

```bash
python -c "import secrets; print(secrets.token_urlsafe(40))"
```

2. Add that token to the server's `.env` file as `AGENT_API_TOKEN`:

```env
AGENT_API_TOKEN=<generated-token>
```

3. Store the same token in your macOS keychain (it prompts for the password so the value is not saved in shell history):

```bash
security add-generic-password -U -s engineericly-agent -a api-token -w
```

4. If your admin site is behind a Cloudflare Access service token, store the service token ID and secret in the keychain as well (optional if not using a service token):

```bash
security add-generic-password -U -s engineericly-agent -a cf-access-client-id -w
security add-generic-password -U -s engineericly-agent -a cf-access-client-secret -w
```

5. Register the MCP server with Claude Code:

```bash
claude mcp add --scope user engineericly -- uv run --script /Users/jahongirmirzo/Documents/Coding/engineericly/agent/engineericly_mcp.py
```

Optional environment variables:

- `ENGINEERICLY_ADMIN_URL` (default `https://admin.engineericly.com`)
- `ENGINEERICLY_PUBLIC_URL` (default `https://links.engineericly.com`)

## MCP tools

- `list_posts()` - List all posts in grid order.
  Example: `list_posts()`
- `get_post(post_id)` - Get one post by ID.
  Example: `get_post(post_id=42)`
- `create_post(title, link, image_path, show_for_instagram=True, show_for_tiktok=True, show_for_youtube=True, is_pinned=False, order=None, published_at=None)` - Create a post with a local image file.
  Example: `create_post(title="Cable Holder", link="https://makerworld.com/en/models/1", image_path="~/Downloads/cover.jpg", show_for_tiktok=False)`
- `update_post(post_id, title=None, link=None, image_path=None, show_for_instagram=None, show_for_tiktok=None, show_for_youtube=None, is_pinned=None, order=None, published_at=None)` - Update only the provided fields.
  Example: `update_post(post_id=42, is_pinned=True, order=50)`
- `delete_post(post_id, confirm=False)` - Delete a post and its image file (`confirm=True` required).
  Example: `delete_post(post_id=42, confirm=True)`
- `publish_status()` - Read the current static site publish state.
  Example: `publish_status()`
- `publish_now()` - Trigger an immediate static site build and deploy.
  Example: `publish_now()`
- `wait_for_publish(timeout_seconds=180)` - Poll `publish_status()` every 5s until complete, failed, or timed out.
  Example: `wait_for_publish(timeout_seconds=180)`
- `check_live(post_id)` - Verify `/ig`, `/tt`, `/yt` return 200, check post presence and 0-based index in `/data/<platform>/<page>.json`, and check the public cover image status.
  Example: `check_live(post_id=42)`

## Raw API curl examples

List posts:

```bash
curl -sS \
  -H "Authorization: Bearer $(security find-generic-password -s engineericly-agent -a api-token -w)" \
  https://admin.engineericly.com/api/agent/posts
```

Create a post:

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(security find-generic-password -s engineericly-agent -a api-token -w)" \
  -F "title=Cable Holder" \
  -F "link=https://makerworld.com/en/models/1" \
  -F "image=@/path/to/cover.jpg" \
  https://admin.engineericly.com/api/agent/posts
```

Update fields with PATCH JSON:

```bash
curl -sS -X PATCH \
  -H "Authorization: Bearer $(security find-generic-password -s engineericly-agent -a api-token -w)" \
  -H "Content-Type: application/json" \
  -d '{"is_pinned": true}' \
  https://admin.engineericly.com/api/agent/posts/42
```

Trigger publish now:

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(security find-generic-password -s engineericly-agent -a api-token -w)" \
  https://admin.engineericly.com/api/agent/publish
```
