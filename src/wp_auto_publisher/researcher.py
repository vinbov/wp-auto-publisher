"""Topic research engine combining existing site content, RSS/News, Wikipedia, and LLM analysis."""

from __future__ import annotations

import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

from wp_auto_publisher.config import AppConfig
from wp_auto_publisher.history import HistoryStore
from wp_auto_publisher.llm_client import LLMClient, WebSource, extract_json_object
from wp_auto_publisher.wordpress_client import WPPostSummary, WPTerm


_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class InternalLinkSuggestion:
    title: str
    url: str
    reason: str


@dataclass
class ResearchBrief:
    chosen_topic: str
    correlation_rationale: str
    target_keywords: list[str]
    key_facts: list[str]
    internal_links: list[InternalLinkSuggestion]
    image_queries: list[str]
    suggested_category: str
    sources: list[WebSource] = field(default_factory=list)


def fetch_rss_headlines(feeds: list[str], timeout: int = 12) -> list[dict[str, str]]:
    """Fetch recent headlines from RSS/Atom feeds using stdlib XML parsing."""
    headlines: list[dict[str, str]] = []
    headers = {"User-Agent": "wp-auto-publisher/0.2"}

    for url in feeds:
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception:
            continue

        for item in root.findall(".//item")[:6]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if title:
                headlines.append({"title": title, "url": link})

        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns)[:6]:
            title = (entry.findtext("atom:title", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
            if title:
                headlines.append({"title": title, "url": link})

    return headlines[:20]


def fetch_wikipedia_summaries(keywords: list[str], language: str, timeout: int = 10) -> list[dict[str, str]]:
    """Fetch background snippets and canonical URLs from Wikipedia without any API key."""
    lang = (language or "it").lower()
    api_url = f"https://{lang}.wikipedia.org/w/api.php"
    headers = {"User-Agent": "wp-auto-publisher/0.2 (https://github.com)"}
    results: list[dict[str, str]] = []
    seen_titles: set[str] = set()

    for kw in keywords[:3]:
        try:
            resp = requests.get(
                api_url,
                headers=headers,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": kw,
                    "srlimit": 2,
                    "format": "json",
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            items = (resp.json().get("query") or {}).get("search") or []
            for item in items:
                title = str(item.get("title", "")).strip()
                if not title or title in seen_titles:
                    continue
                seen_titles.add(title)
                snippet = " ".join(html.unescape(_TAG_RE.sub(" ", str(item.get("snippet", "")))).split())
                page_url = f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
                results.append({"title": title, "snippet": snippet, "url": page_url})
        except Exception:
            continue

    return results[:6]


def build_google_news_rss_urls(keywords: list[str], language: str) -> list[str]:
    lang = language.lower() or "it"
    country = "IT" if lang == "it" else "US"
    urls: list[str] = []
    for kw in keywords[:4]:
        encoded = urllib.parse.quote_plus(kw)
        urls.append(f"https://news.google.com/rss/search?q={encoded}&hl={lang}&gl={country}&ceid={country}:{lang}")
    return urls


def _resolve_redirect_url(url: str) -> str:
    if "vertexaisearch.cloud.google.com/grounding-api-redirect" not in url:
        return url
    try:
        resp = requests.head(url, allow_redirects=True, timeout=4)
        return resp.url or url
    except Exception:
        return url


def conduct_research(
    config: AppConfig,
    llm: LLMClient,
    existing_posts: list[WPPostSummary],
    categories: list[WPTerm],
    history: HistoryStore,
    topic_override: str | None = None,
) -> ResearchBrief:
    """Research a correlated, non-duplicate topic using existing site posts, RSS, and Wikipedia."""
    news_queries = config.topics.news_keywords or config.topics.pillars[:3]
    rss_urls = list(config.topics.rss_feeds)
    if config.research.enable_web_research:
        rss_urls.extend(build_google_news_rss_urls(news_queries, config.site.language))

    headlines = fetch_rss_headlines(rss_urls) if rss_urls else []
    wiki_notes = (
        fetch_wikipedia_summaries([topic_override] if topic_override else news_queries, config.site.language)
        if config.research.enable_web_research
        else []
    )

    existing_posts_block = "\n".join(
        f"- \"{p.title}\" | URL: {p.link} | Estratto: {p.excerpt[:140]}"
        for p in existing_posts[:40]
    ) or "(Nessun articolo esistente trovato sul sito)"

    recent_history_block = "\n".join(
        f"- {item}" for item in history.recent_topics_and_titles(30)
    ) or "(Nessuno storico locale)"

    headlines_block = "\n".join(
        f"- {h['title']} ({h['url']})" for h in headlines
    ) or "(Nessuna news RSS raccolta)"

    wiki_block = "\n".join(
        f"- {w['title']}: {w['snippet']} ({w['url']})" for w in wiki_notes
    ) or "(Nessun riferimento enciclopedico raccolto)"

    categories_block = ", ".join(c.name for c in categories) or "(Nessuna categoria esistente)"
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    override_instruction = (
        f"ARGOMENTO FORZATO DALL'UTENTE: '{topic_override}'. Sviluppa la ricerca attorno a questo argomento, collegandolo comunque agli articoli esistenti del sito."
        if topic_override
        else "Scegli tu il miglior argomento nuovo ma STRETTAMENTE CORRELATO ai pillar del sito e agli articoli già pubblicati (es. approfondimento verticale, caso d'uso pratico, novità recente collegata o guida complementare)."
    )

    guidelines_block = (
        f"\nLINEE GUIDA EDITORIALI DEL SITO:\n{config.site.editorial_guidelines}\n"
        if config.site.editorial_guidelines
        else ""
    )

    prompt = f"""Sei il caporedattore e ricercatore SEO del sito "{config.site.name}".
Data odierna: {today_str}
Lingua degli articoli: {config.site.language}
Nicchia del sito: {config.site.niche_description}
Pubblico target: {config.site.target_audience}
Argomenti principali (pillars): {", ".join(config.topics.pillars)}
Categorie esistenti su WordPress: {categories_block}{guidelines_block}

ARTICOLI GIÀ PUBBLICATI SUL SITO (da NON duplicare, ma da usare per trovare argomenti correlati e link interni):
{existing_posts_block}

ULTIMI ARGOMENTI GIÀ GENERATI NELLO STORICO:
{recent_history_block}

NOTIZIE E TREND RECENTI DAI FEED RSS:
{headlines_block}

CONTESTO ENCICLOPEDICO (WIKIPEDIA):
{wiki_block}

OBIETTIVO:
{override_instruction}
Basati solo su informazioni solide, notizie reali raccolte sopra o principi verificabili del settore.
Seleziona fino a {config.research.internal_links_count} articoli esistenti dal blocco "ARTICOLI GIÀ PUBBLICATI" da linkare internamente perché strettamente correlati (usa SOLO URL esatti presenti nella lista sopra).
Prepara anche 3 query di ricerca fotografica IN INGLESE brevi (2-4 parole) e concrete per trovare una foto libera su Openverse/Wikimedia Commons (es. "modern office laptop", "server room technology").

Rispondi ESCLUSIVAMENTE con un blocco JSON valido con questa struttura esatta:
{{
  "chosen_topic": "Titolo/tema specifico dell'articolo da scrivere",
  "correlation_rationale": "Spiegazione di come l'argomento si collega alla nicchia e agli articoli esistenti",
  "target_keywords": ["keyword 1", "keyword 2", "keyword 3"],
  "key_facts": [
    "Dato, concetto o punto chiave 1 emerso dalla ricerca",
    "Dato, concetto o punto chiave 2",
    "Dato, concetto o punto chiave 3",
    "Dato, concetto o punto chiave 4"
  ],
  "internal_links": [
    {{"title": "Titolo esatto articolo esistente", "url": "https://...", "reason": "Motivo della correlazione"}}
  ],
  "image_queries": [
    "english visual query 1",
    "english visual query 2",
    "english visual query 3"
  ],
  "suggested_category": "Nome di una categoria esistente se pertinente, altrimenti stringa vuota",
  "sources": [
    {{"title": "Nome fonte reale dai feed/Wikipedia sopra", "url": "https://..."}}
  ]
}}"""

    llm_resp = llm.generate(prompt, use_web_search=config.research.enable_web_research)
    data = extract_json_object(llm_resp.text)

    valid_existing_urls = {p.link for p in existing_posts if p.link}
    internal_links: list[InternalLinkSuggestion] = []
    for item in data.get("internal_links", []):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url", "")).strip()
        title = str(item.get("title", "")).strip()
        if url and url in valid_existing_urls and title:
            internal_links.append(
                InternalLinkSuggestion(
                    title=title,
                    url=url,
                    reason=str(item.get("reason", "")).strip(),
                )
            )

    sources_map: dict[str, WebSource] = {}
    for src in data.get("sources", []):
        if isinstance(src, dict) and src.get("url"):
            u = str(src["url"]).strip()
            if u.startswith(("http://", "https://")):
                sources_map[u] = WebSource(title=str(src.get("title", u)).strip(), url=u)

    for g_src in llm_resp.sources:
        resolved = _resolve_redirect_url(g_src.url)
        if resolved.startswith(("http://", "https://")) and "vertexaisearch.cloud.google.com" not in resolved:
            sources_map[resolved] = WebSource(title=g_src.title, url=resolved)

    image_queries = [str(q).strip() for q in data.get("image_queries", []) if str(q).strip()]
    if not image_queries:
        image_queries = ["office laptop workspace", "technology innovation"]

    return ResearchBrief(
        chosen_topic=str(data.get("chosen_topic", topic_override or config.topics.pillars[0])).strip(),
        correlation_rationale=str(data.get("correlation_rationale", "")).strip(),
        target_keywords=[str(k).strip() for k in data.get("target_keywords", []) if str(k).strip()],
        key_facts=[str(f).strip() for f in data.get("key_facts", []) if str(f).strip()],
        internal_links=internal_links[: config.research.internal_links_count],
        image_queries=image_queries,
        suggested_category=str(data.get("suggested_category", "")).strip(),
        sources=list(sources_map.values())[:5],
    )
