"""Free stock/CC image fetcher (Openverse & Wikimedia Commons require zero API keys)."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

import requests

from wp_auto_publisher.config import AppConfig


_TAG_RE = re.compile(r"<[^>]+>")
_USER_AGENT = "wp-auto-publisher/0.2 (+https://github.com)"


@dataclass(frozen=True)
class ImageResult:
    data: bytes
    filename: str
    mime_type: str
    alt_text: str
    caption: str
    image_ref: str
    provider: str


class ImageFetchError(RuntimeError):
    """Raised when no image could be fetched."""


def fetch_stock_image(
    config: AppConfig,
    queries: list[str],
    slug: str,
    alt_text: str,
    used_refs: set[str],
) -> ImageResult:
    """Search free image catalogs (Openverse/Wikimedia without keys, plus optional Pexels/Unsplash)."""
    providers = _resolve_provider_order(config)
    errors: list[str] = []

    for provider in providers:
        for query in queries:
            try:
                candidate = _search_provider(
                    provider=provider,
                    config=config,
                    query=query,
                    used_refs=used_refs,
                )
                if candidate is None:
                    continue

                img_url, photographer, source_url, license_label, image_ref = candidate
                img_resp = requests.get(
                    img_url,
                    headers={"User-Agent": _USER_AGENT},
                    timeout=30,
                )
                img_resp.raise_for_status()
                content_type = img_resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip().lower()
                if not content_type.startswith("image/"):
                    continue
                ext = "png" if "png" in content_type else "webp" if "webp" in content_type else "jpg"
                caption = _build_caption(
                    include_credit=config.images.credit_in_caption,
                    photographer=photographer,
                    source_url=source_url,
                    provider=provider,
                    license_label=license_label,
                )
                return ImageResult(
                    data=img_resp.content,
                    filename=f"{slug}.{ext}",
                    mime_type=content_type,
                    alt_text=alt_text,
                    caption=caption,
                    image_ref=image_ref,
                    provider=provider,
                )
            except Exception as exc:
                errors.append(f"{provider} ('{query}'): {exc}")

    raise ImageFetchError(
        "Impossibile trovare/scaricare un'immagine. Dettagli: "
        + ("; ".join(errors) if errors else "nessun risultato trovato per le query.")
    )


def _build_caption(
    include_credit: bool,
    photographer: str,
    source_url: str,
    provider: str,
    license_label: str,
) -> str:
    if not include_credit:
        return ""
    author = html.escape(photographer or "Autore")
    prov_label = "Wikimedia Commons" if provider == "wikimedia" else provider.capitalize()
    lic = f" ({html.escape(license_label)})" if license_label else ""
    return f'Foto di <a href="{html.escape(source_url, quote=True)}" target="_blank" rel="noopener noreferrer">{author}</a> via {prov_label}{lic}'


def _resolve_provider_order(config: AppConfig) -> list[str]:
    choice = config.images.provider
    if choice != "auto":
        return [choice]

    order: list[str] = []
    if config.secrets.pexels_api_key:
        order.append("pexels")
    if config.secrets.unsplash_access_key:
        order.append("unsplash")
    # Zero-key providers always available as default
    order.extend(["openverse", "wikimedia"])
    return order


def _search_provider(
    provider: str,
    config: AppConfig,
    query: str,
    used_refs: set[str],
) -> tuple[str, str, str, str, str] | None:
    orientation = config.images.orientation
    if provider == "openverse":
        return _search_openverse(query=query, orientation=orientation, used_refs=used_refs)
    if provider == "wikimedia":
        return _search_wikimedia(query=query, orientation=orientation, used_refs=used_refs)
    if provider == "pexels":
        return _search_pexels(config.secrets.pexels_api_key, query, orientation, used_refs)
    if provider == "unsplash":
        return _search_unsplash(config.secrets.unsplash_access_key, query, orientation, used_refs)
    return None


def _search_openverse(
    query: str,
    orientation: str,
    used_refs: set[str],
) -> tuple[str, str, str, str, str] | None:
    params: dict[str, str | int] = {
        "q": query,
        "page_size": 15,
        "license_type": "commercial",
        "category": "photograph",
    }
    if orientation == "landscape":
        params["aspect_ratio"] = "wide"
    elif orientation == "portrait":
        params["aspect_ratio"] = "tall"
    elif orientation == "square":
        params["aspect_ratio"] = "square"

    resp = requests.get(
        "https://api.openverse.org/v1/images/",
        headers={"User-Agent": _USER_AGENT},
        params=params,
        timeout=20,
    )
    resp.raise_for_status()
    for photo in resp.json().get("results", []):
        photo_id = str(photo.get("id", "")).strip()
        if not photo_id:
            continue
        ref = f"openverse:{photo_id}"
        if ref in used_refs:
            continue
        img_url = str(photo.get("url") or photo.get("compressed_image_url") or "").strip()
        if not img_url or img_url.lower().endswith(".svg"):
            continue
        creator = str(photo.get("creator") or "Openverse Contributor").strip()
        landing = str(photo.get("foreign_landing_url") or "https://openverse.org").strip()
        lic = str(photo.get("license") or "CC").upper()
        return img_url, creator, landing, lic, ref
    return None


def _search_wikimedia(
    query: str,
    orientation: str,
    used_refs: set[str],
) -> tuple[str, str, str, str, str] | None:
    resp = requests.get(
        "https://commons.wikimedia.org/w/api.php",
        headers={"User-Agent": _USER_AGENT},
        params={
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"File:{query}",
            "gsrnamespace": "6",
            "gsrlimit": "12",
            "prop": "imageinfo",
            "iiprop": "url|size|mediatype|extmetadata",
        },
        timeout=20,
    )
    resp.raise_for_status()
    pages = (resp.json().get("query") or {}).get("pages") or {}
    for page_id, page in pages.items():
        ref = f"wikimedia:{page_id}"
        if ref in used_refs:
            continue
        info_list = page.get("imageinfo") or []
        if not info_list:
            continue
        info = info_list[0]
        if info.get("mediatype") != "BITMAP":
            continue
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        if width < 600:
            continue
        if orientation == "landscape" and width < height:
            continue

        img_url = str(info.get("url") or "").strip()
        if not img_url or img_url.lower().endswith((".tif", ".tiff", ".svg")):
            continue

        extmeta = info.get("extmetadata") or {}
        artist_raw = str((extmeta.get("Artist") or {}).get("value") or "Wikimedia Contributor")
        artist = " ".join(_TAG_RE.sub(" ", html.unescape(artist_raw)).split())[:80]
        lic = str((extmeta.get("LicenseShortName") or {}).get("value") or "CC")
        desc_url = str(info.get("descriptionurl") or "https://commons.wikimedia.org")
        return img_url, artist, desc_url, lic, ref
    return None


def _search_pexels(
    api_key: str,
    query: str,
    orientation: str,
    used_refs: set[str],
) -> tuple[str, str, str, str, str] | None:
    resp = requests.get(
        "https://api.pexels.com/v1/search",
        headers={"Authorization": api_key},
        params={"query": query, "orientation": orientation, "per_page": 10},
        timeout=20,
    )
    resp.raise_for_status()
    for photo in resp.json().get("photos", []):
        ref = f"pexels:{photo['id']}"
        if ref in used_refs:
            continue
        src = photo.get("src") or {}
        img_url = src.get("large2x") or src.get("large") or src.get("original")
        if img_url:
            return (
                img_url,
                str(photo.get("photographer", "")),
                str(photo.get("url", "https://www.pexels.com")),
                "Pexels License",
                ref,
            )
    return None


def _search_unsplash(
    access_key: str,
    query: str,
    orientation: str,
    used_refs: set[str],
) -> tuple[str, str, str, str, str] | None:
    resp = requests.get(
        "https://api.unsplash.com/search/photos",
        headers={"Authorization": f"Client-ID {access_key}"},
        params={"query": query, "orientation": orientation, "per_page": 10},
        timeout=20,
    )
    resp.raise_for_status()
    for photo in resp.json().get("results", []):
        ref = f"unsplash:{photo['id']}"
        if ref in used_refs:
            continue
        urls = photo.get("urls") or {}
        img_url = urls.get("regular") or urls.get("full")
        user = photo.get("user") or {}
        links = photo.get("links") or {}
        if img_url:
            return (
                img_url,
                str(user.get("name", "")),
                str(links.get("html", "https://unsplash.com")),
                "Unsplash License",
                ref,
            )
    return None
