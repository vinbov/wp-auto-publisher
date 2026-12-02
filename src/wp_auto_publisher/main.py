"""CLI entrypoint orchestrating research, writing, image upload, and WordPress publishing."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from wp_auto_publisher.config import AppConfig, ConfigError, load_config
from wp_auto_publisher.history import HistoryStore
from wp_auto_publisher.image_fetcher import fetch_stock_image
from wp_auto_publisher.llm_client import LLMClient
from wp_auto_publisher.researcher import conduct_research
from wp_auto_publisher.wordpress_client import WordPressClient
from wp_auto_publisher.writer import write_article


def run_pipeline(
    config: AppConfig,
    dry_run: bool = False,
    topic_override: str | None = None,
    status_override: str | None = None,
) -> int:
    history = HistoryStore.load(config.history_path)
    llm = LLMClient(config)

    wp: WordPressClient | None = None
    existing_posts = []
    categories = []

    if config.secrets.wp_url and config.secrets.wp_username and config.secrets.wp_app_password:
        wp = WordPressClient(
            wp_url=config.secrets.wp_url,
            username=config.secrets.wp_username,
            app_password=config.secrets.wp_app_password,
        )
        print(f"[1/5] Lettura articoli recenti da WordPress ({config.secrets.wp_url})...")
        if not dry_run:
            # Reading posts works without login, so check the Application Password
            # first: otherwise the run fails only at upload, after all the AI work.
            me = wp.check_connection()
            print(f"      Accesso WordPress OK come utente '{me.get('name', '?')}'.")
        existing_posts = wp.fetch_recent_posts(limit=config.research.fetch_existing_posts_limit)
        categories = wp.fetch_categories()
        print(f"      Trovati {len(existing_posts)} articoli esistenti e {len(categories)} categorie.")
    else:
        print("[1/5] Dry-run senza credenziali WordPress: salto la lettura del sito.")

    print("[2/5] Ricerca argomenti correlati e fonti aggiornate...")
    brief = conduct_research(
        config=config,
        llm=llm,
        existing_posts=existing_posts,
        categories=categories,
        history=history,
        topic_override=topic_override,
    )
    print(f"      Argomento selezionato: {brief.chosen_topic}")
    print(f"      Link interni correlati individuati: {len(brief.internal_links)}")

    print("[3/5] Scrittura articolo in HTML...")
    article = write_article(config=config, llm=llm, brief=brief)
    print(f"      Titolo: {article.title} (slug: {article.slug})")

    print("[4/5] Ricerca e download immagine stock...")
    image = fetch_stock_image(
        config=config,
        queries=article.image_queries,
        slug=article.slug,
        alt_text=article.image_alt_text,
        used_refs=set(history.used_image_refs),
    )
    print(f"      Immagine scaricata da {image.provider} ({image.image_ref}, {len(image.data)} byte)")

    target_status = status_override or config.publishing.default_status

    if dry_run:
        out_dir = config.output_dir / article.slug
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "article.html").write_text(article.content_html, encoding="utf-8")
        (out_dir / image.filename).write_bytes(image.data)
        meta = {
            "title": article.title,
            "slug": article.slug,
            "excerpt": article.excerpt,
            "category": article.category,
            "tags": article.tags,
            "status": target_status,
            "image_ref": image.image_ref,
            "image_file": image.filename,
            "correlation_rationale": brief.correlation_rationale,
            "internal_links": [l.url for l in brief.internal_links],
        }
        (out_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[5/5] DRY-RUN completato! Anteprima salvata in: {out_dir}")
        return 0

    assert wp is not None
    print("[5/5] Caricamento immagine e pubblicazione su WordPress...")
    media_id, media_url = wp.upload_media(
        image_bytes=image.data,
        filename=image.filename,
        mime_type=image.mime_type,
        alt_text=image.alt_text,
        caption=image.caption,
    )
    print(f"      Media caricato (ID: {media_id}): {media_url}")

    category_ids: list[int] = []
    cat_id = wp.resolve_category_id(article.category, categories)
    if cat_id is not None:
        category_ids.append(cat_id)

    tag_ids = wp.resolve_or_create_tags(
        article.tags,
        auto_create=config.publishing.auto_create_tags,
    )

    created = wp.create_post(
        title=article.title,
        content_html=article.content_html,
        slug=article.slug,
        excerpt=article.excerpt,
        status=target_status,
        featured_media_id=media_id,
        category_ids=category_ids,
        tag_ids=tag_ids,
    )

    post_id = int(created["id"])
    post_url = str(created.get("link", ""))
    history.record(
        topic=brief.chosen_topic,
        title=article.title,
        slug=article.slug,
        post_id=post_id,
        post_url=post_url,
        image_ref=image.image_ref,
    )
    history.save(config.history_path)
    print(f"      Articolo '{target_status}' pubblicato! ID={post_id} | URL={post_url}")
    return 0


def check_connection(config: AppConfig) -> int:
    wp = WordPressClient(
        wp_url=config.secrets.wp_url,
        username=config.secrets.wp_username,
        app_password=config.secrets.wp_app_password,
    )
    me = wp.check_connection()
    print(f"Connessione WordPress OK! Utente autenticato: {me.get('name')} (ID: {me.get('id')})")
    posts = wp.fetch_recent_posts(limit=5)
    print(f"Articoli recenti letti correttamente: {len(posts)}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ricerca argomenti correlati, scrive articoli e pubblica su WordPress con immagine."
    )
    parser.add_argument("--config", default="config.yaml", help="Percorso del file config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="Genera articolo e immagine in output/ senza pubblicare")
    parser.add_argument("--check-connection", action="store_true", help="Verifica le credenziali WordPress REST API")
    parser.add_argument("--topic", default=None, help="Argomento specifico opzionale per questa esecuzione")
    parser.add_argument(
        "--status",
        choices=["publish", "draft", "pending"],
        default=None,
        help="Sovrascrive publishing.default_status per questa esecuzione",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config(config_path=args.config, require_wp=not args.dry_run)
        if args.check_connection:
            return check_connection(config)
        return run_pipeline(
            config=config,
            dry_run=args.dry_run,
            topic_override=args.topic,
            status_override=args.status,
        )
    except ConfigError as exc:
        print(f"[ERRORE CONFIGURAZIONE] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
