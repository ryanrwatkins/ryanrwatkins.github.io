"""Scientific date provenance and metadata-only graph regression tests."""
from __future__ import annotations

import csv
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import ModuleType
from unittest.mock import Mock, patch

ROOT = Path(__file__).parents[1]


def load_module(name: str, file: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


enricher = load_module('enrich_research_dates', 'enrich_research_dates.py')
builder = load_module('build_research_dates_test', 'build_research_map.py')


def test_public_dates_exclude_indexing_and_wrong_titles() -> None:
    message = {'title': ['Example research'], 'created': {'date-parts': [[2019]]},
               'published-online': {'date-parts': [[2021, 3, 2]]},
               'published-print': {'date-parts': [[2021, 4]]}}
    candidates = enricher.crossref_candidates(message, 'Example research', 'https://api.example.org/paper')
    assert enricher.choose(candidates)['date'] == '2021-03-02'
    assert enricher.crossref_candidates(message, 'Different research question', 'https://api.example.org/paper') == []
    assert enricher.crossref_candidates({'title': ['Example research'], 'created': message['created']}, 'Example research', 'source') == []


def test_partial_precision_and_invalid_calendar_dates() -> None:
    assert enricher.valid_date('2020') == '2020'
    assert enricher.valid_date('2020-02') == '2020-02'
    assert enricher.choose([{'date': '2020'}, {'date': '2020-02-03'}]) == {}
    try:
        enricher.valid_date('2023-02-29')
    except ValueError:
        pass
    else:
        raise AssertionError('Impossible date accepted')


def test_page_modified_dates_are_not_public_dates() -> None:
    html = '<meta property="og:title" content="Research title"><meta property="article:modified_time" content="2022-05-03">'
    assert enricher.page_candidates(html, 'Research title', 'https://example.org') == []
    html += '<script type="application/ld+json">{"@type":"Article","headline":"Research title","datePublished":"2021-04-02"}</script>'
    assert enricher.page_candidates(html, 'Research title', 'https://example.org')[0]['date'] == '2021-04-02'


def test_title_only_search_results_require_identity_review() -> None:
    response = Mock()
    response.headers = {'X-ResearchMap-Retrieved-At': '2026-01-01T00:00:00Z'}
    response.json.return_value = {'message': {'items': [{'title': ['Research title'], 'DOI': '10.1234/example', 'published-online': {'date-parts': [[2021, 4, 2]]}}]}}
    row = {'id': 'r1', 'title': 'Research title', 'url': 'https://example.org/paper.pdf'}
    with patch.object(enricher, 'get', return_value=response):
        result = enricher.verify_row(row, Path('/unused'), {})
    assert result['fields']['date'] == ''
    assert result['fields']['date_status'] == 'review'
    assert result['candidates'][0]['date'] == '2021-04-02'
    assert result['candidates'][0]['identity_review']


def test_later_osf_version_does_not_substitute_for_original_posting() -> None:
    response = Mock()
    response.headers = {'X-ResearchMap-Retrieved-At': '2026-01-01T00:00:00Z'}
    response.json.return_value = {'data': {'attributes': {'title': 'Research title', 'version': 2, 'is_published': True, 'date_published': '2021-04-02'}}}
    row = {'id': 'r1', 'title': 'Research title', 'url': 'https://osf.io/preprints/psyarxiv/abcde_v2'}
    with patch.object(enricher, 'get', return_value=response) as get:
        result = enricher.verify_row(row, Path('/unused'), {})
    assert result['fields']['date'] == ''
    assert result['fields']['date_status'] == 'review'
    assert get.call_count == 1
    assert get.call_args.args[0].endswith('/abcde_v1/')


def test_enricher_main_preserves_fields_and_flags_uncertain_rows() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source, audit = root / 'papers.csv', root / 'audit.json'
        source.write_text('id,title,abstract,url\nr1,Paper,Abstract,https://example.org\n')
        result = {'id': 'r1', 'title': 'Paper', 'url': 'https://example.org',
                  'fields': {field: '' for field in enricher.DATE_FIELDS}, 'candidates': [], 'checks': []}
        result['fields'].update(date_status='review', date_review_reason='Uncertain')
        with patch.object(sys, 'argv', ['enrich', '--csv', str(source), '--audit', str(audit), '--cache', str(root / 'cache')]), patch.object(enricher, 'load_arxiv', return_value={}), patch.object(enricher, 'verify_row', return_value=result):
            assert enricher.main() == 0
        rows = list(csv.DictReader(io.StringIO(source.read_text())))
        assert rows[0]['abstract'] == 'Abstract' and rows[0]['date'] == ''
        assert rows[0]['date_status'] == 'review'
        assert len(json.loads(audit.read_text())['records']) == 1
        assert len(list(csv.DictReader(io.StringIO((root / 'research_dates_review.csv').read_text())))) == 1


def test_csv_roundtrip_and_metadata_only_refresh_preserve_graph() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source, graph_path = root / 'papers.csv', root / 'graph.json'
        source.write_text('title,abstract,url,date,date_type,date_source,date_status,date_review_reason\nPaper,Abstract,https://example.org,2020-02,preprint_posted,https://api.example.org,verified,\n')
        papers = builder.read_papers(source)
        assert papers[0].semantic_text == builder.Paper('Paper', 'Abstract', 'https://example.org').semantic_text
        before = {'nodes': [{'id': 'paper', 'type': 'Paper', 'title': 'Paper', 'abstract': 'Abstract', 'url': 'https://example.org', 'x': .1, 'topic_id': 7}], 'edges': [{'source': 'paper', 'target': 'topic'}]}
        graph_path.write_text(json.dumps(before))
        assert builder.refresh_dates(papers, graph_path) == 1
        after = json.loads(graph_path.read_text())
        assert after['edges'] == before['edges']
        assert after['nodes'][0]['x'] == .1 and after['nodes'][0]['topic_id'] == 7
        assert after['nodes'][0]['date'] == '2020-02'
        try:
            builder.refresh_dates([builder.Paper('Changed paper', 'Abstract', 'https://example.org')], graph_path)
        except ValueError:
            pass
        else:
            raise AssertionError('Changed semantics permitted by metadata-only refresh')


def test_builder_rejects_unverified_or_untraceable_dates() -> None:
    for status, source in [('review', 'https://example.org'), ('verified', '')]:
        try:
            builder.validate_paper_date(builder.Paper('Paper', 'Abstract', 'https://example.org', date='2020', date_type='published', date_source=source, date_status=status))
        except ValueError:
            pass
        else:
            raise AssertionError('Unverified or untraceable date accepted')


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None) -> unittest.TestSuite:
    return unittest.TestSuite(unittest.FunctionTestCase(value) for name, value in globals().items() if name.startswith('test_') and callable(value))
