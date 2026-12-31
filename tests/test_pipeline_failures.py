"""Offline, synthetic tests for the Step 3 pipeline. Never read personal data."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch, call

import requests
from urllib3.exceptions import ReadTimeoutError
from urllib3.response import HTTPResponse

# Match the project's 'python src/pipeline.py' imports.
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "src"), *sys.path]):
    import pipeline as pipe
    import wikidata as wd
    import openlibrary as ol
    from database import __main__ as schema, import_leads as importer, connection


def reply(body, status=200, headers=None):
    """Feed synthetic bytes through the real Requests adapter and urllib3 retry loop."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return HTTPResponse(status=status, body=io.BytesIO(raw), headers=headers or {},
                        preload_content=False)


def binding(qid="Q1", key=None):
    row = {"author": {"value": "http://www.wikidata.org/entity/" + qid},
           "authorLabel": {"value": "Demo " + qid},
           "languageEvidence": {"value": "needs_verification"}}
    if key:
        row["openLibraryID"] = {"value": key}
    return row


def response(*rows):
    return {"results": {"bindings": list(rows)}}


class Offline(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for module, attr in [(wd, "ROOT_DIR"), (ol, "ROOT"), (pipe, "ROOT")]:
            self.enterContext(patch.object(module, attr, self.root))
        query = self.root / "sample.sparql"
        query.write_text("SELECT $country_id $language_id LIMIT $limit", encoding="utf-8")
        self.enterContext(patch.object(wd, "QUERY_PATH", query))
        self.enterContext(patch.dict(os.environ, {"API_CONTACT_EMAIL":"test@example.invalid"}))
        self.enterContext(patch.object(pipe, "load_dotenv"))
        self.enterContext(patch("requests.sessions.get_environ_proxies", return_value={}))
        self.enterContext(patch.object(pipe.logging, "basicConfig"))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS lookup")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")))
        self.sleep = self.enterContext(patch("time.sleep"))
        self.http = self.enterContext(patch("urllib3.connectionpool.HTTPSConnectionPool._make_request"))
        self.http.side_effect = AssertionError("Unexpected HTTP request")
        self.market = dict(country="Mexico", country_id="Q96", language="Spanish",
                           language_id="Q1321", label_language="es", locale="es-MX")
        self.config = dict(project={"version":"test"}, markets={"mexico":self.market},
            api=dict(wikidata_endpoint="https://wikidata.invalid/sparql",
                     openlibrary_base_url="https://openlibrary.invalid", timeout_seconds=2,
                     max_retries=2, request_delay_seconds=1),
            paths=dict(raw="raw", processed="processed", cache="cache"),
            discovery=dict(human_id="Q5", novelist_id="Q6625963", authors_per_market=3),
            cache=dict(enabled=True, expiry_hours=24), enrichment=dict(per_market=3))
        (self.root / "config.yaml").write_text(json.dumps(self.config), encoding="utf-8")
        self.folder = self.root / "processed"
        self.folder.mkdir()
        # Isolate even the database entry points from .env and developer data.
        self.db = self.root / "test.db"
        self.enterContext(patch.object(connection, "load_dotenv"))
        self.enterContext(patch.object(connection, "ROOT", self.root))
        self.enterContext(patch.object(importer, "ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {"DATABASE_URL": "sqlite:///test.db"}))
        self.client = ol.Client(self.config)
        self.addCleanup(self.client.session.close)

    def fetch(self):
        return wd.fetch_wikidata("demo", self.config)

    def test_429_obeys_retry_after_then_succeeds(self):
        self.http.side_effect = [reply({}, 429, {"Retry-After":"7"}), reply(response(binding()))]
        self.assertEqual(self.fetch(), response(binding()))
        self.assertEqual(self.http.call_count, 2)
        self.assertIn(call(7), self.sleep.call_args_list)

    def test_500_retries_bounded_no_cache(self):
        self.http.side_effect = [reply({}, 500) for _ in range(3)]
        with self.assertRaises(requests.exceptions.RetryError):
            self.fetch()
        self.assertEqual(self.http.call_count, 3)
        self.assertFalse(wd.get_cache_path("demo", self.config).exists())

    def test_bad_request_does_not_retry(self):
        self.http.side_effect = [reply({}, 400)]
        with self.assertRaises(requests.HTTPError):
            self.fetch()
        self.assertEqual(self.http.call_count, 1)

    def test_invalid_json_is_not_saved(self):
        self.http.side_effect = [reply(b"{broken")]
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertFalse(wd.get_cache_path("demo", self.config).exists())

    def test_missing_bindings_is_not_cached(self):
        self.http.side_effect = [reply({"results":{}})]
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertFalse(wd.get_cache_path("demo", self.config).exists())

    def test_expired_cache_refetched(self):
        self.http.side_effect = [reply(response(binding())), reply(response(binding("Q2")))]
        self.fetch()
        os.utime(wd.get_cache_path("demo", self.config), (100,100))
        self.assertEqual(self.fetch(), response(binding("Q2")))
        self.assertEqual(self.http.call_count, 2)

    def test_broken_cache_is_repaired(self):
        path = wd.get_cache_path("demo", self.config)
        wd.save_json({"results":{}}, path)
        self.http.side_effect = [reply(response(binding()))]
        self.fetch()
        self.assertEqual(self.fetch(), response(binding()))
        self.assertEqual(self.http.call_count, 1)

    def test_duplicate_author_keeps_both_catalogue_ids(self):
        rows = wd.parse_authors(response(binding(key="OL1A"), binding(key="OL2A"),
                                         binding(key="OL1A")), self.market)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["open_library_ids"], ["OL1A","OL2A"])

    def test_empty_discovery_keeps_previous_combined_file(self):
        path = self.folder / "discovered_authors.json"
        path.write_bytes(b"old")
        self.http.side_effect = [reply(response())]
        with self.assertRaises(ValueError):
            pipe.discover(self.config, self.folder)
        self.assertEqual(path.read_bytes(), b"old")

    def test_openlibrary_malformed_response_rejected(self):
        self.http.side_effect = [reply({}), reply({"entries":"bad"}), reply([])]
        for extract in [ol.shortlist, ol.works, ol.profile]:
            with self.subTest(extract=extract.__name__), self.assertRaises(ValueError):
                self.client.get("/demo", extract)
        self.assertEqual(list(self.root.rglob("ol_*.json")), [])

    def test_openlibrary_corrupt_json_refetched(self):
        self.http.side_effect = [reply({"docs":[]}), reply({"docs":[]})]
        self.client.get("/demo", ol.shortlist)
        path = next(self.root.rglob("ol_*.json"))
        path.write_bytes(b"{")
        self.assertEqual(self.client.get("/demo", ol.shortlist), [])
        self.assertEqual(self.http.call_count, 2)

    def test_wrong_reverse_id_blocks_works(self):
        self.http.side_effect = [reply({"docs":[]}),
            reply({"key":"/authors/OL1A", "remote_ids":{"wikidata":"Q9"}})]
        author = wd.parse_authors(response(binding(key="OL1A")), self.market)[0]
        row = ol.enrich_author(author, self.client)
        self.assertEqual(row["identity_match_status"], "conflicting_id")
        self.assertEqual(row["works"], [])
        self.assertIsNone(row["engagement"])
        self.assertEqual(self.http.call_count, 2)

    def test_ambiguous_name_not_used_as_evidence(self):
        docs = [{"key":key,"name":"Demo Q1","ratings_count":99} for key in ["OL1A","OL2A"]]
        self.http.side_effect = [reply({"docs":docs})]
        row = ol.enrich_author(wd.parse_authors(response(binding()), self.market)[0], self.client)
        self.assertEqual(row["identity_match_status"], "ambiguous")
        self.assertIsNone(row["engagement"])
        self.assertEqual(row["works"], [])

    def test_rate_limit_stops_remaining_lookups(self):
        self.http.side_effect = [reply({}, 429)]
        rows = wd.parse_authors(response(binding(), binding("Q2")), self.market)
        result = pipe.enrich(rows, self.config)
        self.assertEqual([r["enrichment_status"] for r in result], ["error","deferred"])
        self.assertEqual(result[0]["http_status"], 429)
        self.assertEqual(self.http.call_count, 1)

    def test_wrong_author_checkpoint_is_rejected(self):
        author = wd.parse_authors(response(binding()), self.market)[0]
        path = pipe.checkpoint(author, self.config)
        ol.save_json(path, dict(author, wikidata_id="Q99", identity_match_status="unmatched",
                          enrichment_status="checked"))
        self.http.side_effect = [reply({"docs":[]})]
        self.assertEqual(pipe.enrich([author],self.config)[0]["wikidata_id"], "Q1")
        self.assertEqual(self.http.call_count, 1)

    def test_timeout_preserves_output_then_resumes_without_duplicate_calls(self):
        schema.main()
        path = self.folder / "authors_enriched.json"
        path.write_bytes(b"old")
        self.http.side_effect = [reply(response(binding(), binding("Q2"), binding("Q3"))),
                                 reply({"docs":[]}), *([ReadTimeoutError(None, "demo", "simulated")] * 3)]
        with self.assertRaises(SystemExit):
            pipe.main()
        self.assertEqual(path.read_bytes(), b"old")
        partial = json.loads((self.folder / "authors_partial.json").read_text(encoding="utf-8"))
        self.assertEqual([r["enrichment_status"] for r in partial], ["checked","error","deferred"])
        self.assertFalse((self.folder / "authors_clean.json").exists())
        self.assertEqual(self.rows("SELECT count(*) FROM authors"), [(0,)])
        self.http.reset_mock()
        self.http.side_effect = [reply({"docs":[]}), reply({"docs":[]})]
        pipe.main()
        self.assertEqual(self.http.call_count, 2)
        final = json.loads((self.folder / "authors_clean.json").read_text(encoding="utf-8"))
        self.assertEqual([r["wikidata_id"] for r in final], ["Q1","Q2","Q3"])

        self.assertEqual(self.rows("SELECT count(*) FROM authors"), [(3,)])

    def test_verified_zero_and_repeated_run(self):
        schema.main()
        self.http.side_effect = [reply(response(binding(key="OL1A"))),
            reply({"docs":[{"key":"OL1A","ratings_count":0,"name":"Demo Q1"}]}),
            reply({"key":"/authors/OL1A","remote_ids":{"wikidata":"Q1"}}),
            reply({"size":1,"entries":[{"title":"Demo","key":"/works/OL2W"}]})]
        pipe.main()
        path = self.folder / "authors_clean.json"
        before = path.read_bytes()
        pipe.main()
        self.assertEqual(self.http.call_count,4)
        self.assertEqual(path.read_bytes(),before)
        evidence = json.loads(before)[0]["evidence"][0]
        self.assertEqual(evidence["engagement"]["ratings_count"],0)
        self.assertEqual(evidence["works"][0]["title"], "Demo")

    def test_unverified_checkpoint_must_not_supply_books(self):
        author = wd.parse_authors(response(binding()), self.market)[0]
        path = pipe.checkpoint(author, self.config)
        ol.save_json(path, dict(author, identity_match_status="ambiguous",
                     enrichment_status="checked", works=[{"title":"Misattributed"}]))
        self.http.side_effect = [reply({"docs":[]})]
        self.assertEqual(pipe.enrich([author], self.config)[0]["works"], [])
        self.assertEqual(self.http.call_count,1)

    def test_checkpoint_with_conflicting_reverse_id(self):
        author = wd.parse_authors(response(binding()), self.market)[0]
        path = pipe.checkpoint(author, self.config)
        ol.save_json(path, dict(author, identity_match_status="verified_cross_id",
                     enrichment_status="checked", reverse_wikidata_id="Q999"))
        self.http.side_effect = [reply({"docs":[]})]
        result = pipe.enrich([author],self.config)[0]
        self.assertEqual(result["identity_match_status"],"unmatched")
        self.assertEqual(self.http.call_count,1)

    def rows(self, sql):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.db)) as db:
            result = db.execute(sql).fetchall()
            db.commit()
            return result

    def seed(self):
        schema.main()
        self.http.side_effect = [reply(response(binding())), reply({"docs":[]})]
        return pipe.main()

    def test_pipeline_rerun_preserves_status_and_history(self):
        self.assertEqual(self.seed()["authors_added"], 1)
        self.rows("UPDATE authors SET status='approved' WHERE wikidata_id='Q1'")
        stats = pipe.main()
        self.assertEqual(stats["authors_unchanged"], 1)
        self.assertEqual(self.rows("SELECT status FROM authors"), [("approved",)])
        for table in ("author_markets", "evidence", "evidence_events"):
            self.assertEqual(self.rows(f"SELECT count(*) FROM {table}"), [(1,)])

    def test_standalone_reimport_reuses_evidence(self):
        self.seed()
        stats = importer.main()
        self.assertEqual(stats["evidence_reused"], 1)
        self.assertEqual(stats["events_added"], 0)
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

    def test_bad_second_record_rolls_back_first_update(self):
        self.seed()
        path = self.folder / "authors_clean.json"
        leads = json.loads(path.read_text(encoding="utf-8"))
        original = self.rows("SELECT author_name FROM authors")
        leads[0]["author_name"] = "Changed"
        leads[0]["evidence"][0]["author_name"] = "Changed"
        leads.append({"wikidata_id": "invalid"})
        path.write_text(json.dumps(leads), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid Wikidata ID"):
            importer.main()
        self.assertEqual(self.rows("SELECT author_name FROM authors"), original)
        self.assertEqual(self.rows("SELECT count(*) FROM evidence_events"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM evidence"), [(1,)])

    def test_missing_schema_then_recover_from_clean_file(self):
        self.http.side_effect = [reply(response(binding())), reply({"docs":[]})]
        with self.assertRaisesRegex(ValueError, "Missing tables"):
            pipe.main()
        schema.main()
        self.assertEqual(importer.main()["authors_added"], 1)
        self.assertEqual(self.http.call_count, 2)

    def test_cleaning_failure_cannot_import_stale_json(self):
        self.seed()
        with patch.object(pipe, "run_cleaning", side_effect=ValueError("bad input")), \
             patch.object(pipe, "persist_leads") as persist:
            with self.assertRaisesRegex(ValueError, "bad input"):
                pipe.main()
            persist.assert_not_called()
