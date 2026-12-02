"""WordPress REST API v2 client for reading context, uploading media, and publishing posts."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


_TAG_RE = re.compile(r"<[^>]+>")


def _clean_wp_text(raw: str) -> str:
    without_tags = _TAG_RE.sub(" ", raw or "")
    return " ".join(html.unescape(without_tags).split())


@dataclass(frozen=True)
class WPPostSummary:
    id: int
    title: str
    slug: str
    link: str
    excerpt: str
    date: str


@dataclass(frozen=True)
class WPTerm:
    id: int
    name: str
    slug: str


class WordPressError(RuntimeError):
    """Raised when WordPress REST API returns an error."""


class WordPressClient:
    """HTTP client for WordPress REST API v2 using Application Passwords."""

    def __init__(self, wp_url: str, username: str, app_password: str, timeout: int = 30) -> None:
        self.base_url = wp_url.rstrip("/")
        self.api_base = f"{self.base_url}/wp-json/wp/v2"
        self.timeout = timeout

        self.session = requests.Session()
        self.session.auth = (username, app_password)
        self.session.headers.update(
            {
                "User-Agent": "wp-auto-publisher/0.1 (+https://github.com)",
                "Accept": "application/json",
            }
        )
        retry = Retry(
            total=3,
            backoff_factor=1.0,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST"],
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def _request(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        url = f"{self.api_base}/{endpoint.lstrip('/')}"
        kwargs.setdefault("timeout", self.timeout)
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            raise WordPressError(f"Errore di rete verso WordPress ({url}): {exc}") from exc

        if not resp.ok:
            detail = resp.text[:400]
            raise WordPressError(
                f"WordPress API ha restituito HTTP {resp.status_code} su {endpoint}: {detail}"
            )
        return resp.json()

    def check_connection(self) -> dict[str, Any]:
        """Verify WordPress URL and Application Password authentication."""
        return self._request("GET", "users/me")

    def fetch_recent_posts(self, limit: int = 50) -> list[WPPostSummary]:
        """Fetch recent published posts for topic correlation and internal linking."""
        per_page = max(1, min(100, limit))
        data = self._request(
            "GET",
            "posts",
            params={
                "per_page": per_page,
                "status": "publish",
                "_fields": "id,title,slug,link,excerpt,date",
            },
        )
        results: list[WPPostSummary] = []
        for item in data:
            title_raw = (item.get("title") or {}).get("rendered", "")
            excerpt_raw = (item.get("excerpt") or {}).get("rendered", "")
            results.append(
                WPPostSummary(
                    id=int(item["id"]),
                    title=_clean_wp_text(title_raw),
                    slug=str(item.get("slug", "")),
                    link=str(item.get("link", "")),
                    excerpt=_clean_wp_text(excerpt_raw),
                    date=str(item.get("date", "")),
                )
            )
        return results

    def fetch_categories(self) -> list[WPTerm]:
        data = self._request(
            "GET",
            "categories",
            params={"per_page": 100, "_fields": "id,name,slug"},
        )
        return [
            WPTerm(id=int(c["id"]), name=html.unescape(str(c["name"])), slug=str(c["slug"]))
            for c in data
        ]

    def fetch_tags(self) -> list[WPTerm]:
        data = self._request(
            "GET",
            "tags",
            params={"per_page": 100, "_fields": "id,name,slug"},
        )
        return [
            WPTerm(id=int(t["id"]), name=html.unescape(str(t["name"])), slug=str(t["slug"]))
            for t in data
        ]

    def resolve_category_id(self, preferred_name: str, existing: list[WPTerm]) -> int | None:
        if not preferred_name:
            return None
        needle = preferred_name.strip().lower()
        for term in existing:
            if term.slug.lower() == needle or term.name.lower() == needle:
                return term.id
        return None

    def resolve_or_create_tags(self, tag_names: list[str], auto_create: bool = True) -> list[int]:
        if not tag_names:
            return []
        existing = self.fetch_tags()
        by_name = {t.name.lower(): t.id for t in existing}
        by_slug = {t.slug.lower(): t.id for t in existing}

        ids: list[int] = []
        for raw_name in tag_names:
            name = raw_name.strip()
            if not name:
                continue
            key = name.lower()
            if key in by_name:
                ids.append(by_name[key])
                continue
            slug_key = re.sub(r"[^a-z0-9]+", "-", key).strip("-")
            if slug_key in by_slug:
                ids.append(by_slug[slug_key])
                continue
            if not auto_create:
                continue

            url = f"{self.api_base}/tags"
            resp = self.session.post(url, json={"name": name}, timeout=self.timeout)
            if resp.ok:
                created = resp.json()
                tag_id = int(created["id"])
                ids.append(tag_id)
                by_name[key] = tag_id
            elif resp.status_code == 400:
                try:
                    err_data = resp.json()
                    term_id = (err_data.get("data") or {}).get("term_id")
                    if term_id:
                        ids.append(int(term_id))
                except ValueError:
                    pass
        return list(dict.fromkeys(ids))

    def upload_media(
        self,
        image_bytes: bytes,
        filename: str,
        mime_type: str,
        alt_text: str = "",
        caption: str = "",
    ) -> tuple[int, str]:
        """Upload an image to WordPress Media Library and set alt_text/caption."""
        headers = {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Type": mime_type,
        }
        uploaded = self._request("POST", "media", headers=headers, data=image_bytes, timeout=60)
        media_id = int(uploaded["id"])
        source_url = str(uploaded.get("source_url", ""))

        if alt_text or caption:
            meta_payload: dict[str, str] = {}
            if alt_text:
                meta_payload["alt_text"] = alt_text
            if caption:
                meta_payload["caption"] = caption
            self._request("POST", f"media/{media_id}", json=meta_payload)

        return media_id, source_url

    def create_post(
        self,
        title: str,
        content_html: str,
        slug: str,
        excerpt: str,
        status: str = "publish",
        featured_media_id: int | None = None,
        category_ids: list[int] | None = None,
        tag_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create and publish (or save as draft) a WordPress post."""
        payload: dict[str, Any] = {
            "title": title,
            "content": content_html,
            "slug": slug,
            "excerpt": excerpt,
            "status": status,
        }
        if featured_media_id is not None:
            payload["featured_media"] = featured_media_id
        if category_ids:
            payload["categories"] = category_ids
        if tag_ids:
            payload["tags"] = tag_ids

        return self._request("POST", "posts", json=payload)
