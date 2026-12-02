"""Unit tests for wp-auto-publisher (zero-external-API-key defaults)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from wp_auto_publisher.config import ConfigError, load_config
from wp_auto_publisher.history import HistoryStore
from wp_auto_publisher.image_fetcher import ImageFetchError, fetch_stock_image
from wp_auto_publisher.llm_client import LLMClient, LLMResponse, WebSource, extract_json_object
from wp_auto_publisher.researcher import ResearchBrief, conduct_research
from wp_auto_publisher.wordpress_client import WPPostSummary, WPTerm, WordPressClient
from wp_auto_publisher.writer import slugify, write_article


def _write_sample_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        """
site:
  name: "Test Blog"
  niche_description: "Tech e AI"
  language: "it"
  tone: "Chiaro"
  target_audience: "Professionisti"
  min_words: 600
  max_words: 1000
  editorial_guidelines: "Tono pratico per PMI B2B"
topics:
  pillars:
    - "Automazione"
  news_keywords:
    - "ai"
research:
  fetch_existing_posts_limit: 10
  enable_web_research: true
  internal_links_count: 2
publishing:
  default_status: "publish"
  auto_create_tags: true
  include_sources_section: true
images:
  provider: "auto"
  orientation: "landscape"
  credit_in_caption: true
llm:
  provider: "github_models"
  model: "openai/gpt-4o-mini"
  temperature: 0.5
