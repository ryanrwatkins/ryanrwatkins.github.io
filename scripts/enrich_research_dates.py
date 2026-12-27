#!/usr/bin/env python3
"""Verify public dates against repository/DOI metadata; retain an audit trail."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timezone
from html import unescape
from html.parser import HTMLParser
import json
import logging
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET

import requests

LOGGER = logging.getLogger(__name__)
DATE_FIELDS = ['date', 'date_type', 'date_source', 'date_status', 'date_review_reason']
NS = {'a': 'http://www.w3.org/2005/Atom'}


def normalized(text: str) -> str:
    """Normalize typography, without discarding meaningful title words."""
    return re.sub(r'[^a-z0-9]', '', re.sub(r'^re:\s*', '', unescape(text).lower()))


def matches(left: str, right: str) -> bool:
    """Require exact normalized titles; fuzzy bibliographic matches need review."""
    a, b = normalized(left), normalized(right)
    return bool(a and b and a == b)


def valid_date(value: str) -> str:
    """Keep actual supplied precision; reject impossible or future dates."""
    value = value[:10]
    if not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', value):
        raise ValueError('Invalid date')
    parts = [int(p) for p in value.split('-')]
    parsed = date(*(parts + [1] * (3 - len(parts))))
    if parsed.year < 1900 or parsed > datetime.now(timezone.utc).date():
        raise ValueError('Date outside supported public-date range')
    return value


def choose(candidates: list[dict[str, str]]) -> dict[str, str]:
    """Choose earliest supported date, rejecting overlapping precision ambiguity."""
    ordered = sorted(candidates, key=lambda c: c['date'])
    if not ordered:
        return {}
    first = ordered[0]
    # A year-only date cannot establish precedence over a different date in that year.
    for other in ordered[1:]:
        if first['date'] != other['date'] and other['date'].startswith(first['date']):
            return {}
    return first


class MetadataParser(HTMLParser):
    """Read explicit citation/structured metadata without interpreting body prose."""
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, list[str]] = {}
        self.jsonld: list[str] = []
        self.in_json = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == 'meta':
            key = values.get('name') or values.get('property') or ''
            self.meta.setdefault(key.lower(), []).append(values.get('content') or '')
        if tag == 'script' and values.get('type') == 'application/ld+json':
            self.in_json = True

    def handle_endtag(self, tag: str) -> None:
        if tag == 'script':
            self.in_json = False

    def handle_data(self, data: str) -> None:
        if self.in_json:
            self.jsonld.append(data)


def page_candidates(text: str, title: str, source: str) -> list[dict[str, str]]:
    """Accept only title-matched posting/publication metadata, never modified dates."""
    parser = MetadataParser()
    parser.feed(text)
    candidates: list[dict[str, str]] = []
    def add(raw: str, kind: str) -> None:
        try:
            candidates.append({'date': valid_date(raw.replace('/', '-')), 'date_type': kind, 'date_source': source})
        except ValueError:
            pass
    titles = parser.meta.get('citation_title', []) + parser.meta.get('og:title', [])
    if any(matches(title, t) for t in titles):
        # citation_date is often an issue date; prefer explicit online/publication fields.
        for key in ('citation_online_date', 'citation_publication_date', 'article:published_time'):
            for value in parser.meta.get(key, []):
                add(value, 'published')
    def visit(obj: Any) -> None:
        if isinstance(obj, list):
            for item in obj:
                visit(item)
        elif isinstance(obj, dict):
            if matches(title, str(obj.get('headline') or obj.get('name') or '')) and obj.get('datePublished'):
                add(str(obj['datePublished']), 'published')
            for key in ('@graph', 'mainEntity'):
                if key in obj:
                    visit(obj[key])
    for raw in parser.jsonld:
        try:
            visit(json.loads(raw))
        except json.JSONDecodeError:
            pass
    return candidates


def get(url: str, cache: Path) -> requests.Response:
    """Fetch bounded metadata requests; cache bodies locally for repeatable review."""
    import hashlib
    key = hashlib.sha256(url.encode()).hexdigest()
    path = cache / f'{key}.json'
    cached = path.exists()
    if cached:
        stored = json.loads(path.read_text())
    else:
        response = requests.get(url, timeout=25, headers={'User-Agent': 'ResearchMapDateVerification/1.0'})
        stored = {'status': response.status_code, 'text': response.text, 'url': response.url, 'retrieved_at': datetime.now(timezone.utc).isoformat()}
        path.write_text(json.dumps(stored))
    response = requests.Response()
    response.status_code = stored['status']
    response._content = stored['text'].encode()
    response.url = stored['url']
    response.encoding = 'utf-8'
    response.headers['X-ResearchMap-Cache'] = 'hit' if cached else 'miss'
    response.headers['X-ResearchMap-Retrieved-At'] = stored.get('retrieved_at') or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    response.raise_for_status()
    return response


def crossref_candidates(message: dict[str, Any], title: str, source: str) -> list[dict[str, str]]:
    """Use public-event dates only, excluding deposited/created/indexed timestamps."""
    if not any(matches(title, t) for t in message.get('title', [])):
        return []
    result = []
    for key in ('published-online', 'published-print', 'published', 'posted'):
        parts = message.get(key, {}).get('date-parts', [[]])[0]
        if not parts:
            continue
        try:
            value = valid_date('-'.join(str(p) if i == 0 else f'{p:02d}' for i, p in enumerate(parts)))
            result.append({'date': value, 'date_type': 'preprint_posted' if key == 'posted' or message.get('type') == 'posted-content' else 'published', 'date_source': source})
        except ValueError:
            pass
    return result


def verify_row(row: dict[str, str], cache: Path, arxiv: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Check repository identity first; use conservative title matches as fallback."""
    url = row['url'].rstrip('> ')
    if not url.startswith(('https://', 'http://')):
        url = 'https://' + url
    parsed = urlsplit(url)
    candidates: list[dict[str, str]] = []
    checks: list[dict[str, str]] = []
    def check(endpoint: str, parser: Any) -> None:
        try:
            response = get(endpoint, cache)
            found = parser(response)
            candidates.extend(found)
            checks.append({'source': endpoint, 'result': 'matched dated metadata' if found else 'no matching public date', 'retrieved_at': response.headers['X-ResearchMap-Retrieved-At']})
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            checks.append({'source': endpoint, 'result': str(error)[:180]})
    aid = re.search(r'(\d{4}\.\d{4,5})', parsed.path) if parsed.hostname == 'arxiv.org' else None
    if aid:
        item = arxiv.get(aid[1])
        if item and matches(row['title'], item['title']):
            candidates.append({k: item[k] for k in ('date', 'date_type', 'date_source')})
        outcome = 'matched' if candidates else (f"Title mismatch: {item['title']}" if item else 'No original-publication metadata returned')
        checks.append({'source': f'https://export.arxiv.org/api/query?id_list={aid[1]}', 'result': outcome, 'retrieved_at': item.get('retrieved_at', '') if item else ''})
    else:
        if parsed.hostname in ('osf.io', 'psyarxiv.com', 'edarxiv.org'):
            guid = parsed.path.strip('/').split('/')[-1].split('_v')[0]
            endpoint = f'https://api.osf.io/v2/preprints/{guid}_v1/'
            def osf(response: requests.Response) -> list[dict[str, str]]:
                attrs = response.json()['data']['attributes']
                if not matches(row['title'], attrs['title']) or attrs.get('version', 1) != 1 or not attrs.get('is_published'):
                    return []
                return [{'date': valid_date(attrs['date_published']), 'date_type': 'preprint_posted', 'date_source': endpoint}]
            check(endpoint, osf)
        doi = re.search(r'10\.\d{4,9}/[^?#\s]+', unquote(url))
        if doi:
            identifier = doi[0].removesuffix('/abstract').removesuffix('/full')
            endpoint = 'https://api.crossref.org/works/' + quote(identifier, safe='')
            check(endpoint, lambda r: crossref_candidates(r.json()['message'], row['title'], endpoint))
        # PDFs cannot supply reliable HTML metadata; try a title lookup instead.
        is_repository = parsed.hostname in ('osf.io', 'psyarxiv.com', 'edarxiv.org')
        if not candidates and not is_repository and '.pdf' not in parsed.path.lower():
            check(url, lambda r: page_candidates(r.text, row['title'], r.url) if 'html' in r.text[:500].lower() else [])
        if not candidates and not is_repository:
            endpoint = 'https://api.crossref.org/works?rows=3&query.title=' + quote(row['title'])
            def search(response: requests.Response) -> list[dict[str, str]]:
                items = response.json()['message']['items']
                matched = [x for x in items if any(matches(row['title'], t) for t in x.get('title', []))]
                if len(matched) != 1:
                    return []
                item = matched[0]
                # A versioned preprint DOI cannot establish the initial public date.
                if re.search(r'[_/]v[2-9]\d*$', item['DOI'], re.I) or re.search(r'_v[2-9]\d*$', item['DOI'], re.I):
                    return []
                found = crossref_candidates(item, row['title'], 'https://api.crossref.org/works/' + quote(item['DOI'], safe=''))
                # An exact title is useful for review but cannot verify authorship
                # or establish that a journal article is the linked PDF's version.
                for candidate in found:
                    candidate['identity_review'] = 'Title-only match; confirm authors and connection to supplied source'
                return found
            check(endpoint, search)
    chosen = choose([candidate for candidate in candidates if not candidate.get('identity_review')])
    fields = {k: '' for k in DATE_FIELDS}
    if chosen:
        fields.update(chosen, date_status='verified')
    else:
        reason = ('Title-only metadata match; verify authors and relationship to supplied source' if any(c.get('identity_review') for c in candidates) else 'Ambiguous ordering of partial dates') if candidates else ' | '.join(c['result'] for c in checks)
        fields.update(date_status='review', date_review_reason=(reason or 'No matching public-date metadata verified')[:600])
    return {'id': row.get('id', ''), 'url': row['url'], 'title': row['title'], 'fields': fields, 'candidates': candidates, 'checks': checks}


