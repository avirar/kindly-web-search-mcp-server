from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

LOGGER = logging.getLogger(__name__)

REDDIT_MAX_CHARS = int(os.environ.get("REDDIT_MAX_CHARS", "20000"))
REDDIT_MAX_COMMENTS = int(os.environ.get("REDDIT_MAX_COMMENTS", "50"))


class RedditError(RuntimeError):
    pass


_URL_RE = re.compile(
    r"^https?://(?:www\.|old\.)?reddit\.com/r/(?P<sub>[^/]+)/"
    r"comments/(?P<thread_id>[a-z0-9]+)"
    r"(?:/[^/?#]*)?/?"
    r"(?:[?#].*)?$"
)


def parse_reddit_url(url: str) -> tuple[str, str]:
    m = _URL_RE.match(url)
    if not m:
        raise RedditError(f"Not a Reddit thread URL: {url}")
    return m.group("sub"), m.group("thread_id")


async def fetch_reddit_thread_markdown(url: str) -> str:
    sub, thread_id = parse_reddit_url(url)
    api_url = f"https://old.reddit.com/r/{sub}/comments/{thread_id}/.json"
    headers = {
        "User-Agent": f"kindly-web-search-mcp-server/0.1",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(api_url, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    if not isinstance(data, list) or len(data) < 2:
        raise RedditError("Unexpected Reddit JSON structure")

    post_listing = data[0]
    comments_listing = data[1]

    post_data = _extract_post_data(post_listing)
    title = post_data.get("title", "Unknown Title")
    author = post_data.get("author", "[deleted]")
    score = post_data.get("score", 0)
    num_comments = post_data.get("num_comments", 0)
    selftext = (post_data.get("selftext") or "").strip()
    created = _format_timestamp(post_data.get("created_utc"))

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"**Posted by u/{author}** | Score: {score} | Comments: {num_comments} | {created}")
    lines.append("")

    if selftext:
        lines.append(selftext)
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## Comments")
    lines.append("")

    comments = _extract_comments(comments_listing, max_comments=REDDIT_MAX_COMMENTS)
    if comments:
        for i, comment in enumerate(comments[:REDDIT_MAX_COMMENTS], 1):
            c_author = comment.get("author", "[deleted]")
            c_score = comment.get("score", 0)
            c_body = (comment.get("body") or "").strip()
            c_created = _format_timestamp(comment.get("created_utc"))

            lines.append(f"### Comment {i} — u/{c_author} ({c_score} points, {c_created})")
            lines.append("")
            lines.append(c_body)
            lines.append("")

            for j, reply in enumerate(comment.get("replies", [])[:5], 1):
                r_author = reply.get("author", "[deleted]")
                r_score = reply.get("score", 0)
                r_body = (reply.get("body") or "").strip()
                lines.append(f"> **u/{r_author}** ({r_score} points):")
                for rl in r_body.split("\n"):
                    lines.append(f"> {rl}")
                lines.append("")

            lines.append("---")
            lines.append("")
    else:
        lines.append("_No comments yet._")
        lines.append("")

    result = "\n".join(lines)
    if len(result) > REDDIT_MAX_CHARS:
        result = result[:REDDIT_MAX_CHARS].rstrip() + "\n\n…(truncated)\n"

    return result


def _extract_post_data(listing: dict[str, Any]) -> dict[str, Any]:
    try:
        children = listing["data"]["children"]
        if children:
            return children[0]["data"]
    except (KeyError, IndexError, TypeError):
        pass
    return {}


def _extract_comments(listing: dict[str, Any], max_comments: int) -> list[dict[str, Any]]:
    comments: list[dict[str, Any]] = []
    try:
        for child in listing["data"]["children"]:
            if len(comments) >= max_comments:
                break
            cdata = child.get("data", {})
            if cdata.get("kind") == "more":
                continue
            body = (cdata.get("body") or "").strip()
            if not body or body in ("[removed]", "[deleted]"):
                continue
            comment = dict(cdata)
            comment["replies"] = []
            replies = cdata.get("replies")
            if isinstance(replies, dict):
                for rchild in replies.get("data", {}).get("children", []):
                    rdata = rchild.get("data", {})
                    if rdata.get("kind") == "more":
                        continue
                    rbody = (rdata.get("body") or "").strip()
                    if not rbody or rbody in ("[removed]", "[deleted]"):
                        continue
                    comment["replies"].append(dict(rdata))
            comments.append(comment)
    except (KeyError, TypeError):
        pass
    return comments


def _format_timestamp(utc: Any) -> str:
    try:
        dt = datetime.fromtimestamp(float(utc), tz=timezone.utc)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""
