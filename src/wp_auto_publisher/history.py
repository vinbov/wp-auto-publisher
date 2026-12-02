"""Persistent history tracking to avoid duplicate topics and stock images."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class PublishedEntry:
    topic: str
    title: str
    slug: str
    post_id: int | None
    post_url: str
    image_ref: str
    published_at: str


@dataclass
class HistoryStore:
    entries: list[PublishedEntry] = field(default_factory=list)
    used_image_refs: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> HistoryStore:
        if not path.exists():
            return cls()
        with path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        entries = [PublishedEntry(**item) for item in raw.get("entries", [])]
        used_images = [str(ref) for ref in raw.get("used_image_refs", [])]
        return cls(entries=entries, used_image_refs=used_images)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "entries": [asdict(e) for e in self.entries[-200:]],
            "used_image_refs": self.used_image_refs[-300:],
        }
        with path.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)

    def record(
        self,
        topic: str,
        title: str,
        slug: str,
        post_id: int | None,
        post_url: str,
        image_ref: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.entries.append(
            PublishedEntry(
                topic=topic,
                title=title,
                slug=slug,
                post_id=post_id,
                post_url=post_url,
                image_ref=image_ref,
                published_at=now,
            )
        )
        if image_ref and image_ref not in self.used_image_refs:
            self.used_image_refs.append(image_ref)

    def recent_topics_and_titles(self, limit: int = 30) -> list[str]:
        items: list[str] = []
        for entry in self.entries[-limit:]:
            if entry.title:
                items.append(entry.title)
            if entry.topic and entry.topic != entry.title:
                items.append(entry.topic)
        return items