def load_arxiv(rows: list[dict[str, str]], cache: Path) -> dict[str, dict[str, str]]:
    """Fetch first-publication timestamps in modest, rate-spaced batches."""
    ids = sorted({m[1] for row in rows if 'arxiv.org/' in row['url'] and (m := re.search(r'(\d{4}\.\d{4,5})', row['url']))})
    result = {}
    for start in range(0, len(ids), 40):
        endpoint = 'https://export.arxiv.org/api/query?max_results=40&id_list=' + ','.join(ids[start:start+40])
        response = None
        try:
            response = get(endpoint, cache)
            root = ET.fromstring(response.text)
            for entry in root.findall('a:entry', NS):
                aid = re.search(r'(\d{4}\.\d{4,5})', entry.findtext('a:id', '', NS))
                if aid:
                    result[aid[1]] = {'title': entry.findtext('a:title', '', NS), 'date': valid_date(entry.findtext('a:published', '', NS)), 'date_type': 'preprint_posted', 'date_source': 'https://export.arxiv.org/api/query?id_list=' + aid[1], 'retrieved_at': response.headers['X-ResearchMap-Retrieved-At']}
        except (requests.RequestException, ValueError, ET.ParseError) as error:
            LOGGER.warning('arXiv batch %s: %s', start, error)
        if response is None or response.headers.get('X-ResearchMap-Cache') != 'hit':
            time.sleep(3)
    return result


