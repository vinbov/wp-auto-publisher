"""Configuration loading and validation for wp-auto-publisher."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


@dataclass(frozen=True)
class SiteConfig:
    name: str
    niche_description: str
    language: str
    tone: str
    target_audience: str
    min_words: int
    max_words: int
    editorial_guidelines: str = ""


@dataclass(frozen=True)
class TopicsConfig:
    pillars: list[str]
    news_keywords: list[str] = field(default_factory=list)
    rss_feeds: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ResearchConfig:
    fetch_existing_posts_limit: int = 50
    enable_web_research: bool = True
    internal_links_count: int = 2


@dataclass(frozen=True)
class PublishingConfig:
    default_status: str = "publish"
    default_category: str = ""
    auto_create_tags: bool = True
    include_sources_section: bool = True


@dataclass(frozen=True)
class ImagesConfig:
    provider: str = "auto"
    orientation: str = "landscape"
    credit_in_caption: bool = True


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "openrouter"
    model: str = "google/gemma-4-26b-a4b-it:free"
    temperature: float = 0.7


@dataclass(frozen=True)
class SecretsConfig:
    wp_url: str
    wp_username: str
    wp_app_password: str
    openrouter_api_key: str
    github_token: str
    gemini_api_key: str
    openai_api_key: str
    pexels_api_key: str
    unsplash_access_key: str


@dataclass(frozen=True)
class AppConfig:
    site: SiteConfig
    topics: TopicsConfig
    research: ResearchConfig
    publishing: PublishingConfig
    images: ImagesConfig
    llm: LLMConfig
    secrets: SecretsConfig
    history_path: Path
    output_dir: Path


class ConfigError(ValueError):
    """Raised when configuration or required credentials are invalid."""


def _require_dict(raw: dict[str, Any], key: str) -> dict[str, Any]:
    val = raw.get(key)
    if not isinstance(val, dict):
        raise ConfigError(f"Sezione '{key}' mancante o non valida in config.yaml.")
    return val


def load_config(
    config_path: str | Path = "config.yaml",
    env_path: str | Path | None = ".env",
    require_wp: bool = True,
) -> AppConfig:
    """Load YAML configuration and environment variables."""
    if env_path is not None and Path(env_path).exists():
        load_dotenv(env_path)
    else:
        load_dotenv()

    cfg_file = Path(config_path)
    if not cfg_file.exists():
        raise ConfigError(f"File di configurazione non trovato: {cfg_file}")

    with cfg_file.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    site_raw = _require_dict(raw, "site")
    topics_raw = _require_dict(raw, "topics")
    research_raw = raw.get("research", {})
    publishing_raw = raw.get("publishing", {})
    images_raw = raw.get("images", {})
    llm_raw = raw.get("llm", {})

    pillars = [str(p).strip() for p in topics_raw.get("pillars", []) if str(p).strip()]
    if not pillars:
        raise ConfigError("Devi specificare almeno un argomento in 'topics.pillars' in config.yaml.")

    site = SiteConfig(
        name=str(site_raw.get("name", "Il Mio Blog")).strip(),
        niche_description=str(site_raw.get("niche_description", "")).strip(),
        language=str(site_raw.get("language", "it")).strip().lower(),
        tone=str(site_raw.get("tone", "Professionale e chiaro")).strip(),
        target_audience=str(site_raw.get("target_audience", "Lettori interessati al settore")).strip(),
        min_words=int(site_raw.get("min_words", 800)),
        max_words=int(site_raw.get("max_words", 1400)),
        editorial_guidelines=str(site_raw.get("editorial_guidelines", "")).strip(),
    )

    topics = TopicsConfig(
        pillars=pillars,
        news_keywords=[str(k).strip() for k in topics_raw.get("news_keywords", []) if str(k).strip()],
        rss_feeds=[str(u).strip() for u in topics_raw.get("rss_feeds", []) if str(u).strip()],
    )

    research = ResearchConfig(
        fetch_existing_posts_limit=max(1, min(100, int(research_raw.get("fetch_existing_posts_limit", 50)))),
        enable_web_research=bool(research_raw.get("enable_web_research", True)),
        internal_links_count=max(0, min(5, int(research_raw.get("internal_links_count", 2)))),
    )

    default_status = str(publishing_raw.get("default_status", "publish")).strip().lower()
    if default_status not in {"publish", "draft", "pending"}:
        raise ConfigError(f"publishing.default_status non valido: '{default_status}' (usa publish, draft o pending).")

    publishing = PublishingConfig(
        default_status=default_status,
        default_category=str(publishing_raw.get("default_category", "")).strip(),
        auto_create_tags=bool(publishing_raw.get("auto_create_tags", True)),
        include_sources_section=bool(publishing_raw.get("include_sources_section", True)),
    )

    img_provider = str(images_raw.get("provider", "auto")).strip().lower()
    valid_img_providers = {"auto", "openverse", "wikimedia", "pexels", "unsplash"}
    if img_provider not in valid_img_providers:
        raise ConfigError(f"images.provider non valido: '{img_provider}'.")

    images = ImagesConfig(
        provider=img_provider,
        orientation=str(images_raw.get("orientation", "landscape")).strip().lower(),
        credit_in_caption=bool(images_raw.get("credit_in_caption", True)),
    )

    llm_provider = str(llm_raw.get("provider", "openrouter")).strip().lower()
    if llm_provider not in {"openrouter", "github_models", "gemini", "openai"}:
        raise ConfigError(
            f"llm.provider non valido: '{llm_provider}' (usa openrouter, github_models, gemini o openai)."
        )

    llm = LLMConfig(
        provider=llm_provider,
        model=str(llm_raw.get("model", "google/gemma-4-26b-a4b-it:free")).strip(),
        temperature=float(llm_raw.get("temperature", 0.7)),
    )

    secrets = SecretsConfig(
        wp_url=os.getenv("WP_URL", "").strip().rstrip("/"),
        wp_username=os.getenv("WP_USERNAME", "").strip(),
        wp_app_password=os.getenv("WP_APP_PASSWORD", "").strip(),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        github_token=os.getenv("GITHUB_TOKEN", "").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        pexels_api_key=os.getenv("PEXELS_API_KEY", "").strip(),
        unsplash_access_key=os.getenv("UNSPLASH_ACCESS_KEY", "").strip(),
    )

    _validate_secrets(secrets, llm.provider, images.provider, require_wp=require_wp)

    base_dir = cfg_file.resolve().parent
    return AppConfig(
        site=site,
        topics=topics,
        research=research,
        publishing=publishing,
        images=images,
        llm=llm,
        secrets=secrets,
        history_path=base_dir / "data" / "published_history.json",
        output_dir=base_dir / "output",
    )


def _validate_secrets(
    secrets: SecretsConfig,
    llm_provider: str,
    image_provider: str,
    require_wp: bool,
) -> None:
    missing: list[str] = []

    if require_wp:
        if not secrets.wp_url:
            missing.append("WP_URL")
        elif not secrets.wp_url.startswith(("http://", "https://")):
            raise ConfigError("WP_URL deve iniziare con https:// o http://")
        if not secrets.wp_username:
            missing.append("WP_USERNAME")
        if not secrets.wp_app_password:
            missing.append("WP_APP_PASSWORD")

    if llm_provider == "openrouter" and not secrets.openrouter_api_key:
        missing.append("OPENROUTER_API_KEY")
    elif llm_provider == "github_models" and not secrets.github_token:
        missing.append("GITHUB_TOKEN (automatico su GitHub Actions)")
    elif llm_provider == "gemini" and not secrets.gemini_api_key:
        missing.append("GEMINI_API_KEY")
    elif llm_provider == "openai" and not secrets.openai_api_key:
        missing.append("OPENAI_API_KEY")

    if image_provider == "pexels" and not secrets.pexels_api_key:
        missing.append("PEXELS_API_KEY")
    elif image_provider == "unsplash" and not secrets.unsplash_access_key:
        missing.append("UNSPLASH_ACCESS_KEY")

    if missing:
        raise ConfigError(
            "Variabili mancanti: "
            + ", ".join(missing)
            + ". Configurale nei GitHub Secrets o nel file .env."
        )
