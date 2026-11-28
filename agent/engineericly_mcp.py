# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=1.2", "httpx>=0.27"]
# ///
"""Stdio MCP server for managing engineericly post links without a browser."""

import asyncio
import mimetypes
import os
import subprocess
import sys
import time
from urllib.parse import urlparse

import httpx
try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:
    from mcp.server.mcpserver import MCPServer as FastMCP

ADMIN_URL = os.environ.get("ENGINEERICLY_ADMIN_URL", "https://admin.engineericly.com").rstrip("/")
PUBLIC_URL = os.environ.get("ENGINEERICLY_PUBLIC_URL", "https://links.engineericly.com").rstrip("/")
KEYCHAIN_SERVICE = "engineericly-agent"
REQUEST_TIMEOUT_SECONDS = 60.0
POLL_INTERVAL_SECONDS = 5.0

mcp = FastMCP("engineericly")

_secrets_cache: dict[str, str] = {}


def _read_keychain(account: str) -> str:
    """Read a secret from the macOS keychain by account name."""
    proc = subprocess.run(
        ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _get_secrets() -> dict[str, str]:
    """Lazily load required and optional credentials from the macOS keychain."""
    if "api-token" not in _secrets_cache or not _secrets_cache["api-token"]:
        api_token = _read_keychain("api-token")
        if not api_token:
            raise RuntimeError(
                "Missing api-token in macOS keychain. Add it with: "
                "security add-generic-password -s engineericly-agent -a api-token -w"
            )
        _secrets_cache["api-token"] = api_token
        _secrets_cache["cf-access-client-id"] = _read_keychain("cf-access-client-id")
        _secrets_cache["cf-access-client-secret"] = _read_keychain("cf-access-client-secret")
    return _secrets_cache


def _admin_headers() -> dict[str, str]:
    secrets = _get_secrets()
    headers = {"Authorization": f"Bearer {secrets['api-token']}"}
    cf_id = secrets.get("cf-access-client-id", "")
    cf_secret = secrets.get("cf-access-client-secret", "")
    if cf_id and cf_secret:
        headers["CF-Access-Client-Id"] = cf_id
        headers["CF-Access-Client-Secret"] = cf_secret
    return headers


def _check_admin_response(response: httpx.Response) -> dict:
    """Validate an admin API response and return parsed JSON."""
    if response.is_redirect:
        location = response.headers.get("location", "")
        host = (urlparse(location).hostname or "").lower()
        if "cloudflareaccess.com" in host:
            raise RuntimeError("Cloudflare Access rejected the service token.")
        raise RuntimeError(f"Unexpected redirect ({response.status_code}) from admin server.")

    content_type = response.headers.get("content-type", "").lower()
    body_prefix = response.text.lstrip()[:64].lower()
    if (
        "text/html" in content_type
        or body_prefix.startswith("<!doctype html")
        or body_prefix.startswith("<html")
    ):
        raise RuntimeError("Cloudflare Access rejected the service token.")

    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"Admin API returned non-JSON response (HTTP {response.status_code}).") from exc

    if response.is_error:
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(f"Admin API error ({response.status_code}): {payload['error']}")
        raise RuntimeError(f"Admin API error ({response.status_code}).")

    return payload


def _admin_request(
    method: str,
    path: str,
    data: dict[str, str] | None = None,
    files: dict | None = None,
) -> dict:
    """Send an authenticated request to the Django agent API."""
    headers = _admin_headers()
    url = f"{ADMIN_URL}{path}"
    with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as client:
        response = client.request(method, url, headers=headers, data=data, files=files)
    return _check_admin_response(response)


def _format_bool(value: bool) -> str:
    return "true" if value else "false"


def _open_image_upload(image_path: str) -> tuple[str, bytes, str]:
    expanded = os.path.expanduser(image_path)
    if not os.path.isfile(expanded):
        raise FileNotFoundError(f"Image file does not exist: {image_path}")
    mime_type = mimetypes.guess_type(expanded)[0] or "application/octet-stream"
    with open(expanded, "rb") as f:
        content = f.read()
    return (os.path.basename(expanded), content, mime_type)


@mcp.tool()
def list_posts() -> dict:
    """List all post links in grid order, including scheduled and hidden posts."""
    return _admin_request("GET", "/api/agent/posts")


@mcp.tool()
def get_post(post_id: int) -> dict:
    """Fetch a single post link by its ID."""
    return _admin_request("GET", f"/api/agent/posts/{post_id}")


@mcp.tool()
def create_post(
    title: str,
    link: str,
    image_path: str,
    show_for_instagram: bool = True,
    show_for_tiktok: bool = True,
    show_for_youtube: bool = True,
    is_pinned: bool = False,
    order: float | None = None,
    published_at: str | None = None,
) -> dict:
    """Create a new post link with a local cover image file."""
    upload = _open_image_upload(image_path)
    data: dict[str, str] = {
        "title": title,
        "link": link,
        "show_for_instagram": _format_bool(show_for_instagram),
        "show_for_tiktok": _format_bool(show_for_tiktok),
        "show_for_youtube": _format_bool(show_for_youtube),
        "is_pinned": _format_bool(is_pinned),
    }
    if order is not None:
        data["order"] = str(order)
    if published_at is not None:
        data["published_at"] = published_at

    return _admin_request("POST", "/api/agent/posts", data=data, files={"image": upload})


