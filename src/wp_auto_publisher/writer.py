"""Article drafting module producing clean WordPress-ready HTML and SEO metadata."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass

from wp_auto_publisher.config import AppConfig
from wp_auto_publisher.llm_client import LLMClient, LLMError, extract_json_object
from wp_auto_publisher.researcher import ResearchBrief


@dataclass
class DraftArticle:
    title: str
    slug: str
    excerpt: str
    content_html: str
    tags: list[str]
    category: str
    image_alt_text: str
    image_queries: list[str]


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized.lower()).strip("-")
    return slug[:80] or "articolo-approfondimento"


def write_article(config: AppConfig, llm: LLMClient, brief: ResearchBrief) -> DraftArticle:
    """Draft a complete, well-structured HTML article from a ResearchBrief."""
    facts_block = "\n".join(f"- {f}" for f in brief.key_facts) or "- Approfondimento pratico sul tema"
    internal_links_block = "\n".join(
        f'- Ancora consigliata su "{l.title}": {l.url} (motivo: {l.reason})'
        for l in brief.internal_links
    ) or "(Nessun link interno richiesto)"

    guidelines_block = (
        f"\nLINEE GUIDA EDITORIALI DEL BRAND:\n{config.site.editorial_guidelines}\n"
        if config.site.editorial_guidelines
        else ""
    )

    prompt = f"""Sei un autore esperto e SEO copywriter per "{config.site.name}".
Scrivi un articolo completo e originale basato sulla seguente ricerca editoriale.

SPECIFICHE EDITORIALI:
- Lingua: {config.site.language}
- Tono di voce: {config.site.tone}
- Pubblico target: {config.site.target_audience}
- Lunghezza target: tra {config.site.min_words} e {config.site.max_words} parole
- Argomento scelto: {brief.chosen_topic}
- Correlazione col sito: {brief.correlation_rationale}
- Parole chiave target: {", ".join(brief.target_keywords)}{guidelines_block}

PUNTI CHIAVE E DATI EMERSI DALLA RICERCA:
{facts_block}

LINK INTERNI DA INTEGRARE NATURALMENTE NEL TESTO (usa esattamente questi URL in tag <a href="...">):
{internal_links_block}

REGOLE DI FORMATTAZIONE HTML:
1. Usa HTML semantico pulito compatibile con WordPress: <p>, <h2>, <h3>, <ul>, <li>, <strong>, <blockquote>, <a href="...">.
2. NON inserire <h1> (WordPress usa il titolo del post come H1) e NON inserire <html>, <head>, <body> o stili inline.
3. Inizia direttamente con un'introduzione coinvolgente (<p>...</p>), poi struttura con sottotitoli <h2> chiari, esempi pratici e una conclusione con spunti azionabili.
4. Non inventare statistiche o citazioni non supportate dai fatti forniti.

Rispondi ESCLUSIVAMENTE con un oggetto JSON valido con questa struttura esatta:
{{
  "title": "Titolo SEO accattivante (max 70 caratteri consigliati)",
  "slug": "slug-url-ottimizzato",
  "excerpt": "Meta description / riassunto efficace (130-160 caratteri)",
  "content_html": "<p>Testo completo in HTML...</p>",
  "tags": ["tag1", "tag2", "tag3", "tag4"],
  "image_alt_text": "Descrizione accessibile e pertinente dell'immagine in evidenza in {config.site.language}"
}}"""

    # Free models sometimes return broken or cut-off JSON: ask again before failing.
    data: dict = {}
    for attempt in range(1, 4):
        llm_resp = llm.generate(prompt, use_web_search=False)
        try:
            data = extract_json_object(llm_resp.text)
            break
        except LLMError as exc:
            print(f"      [Scrittura] tentativo {attempt} con JSON non valido: {str(exc)[:200]}")
            if attempt == 3:
                raise

    title = str(data.get("title", brief.chosen_topic)).strip()
    raw_slug = str(data.get("slug", "")).strip() or title
    slug = slugify(raw_slug)
    excerpt = str(data.get("excerpt", "")).strip()
    content_html = str(data.get("content_html", "")).strip()
    if not content_html:
        raise ValueError("Il modello ha generato un contenuto HTML vuoto.")

    if config.publishing.include_sources_section and brief.sources:
        items_html = "".join(
            f'<li><a href="{html.escape(s.url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(s.title)}</a></li>'
            for s in brief.sources
        )
        content_html += f"\n<h2>Fonti e approfondimenti</h2>\n<ul>\n{items_html}\n</ul>"

    tags = [str(t).strip() for t in data.get("tags", []) if str(t).strip()][:6]
    category = config.publishing.default_category or brief.suggested_category
    alt_text = str(data.get("image_alt_text", title)).strip()

    return DraftArticle(
        title=title,
        slug=slug,
        excerpt=excerpt,
        content_html=content_html,
        tags=tags,
        category=category,
        image_alt_text=alt_text,
        image_queries=brief.image_queries,
    )