""".strip(),
        encoding="utf-8",
    )
    return cfg


def test_load_config_validates_missing_wp_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = _write_sample_config(tmp_path)
    for var in ("WP_URL", "WP_USERNAME", "WP_APP_PASSWORD", "GITHUB_TOKEN"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ConfigError) as exc_info:
        load_config(cfg_path, env_path=None, require_wp=True)
    assert "WP_URL" in str(exc_info.value)
    assert "GITHUB_TOKEN" in str(exc_info.value)


def test_load_config_dry_run_requires_only_github_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = _write_sample_config(tmp_path)
    for var in ("WP_URL", "WP_USERNAME", "WP_APP_PASSWORD", "PEXELS_API_KEY", "UNSPLASH_ACCESS_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_builtin_token")

    config = load_config(cfg_path, env_path=None, require_wp=False)
    assert config.site.name == "Test Blog"
    assert config.site.editorial_guidelines == "Tono pratico per PMI B2B"
    assert config.llm.provider == "github_models"
    assert config.secrets.github_token == "ghs_builtin_token"


def test_extract_json_object_from_fences() -> None:
    raw = 'Ecco il risultato:\n```json\n{"title": "Ciao", "tags": ["a", "b"]}\n```'
    parsed = extract_json_object(raw)
    assert parsed["title"] == "Ciao"
    assert parsed["tags"] == ["a", "b"]


def test_slugify() -> None:
    assert slugify("Come usare l'Intelligenza Artificiale nel 2026!") == "come-usare-l-intelligenza-artificiale-nel-2026"


def test_github_models_client_calls_inference_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = _write_sample_config(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_test_token")
    config = load_config(cfg_path, env_path=None, require_wp=False)
    client = LLMClient(config)

    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.status_code = 200
    mock_resp.text = '{"choices": [{"message": {"content": "{\\"ok\\": true}"}}]}'
    mock_resp.headers = {"Content-Type": "application/json"}
    mock_resp.json.return_value = {"choices": [{"message": {"content": '{"ok": true}'}}]}

    with patch("wp_auto_publisher.llm_client.requests.post", return_value=mock_resp) as mock_post:
        res = client.generate("Ciao")
        assert res.text == '{"ok": true}'
        assert mock_post.call_args[0][0] == "https://models.github.ai/inference/chat/completions"


def test_history_store_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    store = HistoryStore.load(path)
    store.record(
        topic="AI agents",
        title="Guida agli agenti AI",
        slug="guida-agenti-ai",
        post_id=42,
        post_url="https://example.com/guida-agenti-ai",
        image_ref="openverse:abc",
    )
    store.save(path)

    reloaded = HistoryStore.load(path)
    assert len(reloaded.entries) == 1
    assert reloaded.entries[0].post_id == 42
    assert "openverse:abc" in reloaded.used_image_refs


def test_conduct_research_filters_hallucinated_internal_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = _write_sample_config(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")
    config = load_config(cfg_path, env_path=None, require_wp=False)

    mock_llm = MagicMock()
    mock_llm.generate.return_value = LLMResponse(
        text=json.dumps(
            {
                "chosen_topic": "Workflow AI per PMI",
                "correlation_rationale": "Espande l'articolo base sull'automazione",
                "target_keywords": ["workflow ai", "pmi"],
                "key_facts": ["Fatto 1", "Fatto 2"],
                "internal_links": [
                    {"title": "Guida Base", "url": "https://tuosito.it/guida-base/", "reason": "Correlato"},
                    {"title": "Inventato", "url": "https://tuosito.it/non-esiste/", "reason": "Fake"},
                ],
                "image_queries": ["modern office laptop"],
                "suggested_category": "Tech",
                "sources": [{"title": "Fonte", "url": "https://example.org/news"}],
            }
        ),
        sources=[WebSource(title="Wiki", url="https://it.wikipedia.org/wiki/Intelligenza_artificiale")],
    )

    existing = [
        WPPostSummary(
            id=1,
            title="Guida Base",
            slug="guida-base",
            link="https://tuosito.it/guida-base/",
            excerpt="Intro",
            date="2026-11-01",
        )
    ]

    with (
        patch("wp_auto_publisher.researcher.fetch_rss_headlines", return_value=[]),
        patch("wp_auto_publisher.researcher.fetch_wikipedia_summaries", return_value=[]),
    ):
        brief = conduct_research(
            config=config,
            llm=mock_llm,
            existing_posts=existing,
            categories=[WPTerm(id=3, name="Tech", slug="tech")],
            history=HistoryStore(),
        )

    assert len(brief.internal_links) == 1
    assert brief.internal_links[0].url == "https://tuosito.it/guida-base/"
    assert len(brief.sources) == 2


def test_write_article_appends_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = _write_sample_config(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")
    config = load_config(cfg_path, env_path=None, require_wp=False)

    mock_llm = MagicMock()
    mock_llm.generate.return_value = LLMResponse(
        text=json.dumps(
            {
                "title": "Workflow AI per PMI",
                "slug": "workflow-ai-per-pmi",
                "excerpt": "Scopri come automatizzare i processi aziendali.",
                "content_html": "<p>Introduzione pratica.</p><h2>Come iniziare</h2><p>Dettagli.</p>",
                "tags": ["AI", "Automazione"],
                "image_alt_text": "Team al lavoro su laptop",
            }
        )
    )

    brief = ResearchBrief(
        chosen_topic="Workflow AI per PMI",
        correlation_rationale="Correlato",
        target_keywords=["ai"],
        key_facts=["Fatto 1"],
        internal_links=[],
        image_queries=["office laptop"],
        suggested_category="Tech",
        sources=[WebSource(title="Report 2026", url="https://example.org/report")],
    )

    article = write_article(config, mock_llm, brief)
    assert "Fonti e approfondimenti" in article.content_html
    assert "https://example.org/report" in article.content_html
    assert article.slug == "workflow-ai-per-pmi"


def test_fetch_stock_image_uses_openverse_without_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = _write_sample_config(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")
    for var in ("PEXELS_API_KEY", "UNSPLASH_ACCESS_KEY"):
        monkeypatch.delenv(var, raising=False)
    config = load_config(cfg_path, env_path=None, require_wp=False)

    openverse_resp = MagicMock()
    openverse_resp.raise_for_status.return_value = None
    openverse_resp.json.return_value = {
        "results": [
            {
                "id": "old-1",
                "creator": "Old",
                "url": "https://img.example/old.jpg",
                "foreign_landing_url": "https://openverse.org/old",
                "license": "cc0",
            },
            {
                "id": "new-2",
                "creator": "Mario Rossi",
                "url": "https://img.example/new.jpg",
                "foreign_landing_url": "https://openverse.org/new",
                "license": "by",
            },
        ]
    }
    img_resp = MagicMock()
    img_resp.raise_for_status.return_value = None
    img_resp.headers = {"Content-Type": "image/jpeg"}
    img_resp.content = b"fake-jpeg-bytes"

    with patch("wp_auto_publisher.image_fetcher.requests.get", side_effect=[openverse_resp, img_resp]):
        result = fetch_stock_image(
            config=config,
            queries=["office laptop"],
            slug="test-slug",
            alt_text="Alt",
            used_refs={"openverse:old-1"},
        )

    assert result.provider == "openverse"
    assert result.image_ref == "openverse:new-2"
    assert result.filename == "test-slug.jpg"
    assert "Mario Rossi" in result.caption


def test_fetch_stock_image_falls_back_to_wikimedia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = _write_sample_config(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")
    config = load_config(cfg_path, env_path=None, require_wp=False)

    empty_openverse = MagicMock()
    empty_openverse.raise_for_status.return_value = None
    empty_openverse.json.return_value = {"results": []}

    wiki_resp = MagicMock()
    wiki_resp.raise_for_status.return_value = None
    wiki_resp.json.return_value = {
        "query": {
            "pages": {
                "777": {
                    "imageinfo": [
                        {
                            "url": "https://upload.wikimedia.org/pic.jpg",
                            "width": 1200,
                            "height": 800,
                            "mediatype": "BITMAP",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Pic.jpg",
                            "extmetadata": {
                                "Artist": {"value": "Wiki Author"},
                                "LicenseShortName": {"value": "CC BY-SA 4.0"},
                            },
                        }
                    ]
                }
            }
        }
    }

    img_resp = MagicMock()
    img_resp.raise_for_status.return_value = None
    img_resp.headers = {"Content-Type": "image/jpeg"}
    img_resp.content = b"wiki-jpeg"

    with patch(
        "wp_auto_publisher.image_fetcher.requests.get",
        side_effect=[empty_openverse, wiki_resp, img_resp],
    ):
        result = fetch_stock_image(config, ["office"], "wiki-slug", "Alt", set())

    assert result.provider == "wikimedia"
    assert result.image_ref == "wikimedia:777"


def test_fetch_stock_image_raises_when_none_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = _write_sample_config(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "fake")
    config = load_config(cfg_path, env_path=None, require_wp=False)

    empty_resp = MagicMock()
    empty_resp.raise_for_status.return_value = None
    empty_resp.json.return_value = {"results": [], "query": {"pages": {}}}

    with patch("wp_auto_publisher.image_fetcher.requests.get", return_value=empty_resp):
        with pytest.raises(ImageFetchError):
            fetch_stock_image(config, ["nonexistent"], "slug", "alt", set())


def test_wordpress_client_creates_post_and_media() -> None:
    wp = WordPressClient("https://example.com", "admin", "abcd 1234")
    with patch.object(wp, "_request") as mock_req:
        mock_req.side_effect = [
            {"id": 55, "source_url": "https://example.com/wp-content/uploads/pic.jpg"},
            {"id": 55},
            {"id": 99, "link": "https://example.com/nuovo-post/"},
        ]
        media_id, url = wp.upload_media(b"bytes", "pic.jpg", "image/jpeg", alt_text="Alt", caption="Cap")
        assert media_id == 55
        assert url.endswith("pic.jpg")

        created = wp.create_post(
            title="Titolo",
            content_html="<p>Testo</p>",
            slug="titolo",
            excerpt="Estratto",
            status="publish",
            featured_media_id=media_id,
            category_ids=[1],
            tag_ids=[2, 3],
        )
        assert created["id"] == 99