@mcp.tool()
def update_post(
    post_id: int,
    title: str | None = None,
    link: str | None = None,
    image_path: str | None = None,
    show_for_instagram: bool | None = None,
    show_for_tiktok: bool | None = None,
    show_for_youtube: bool | None = None,
    is_pinned: bool | None = None,
    order: float | None = None,
    published_at: str | None = None,
) -> dict:
    """Partially update an existing post link; only provided fields are changed."""
    data: dict[str, str] = {}
    if title is not None:
        data["title"] = title
    if link is not None:
        data["link"] = link
    if show_for_instagram is not None:
        data["show_for_instagram"] = _format_bool(show_for_instagram)
    if show_for_tiktok is not None:
        data["show_for_tiktok"] = _format_bool(show_for_tiktok)
    if show_for_youtube is not None:
        data["show_for_youtube"] = _format_bool(show_for_youtube)
    if is_pinned is not None:
        data["is_pinned"] = _format_bool(is_pinned)
    if order is not None:
        data["order"] = str(order)
    if published_at is not None:
        data["published_at"] = published_at

    files = {"image": _open_image_upload(image_path)} if image_path is not None else None
    return _admin_request("POST", f"/api/agent/posts/{post_id}", data=data, files=files)


@mcp.tool()
def delete_post(post_id: int, confirm: bool = False) -> dict:
    """Delete a post link and its cover image; requires confirm=True."""
    if not confirm:
        raise ValueError("Refusing to delete post unless confirm=True is passed.")
    return _admin_request("DELETE", f"/api/agent/posts/{post_id}")


@mcp.tool()
def publish_status() -> dict:
    """Return the current static site publish state."""
    return _admin_request("GET", "/api/agent/publish")


@mcp.tool()
def publish_now() -> dict:
    """Request an immediate static site build and Cloudflare Pages deployment."""
    return _admin_request("POST", "/api/agent/publish")


@mcp.tool()
def wait_for_publish(timeout_seconds: int = 180) -> dict:
    """Poll publish_status every 5s until publish succeeds, errors, or times out."""
    deadline = time.monotonic() + max(0, timeout_seconds)
    start = time.monotonic()
    initial_status: str | None = None

    while True:
        state = publish_status()
        if initial_status is None:
            initial_status = state.get("last_status")

        needs_publish = bool(state.get("needs_publish"))
        last_status = state.get("last_status", "")
        elapsed = time.monotonic() - start

        if not needs_publish and last_status == "ok":
            return state
        if last_status == "error" and (not needs_publish or initial_status != "error" or elapsed >= 20):
            return state

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {**state, "timed_out": True}

        time.sleep(min(POLL_INTERVAL_SECONDS, remaining))


@mcp.tool()
def check_live(post_id: int) -> dict:
    """Verify whether a post is live on the public site, its position per platform, and image HTTP status."""
    post = get_post(post_id)
    platforms_spec = (
        ("instagram", "/ig", "show_for_instagram"),
        ("tiktok", "/tt", "show_for_tiktok"),
        ("youtube", "/yt", "show_for_youtube"),
    )

    platforms_report: dict[str, dict] = {}
    found_image_path = ""

    with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=True) as client:
        for platform, route, flag_name in platforms_spec:
            html_resp = client.get(f"{PUBLIC_URL}{route}")
            present = False
            position: int | None = None
            global_index = 0
            page = 1

            while True:
                json_resp = client.get(f"{PUBLIC_URL}/data/{platform}/{page}.json")
                json_resp.raise_for_status()
                page_data = json_resp.json()
                items = page_data.get("items", [])

                for item in items:
                    if item.get("id") == post_id:
                        present = True
                        position = global_index
                        if not found_image_path and item.get("image"):
                            found_image_path = item["image"]
                    global_index += 1

                if not page_data.get("has_next"):
                    break
                page += 1

            expected = bool(post.get(flag_name))
            platforms_report[platform] = {
                "html_route": route,
                "html_status": html_resp.status_code,
                "html_ok": html_resp.status_code == 200,
                "expected": expected,
                "present": present,
                "position": position,
                "matches_flag": present == expected,
            }

        image_path = found_image_path or urlparse(post.get("image_url", "")).path
        checked_image_url = f"{PUBLIC_URL}{image_path}" if image_path else None
        image_status: int | None = None
        if checked_image_url:
            img_resp = client.get(checked_image_url)
            image_status = img_resp.status_code

    return {
        "post_id": post_id,
        "public_url": PUBLIC_URL,
        "platforms": platforms_report,
        "image_url": checked_image_url,
        "image_status": image_status,
        "all_routes_200": all(info["html_ok"] for info in platforms_report.values()),
        "all_match_flags": all(info["matches_flag"] for info in platforms_report.values()),
    }


if __name__ == "__main__":
    if "--list-tools" in sys.argv[1:]:
        tools = asyncio.run(mcp.list_tools())
        for tool in tools:
            print(tool.name)
        sys.exit(0)
    mcp.run()
