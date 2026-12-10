#!/usr/bin/env python3
"""Collect short, dated RSS headline leads for Media.Events.

Discovery only: it does not verify claims or infer event dates. It uses Python's
standard library and stores only headlines, short excerpts, source metadata, dates,
and links.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
CANDIDATES_FILE = DATA_DIR / "news_candidates.json"
SEEN_FILE = DATA_DIR / "seen_items.json"

MAX_AGE_HOURS = 72
FUTURE_TOLERANCE_MINUTES = 5
MAX_ITEMS_PER_FEED = 30
MAX_CANDIDATES = 500
MAX_SEEN = 3000
MAX_FEED_BYTES = 2_000_000
REQUEST_TIMEOUT_SECONDS = 15

FEEDS: list[dict[str, str]] = [
    {"name": "BBC News — Top Stories", "url": "https://feeds.bbci.co.uk/news/rss.xml", "evidence_class": "independent_media_lead", "region": "global"},
    {"name": "BBC News — World", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "evidence_class": "independent_media_lead", "region": "global"},
    {"name": "NPR — News", "url": "https://feeds.npr.org/1001/rss.xml", "evidence_class": "independent_media_lead", "region": "us"},
    {"name": "The Guardian — World", "url": "https://www.theguardian.com/world/rss", "evidence_class": "independent_media_lead", "region": "global"},
    {"name": "Al Jazeera English", "url": "https://www.aljazeera.com/xml/rss/all.xml", "evidence_class": "independent_media_lead", "region": "global"},
    {"name": "Federal Reserve — Press Releases", "url": "https://www.federalreserve.gov/feeds/press_all.xml", "evidence_class": "official_primary_source", "region": "us"},
    {"name": "SEC — Press Releases", "url": "https://www.sec.gov/news/pressreleases.rss", "evidence_class": "official_primary_source", "region": "us"},
    {"name": "Reuters — Google News discovery feed", "url": "https://news.google.com/rss/search?q=when:24h+site:reuters.com&hl=en-US&gl=US&ceid=US:en", "evidence_class": "aggregator_discovery_only", "region": "global"},
    {"name": "Associated Press — Google News discovery feed", "url": "https://news.google.com/rss/search?q=when:24h+site:apnews.com&hl=en-US&gl=US&ceid=US:en", "evidence_class": "aggregator_discovery_only", "region": "global"},
]

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()

def child_text(node: ET.Element, names: set[str]) -> str:
    for child in list(node):
        if local_name(child.tag) in names:
            value = " ".join("".join(child.itertext()).split())
            if value:
                return value
    return ""

def extract_link(node: ET.Element) -> str:
    for child in list(node):
        if local_name(child.tag) == "link":
            href = child.attrib.get("href", "").strip()
            if href:
                rel = child.attrib.get("rel", "alternate").lower()
                if rel in ("alternate", ""):
                    return href
            value = (child.text or "").strip()
            if value:
                return value
    return ""

def parse_datetime(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        result = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (TypeError, ValueError, OverflowError):
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)

def clean_excerpt(value: str, limit: int = 220) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]*>", " ", value)
    value = re.sub(r"<!\[CDATA\[|\]\]>", " ", value)
    value = " ".join(value.split())
    if len(value) > limit:
        value = value[: limit - 1].rsplit(" ", 1)[0] + "…"
    return value

def canonicalize_url(value: str) -> str:
    value = html.unescape((value or "").strip())
    if not value:
        return ""
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return ""
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        kept = [
            (key, val) for key, val in query
            if not (
                key.lower().startswith("utm_")
                or key.lower().startswith("at_")
                or key.lower() in {"fbclid", "gclid", "ocid", "cmpid", "ref", "ref_src"}
            )
        ]
        return urllib.parse.urlunsplit((
            parsed.scheme.lower(), parsed.netloc.lower(), parsed.path,
            urllib.parse.urlencode(kept, doseq=True), "",
        ))
    except ValueError:
        return ""

def item_nodes(root: ET.Element) -> list[ET.Element]:
    return [node for node in root.iter() if local_name(node.tag) in {"item", "entry"}][:MAX_ITEMS_PER_FEED]

def fetch_feed(feed: dict[str, str]) -> tuple[list[dict[str, Any]], str | None]:
    request = urllib.request.Request(
        feed["url"],
        headers={
            "User-Agent": "MediaEvents-RSS-Radar/1.0 (+https://github.com/salahmedstudy-max/-usmle.medicine)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            payload = response.read(MAX_FEED_BYTES + 1)
        if len(payload) > MAX_FEED_BYTES:
            return [], "feed_too_large"
        root = ET.fromstring(payload)
    except urllib.error.HTTPError as exc:
        return [], f"http_{exc.code}"
    except urllib.error.URLError as exc:
        return [], f"network_error: {getattr(exc, 'reason', 'unknown')}"
    except TimeoutError:
        return [], "timeout"
    except ET.ParseError:
        return [], "invalid_xml"
    except Exception as exc:
        return [], f"fetch_error: {type(exc).__name__}"

    rows: list[dict[str, Any]] = []
    now = utc_now()
    for node in item_nodes(root):
        title = child_text(node, {"title"})
        link = canonicalize_url(extract_link(node))
        if not title or not link:
            continue

        published_raw = child_text(node, {"pubdate", "published", "updated", "issued", "date", "created"})
        updated_raw = child_text(node, {"updated", "modified"})
        published_dt = parse_datetime(published_raw)
        updated_dt = parse_datetime(updated_raw)
        description = child_text(node, {"description", "summary", "content", "encoded", "subtitle"})

        # Undated items are not admitted to the fresh queue.
        if not published_dt:
            continue
        # Reject suspect future timestamps and stale items.
        if published_dt > now + timedelta(minutes=FUTURE_TOLERANCE_MINUTES):
            continue
        if published_dt < now - timedelta(hours=MAX_AGE_HOURS):
            continue

        rows.append({
            "title": clean_excerpt(title, 280),
            "url": link,
            "excerpt": clean_excerpt(description),
            "published_at": published_dt.isoformat().replace("+00:00", "Z"),
            "updated_at": updated_dt.isoformat().replace("+00:00", "Z") if updated_dt else None,
            "feed_name": feed["name"],
            "evidence_class": feed["evidence_class"],
            "region": feed["region"],
        })
    return rows, None

def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default

def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def append_step_summary(text: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    try:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    except OSError:
        pass

def main() -> int:
    now = utc_now()
    cutoff = now - timedelta(hours=MAX_AGE_HOURS)
    existing_queue = read_json(CANDIDATES_FILE, {"candidates": []})
    existing_candidates = existing_queue.get("candidates", []) if isinstance(existing_queue, dict) else []
    seen_data = read_json(SEEN_FILE, {"items": {}})
    seen = seen_data.get("items", {}) if isinstance(seen_data, dict) else {}
    if not isinstance(seen, dict):
        seen = {}
    if not isinstance(existing_candidates, list):
        existing_candidates = []

    new_by_id: dict[str, dict[str, Any]] = {}
    feed_results: list[tuple[str, int, str]] = []

    for feed in FEEDS:
        rows, error = fetch_feed(feed)
        feed_results.append((feed["name"], len(rows), error or "ok"))
        if error:
            print(f"[WARN] {feed['name']}: {error}")
            continue

        for row in rows:
            digest = hashlib.sha256(row["url"].encode("utf-8")).hexdigest()
            if digest in seen:
                continue
            if digest in new_by_id:
                current = new_by_id[digest]
                if row["feed_name"] not in current["also_seen_in"]:
                    current["also_seen_in"].append(row["feed_name"])
                continue

            new_by_id[digest] = {
                "id": digest,
                "title": row["title"],
                "excerpt": row["excerpt"],
                "url": row["url"],
                "source": row["feed_name"],
                "also_seen_in": [],
                "evidence_class": row["evidence_class"],
                "region": row["region"],
                "article_published_at": row["published_at"],
                "article_updated_at": row["updated_at"],
                "detected_at": now.isoformat().replace("+00:00", "Z"),
                "event_date": None,
                "verification_status": "unverified_lead",
                "editorial_checks_required": [
                    "verify_actual_event_date_separately_from_article_date",
                    "check_primary_source_or_direct_statement",
                    "compare_at_least_two_independent_reputable_reports",
                    "resolve_or_disclose_material_disagreements",
                    "review_visual_rights_and_attributions",
                ],
            }

    new_items = list(new_by_id.values())
    new_items.sort(key=lambda item: item["article_published_at"], reverse=True)

    retained = []
    for item in existing_candidates:
        published = parse_datetime(item.get("article_published_at", ""))
        if published and published >= cutoff:
            retained.append(item)
    known_queue_ids = {item.get("id") for item in retained}
    for item in new_items:
        if item["id"] not in known_queue_ids:
            retained.append(item)
            known_queue_ids.add(item["id"])
    retained.sort(key=lambda item: item.get("article_published_at", ""), reverse=True)
    retained = retained[:MAX_CANDIDATES]

    for item in new_items:
        seen[item["id"]] = {
            "url": item["url"],
            "first_seen_at": item["detected_at"],
            "article_published_at": item["article_published_at"],
        }
    if len(seen) > MAX_SEEN:
        ordered = sorted(seen.items(), key=lambda pair: pair[1].get("first_seen_at", ""), reverse=True)[:MAX_SEEN]
        seen = dict(ordered)

    if new_items or not CANDIDATES_FILE.exists():
        write_json(CANDIDATES_FILE, {
            "service": "Media.Events RSS News Discovery Radar",
            "schema_version": 1,
            "queue_updated_at": now.isoformat().replace("+00:00", "Z"),
            "candidate_count": len(retained),
            "notice": "Every item is an unverified lead. Feed dates are article dates, not confirmed event dates.",
            "candidates": retained,
        })
        write_json(SEEN_FILE, {"schema_version": 1, "items": seen})

    healthy = sum(1 for _, _, status in feed_results if status == "ok")
    errors = [(name, status) for name, _, status in feed_results if status != "ok"]
    print(f"Media.Events RSS radar | {now.isoformat()}")
    print(f"Feeds healthy: {healthy}/{len(FEEDS)}")
    print(f"New leads: {len(new_items)}")
    print(f"Retained queue: {len(retained)}")
    for name, count, status in feed_results:
        print(f"- {name}: {status}; dated recent entries={count}")
    if errors:
        print(f"Feed errors: {len(errors)}")
    append_step_summary(
        "## Media.Events RSS Radar\n"
        f"- Checked: {now.isoformat()}\n"
        f"- Healthy feeds: **{healthy}/{len(FEEDS)}**\n"
        f"- New unverified leads: **{len(new_items)}**\n"
        f"- Recent queue: **{len(retained)}**\n"
        "- Discovery only; this run does not establish truth or event dates."
    )
    return 0 if healthy else 1

if __name__ == "__main__":
    raise SystemExit(main())