def main() -> int:
    """Enrich CSV and write a compact, reviewable metadata audit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', type=Path, default=Path('data/research_interests.csv'))
    parser.add_argument('--audit', type=Path, default=Path('data/research_dates_audit.json'))
    parser.add_argument('--cache', type=Path, default=Path('.cache/research-map/date-metadata'))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args.cache.mkdir(parents=True, exist_ok=True)
    with args.csv.open(newline='', encoding='utf-8') as source:
        reader = csv.DictReader(source)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    arxiv = load_arxiv(rows, args.cache)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda row: verify_row(row, args.cache, arxiv), rows))
    for row, result in zip(rows, results, strict=True):
        row.update(result['fields'])
    args.audit.write_text(json.dumps({'generated_at': datetime.now(timezone.utc).isoformat(), 'policy': 'Earliest verified public date among checked sources; not proof that no earlier public version exists. Private creation, modification, and indexing dates excluded. Uncertain identity or ordering remains blank. Source retrieval timestamps come from HTTP retrieval or the cached-response save time.', 'records': results}, indent=2) + '\n')
    review_path = args.audit.with_name('research_dates_review.csv')
    with review_path.open('w', newline='', encoding='utf-8') as target:
        writer = csv.DictWriter(target, fieldnames=['id', 'title', 'url', 'date_review_reason'], lineterminator='\n')
        writer.writeheader()
        writer.writerows({k: r[k] if k != 'date_review_reason' else r['fields'][k] for k in writer.fieldnames} for r in results if r['fields']['date_status'] == 'review')
    with args.csv.open('w', newline='', encoding='utf-8') as target:
        writer = csv.DictWriter(target, fieldnames=fields + [f for f in DATE_FIELDS if f not in fields], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    LOGGER.info('Checked %s records: %s verified; %s require review', len(rows), sum(bool(r['fields']['date']) for r in results), sum(not r['fields']['date'] for r in results))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
