import copy
import unittest
from src.evidence_audit import packet, summarize


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.card = dict(wikidata_id="Q1", market="Mexico", locale="es-MX", split="dev")
        self.row = dict(wikidata_id="Q1", market="Mexico", locale="es-MX",
                        source_url="https://www.wikidata.org/wiki/Q1",
                        enrichment_status="checked", language_evidence="needs_verification",
                        identity_match_status="verified_cross_id", reverse_wikidata_id="Q1",
                        works=[dict(title="Demo", source_url="https://openlibrary.org/works/OL1W")])
        self.lead = dict(wikidata_id="Q1", author_name="Hidden", label="qualified",
                         review_reasons=["Hidden"], evidence=[self.row])

    def test_minimal_input_and_local_citations(self):
        facts, refs = packet(self.card, self.lead)
        self.assertEqual(facts, dict(target_locale="es-MX", language_signal="needs_verification",
                                     catalogue_title="Demo"))
        self.assertEqual(refs, dict(language_signal=self.row["source_url"],
                                    catalogue_title=self.row["works"][0]["source_url"]))

    def test_no_held_out_cards(self):
        with self.assertRaises(ValueError):
            packet(dict(self.card, split="test"), self.lead)

    def test_no_ambiguous_titles(self):
        self.row["identity_match_status"] = "ambiguous"
        facts, refs = packet(self.card, self.lead)
        self.assertNotIn("catalogue_title", facts)
        self.assertNotIn("catalogue_title", refs)

    def test_wrong_market(self):
        with self.assertRaises(ValueError):
            packet(dict(self.card, market="France"), self.lead)

    def test_identical_inputs_ignore_identity(self):
        other = copy.deepcopy(self.lead)
        other.update(wikidata_id="Q2", author_name="Different")
        other["evidence"][0].update(wikidata_id="Q2", reverse_wikidata_id="Q2",
                                    source_url="https://www.wikidata.org/wiki/Q2")
        out = summarize([self.card, dict(self.card, wikidata_id="Q2")], [self.lead, other])
        self.assertEqual(out["Mexico"]["largest_identical_group"], 2)
        self.assertEqual(out["Mexico"]["distinct_inputs"], 1)
