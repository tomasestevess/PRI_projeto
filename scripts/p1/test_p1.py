import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.p1.elevator_scoring import (  # noqa: E402
    listing_has_elevator,
    score_listing,
    score_reviews,
    score_texts,
)
from scripts.p1.negation_audit import audit_listing, audit_negative  # noqa: E402
from scripts.p1.p1_experiment import (  # noqa: E402
    listing_text,
    query_pattern,
    rank_documents,
    rank_score,
    top50_signal_counts,
)


def neutral_doc(doc_id: str, score: float) -> dict:
    return {
        "id": doc_id,
        "score": score,
        "description": "",
        "amenities": [],
        "has_elevator": 0,
        "elevator_score": 0.0,
        "elevator_desc_score": 0.0,
        "elevator_review_score": 0.0,
    }


class ElevatorScoringTests(unittest.TestCase):
    def test_negated_mentions_score_negative(self):
        self.assertLess(score_texts(["There is no elevator in the building."]), 0)
        self.assertLess(score_texts(["The lift didn't work."]), 0)
        self.assertLess(score_texts(["The elevator no longer works."]), 0)
        self.assertLess(
            score_texts(["The elevator in our building was not working during the whole stay."]),
            0,
        )
        self.assertLess(
            score_texts(["In São Bento, 4th floor without an elevator."]),
            0,
        )
        self.assertLess(
            score_texts(["2nd floor - no elevator, close to Luís I bridge."]),
            0,
        )

    def test_portuguese_cues_are_recognised(self):
        self.assertLess(score_texts(["O edifício não tem elevador."]), 0)
        self.assertLess(score_texts(["Elevador avariado durante a estadia."]), 0)
        self.assertGreater(score_texts(["O elevador foi reparado no dia seguinte."]), 0)
        self.assertEqual(score_texts(["O elevador avariou, mas foi reparado."]), 0)
        # "no" is the Portuguese contraction "in the", not the English negator.
        self.assertGreater(score_texts(["O elevador está no corredor."]), 0)
        self.assertGreater(score_texts(["O edifício no centro tem elevador."]), 0)
        self.assertGreater(score_texts(["No edifício há elevador."]), 0)
        self.assertLess(score_texts(["O edifício não tem ascensores."]), 0)

    def test_negated_negative_state_is_not_a_denial(self):
        self.assertGreater(score_texts(["The elevator is not broken."]), 0)
        self.assertGreater(score_texts(["The elevator isn't broken."]), 0)
        self.assertGreater(score_texts(["The elevator was never broken."]), 0)
        self.assertGreater(score_texts(["The elevator is not out of order."]), 0)
        self.assertGreater(score_texts(["The elevator is not out of service."]), 0)
        self.assertGreater(score_texts(["O elevador não está avariado."]), 0)

    def test_negation_in_another_clause_is_not_applied(self):
        self.assertGreater(
            score_texts(["The elevator is fine but the wifi was not working."]), 0
        )
        self.assertGreater(
            score_texts(["The wifi was not working, but the elevator was fine."]), 0
        )
        self.assertGreater(
            score_texts(["The wifi was not working and the elevator was fine."]), 0
        )
        self.assertGreater(
            score_texts(["The wifi was not working and elevator is fine."]), 0
        )
        self.assertGreater(
            score_texts(["O elevador é antigo, mas o wifi não funciona."]), 0
        )
        self.assertLess(score_texts(["The elevator is old but not working."]), 0)
        self.assertLess(score_texts(["The elevator is old, but not working."]), 0)
        self.assertLess(score_texts(["O elevador é antigo, mas não funciona."]), 0)
        self.assertLess(score_texts(["O elevador foi reparado, mas não funciona."]), 0)

    def test_pseudo_negation_and_resolution_are_not_negative(self):
        self.assertGreater(score_texts(["No problem with the lift in this building."]), 0)
        self.assertEqual(score_texts(["The lift didn't work, but the host fixed it."]), 0)
        self.assertEqual(score_texts(["The lift was broken, but the host repaired it."]), 0)
        self.assertEqual(score_texts(["The lift was broken. But the host fixed it."]), 0)
        self.assertEqual(score_texts(["The lift was broken. It works now."]), 0)
        self.assertGreater(score_texts(["The lift is working again."]), 0)
        self.assertLess(score_texts(["The lift was broken and was never repaired."]), 0)

    def test_unrelated_failure_or_resolution_is_not_neutralised(self):
        self.assertGreater(
            score_texts(["The elevator is fine, but the wifi was not working."]), 0
        )
        self.assertLess(
            score_texts(["The lift didn't work, but the wifi was fixed."]), 0
        )
        self.assertLess(score_texts(["The lift was broken, wifi fixed."]), 0)
        self.assertLess(score_texts(["Lift broken; technician fixed wifi."]), 0)
        self.assertLess(score_texts(["Elevador avariado; wifi reparado."]), 0)
        self.assertLess(
            score_texts(["The lift was broken, the wifi was fixed and it works now."]),
            0,
        )
        self.assertLess(score_texts(["The lift was broken. The wifi was fixed."]), 0)
        self.assertLess(
            score_texts(["The lift was broken. The wifi was fixed and it works now."]),
            0,
        )
        self.assertLess(score_texts(["The lift was broken. It was not fixed."]), 0)
        self.assertLess(score_texts(["There is no lift. The host fixed it."]), 0)
        self.assertEqual(
            score_texts(["O elevador está avariado e funciona agora."]),
            0,
        )

    def test_unmentioned_feature_is_neutral(self):
        self.assertEqual(score_texts(["A bright apartment close to the metro."]), 0)

    def test_review_recency_precedence(self):
        newest_positive = [
            {"date": "2024-01-01", "comments_en": "The lift was broken."},
            {"date": "2025-01-01", "comments_en": "The host fixed the lift, it works now."},
        ]
        newest_negative = [
            {"date": "2024-01-01", "comments_en": "The elevator worked great."},
            {"date": "2025-01-01", "comments_en": "The elevator was broken and not working."},
        ]
        newest_resolved = [
            {"date": "2024-01-01", "comments_en": "The lift didn't work."},
            {"date": "2025-01-01", "comments_en": "The lift didn't work, but the host fixed it."},
        ]
        self.assertGreater(score_reviews(newest_positive), 0)
        self.assertLess(score_reviews(newest_negative), 0)
        self.assertEqual(score_reviews(newest_resolved), 0)

    def test_listing_scores_include_amenity_and_review_signal(self):
        result = score_listing(
            "The building has an elevator.",
            [{"date": "2025-01-01", "comments_en": "There is no lift."}],
            ["Wifi", "Elevator"],
        )
        self.assertEqual(result["has_elevator"], 1)
        self.assertGreater(result["elevator_desc_score"], 0)
        self.assertLess(result["elevator_review_score"], 0)
        self.assertLess(result["elevator_score"], 0)
        self.assertTrue(listing_has_elevator(["Wifi", "Elevator in building"]))
        self.assertTrue(listing_has_elevator(["Elevador"]))
        self.assertFalse(listing_has_elevator(None))

    def test_independent_audit_detects_negation_without_rules(self):
        self.assertTrue(audit_negative("The apartment has no elevator."))
        self.assertTrue(audit_negative("The apartment doesn't have an elevator."))
        self.assertTrue(audit_negative("Sem elevador no edifício."))
        self.assertTrue(audit_negative("O elevador não existe neste edifício."))
        self.assertTrue(audit_negative("The lift was broken, wifi fixed."))
        self.assertTrue(audit_negative("The lift was broken, but the wifi was fixed."))
        self.assertFalse(audit_negative("The elevator is not broken."))
        self.assertFalse(audit_negative("O elevador está no corredor."))
        self.assertFalse(audit_negative("The lift didn't work, but the host fixed it."))
        self.assertFalse(audit_negative("The lift was broken. But the host fixed it."))
        self.assertTrue(audit_negative("The lift was broken. The wifi was fixed."))
        self.assertTrue(audit_negative("The lift was broken. The wifi was fixed and it works now."))
        self.assertTrue(audit_negative("There is no lift. The host fixed it."))
        result = audit_listing(
            "Bright apartment.",
            ["The lift didn't work."],
        )
        self.assertTrue(result["negated_reviews"])
        self.assertTrue(result["negated_either"])


class P1RerankingTests(unittest.TestCase):
    def setUp(self):
        self.docs = [
            {"id": "a", "score": 1.0, "description": "", "amenities": [],
             "has_elevator": 0, "elevator_score": 0.0,
             "elevator_desc_score": 0.0, "elevator_review_score": 0.0},
            {"id": "b", "score": 0.9, "description": "", "amenities": [],
             "has_elevator": 1, "elevator_score": 0.0,
             "elevator_desc_score": 0.0, "elevator_review_score": 0.0},
            {"id": "c", "score": 0.0, "description": "", "amenities": [],
             "has_elevator": 0, "elevator_score": 0.0,
             "elevator_desc_score": 0.0, "elevator_review_score": 0.0},
        ]

    def test_rank_scores_are_bounded_and_monotonic(self):
        self.assertEqual(rank_score(1), 1.0)
        self.assertGreater(rank_score(2), rank_score(10))
        self.assertGreater(rank_score(1000), 0.0)

    def test_amenity_boost_only_affects_elevator_queries(self):
        ranked = rank_documents(
            self.docs, "amenity", "apartment with an elevator",
            amenity_weight=0.2, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2,
        )
        self.assertEqual(ranked[0]["id"], "b")
        unchanged = rank_documents(
            self.docs, "amenity", "quiet apartment",
            amenity_weight=0.2, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2,
        )
        self.assertEqual([doc["id"] for doc in unchanged], ["a", "b", "c"])

    def test_amenity_filter_only_affects_elevator_queries(self):
        filtered = rank_documents(
            self.docs, "amenity", "apartment with an elevator",
            amenity_weight=0.2, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2, amenity_mode="filter",
        )
        self.assertEqual([doc["id"] for doc in filtered], ["b"])
        plural = rank_documents(
            self.docs, "amenity", "apartamento com ascensores",
            amenity_weight=0.2, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2, amenity_mode="filter",
        )
        self.assertEqual([doc["id"] for doc in plural], ["b"])
        unchanged = rank_documents(
            self.docs, "amenity", "quiet apartment",
            amenity_weight=0.2, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2, amenity_mode="filter",
        )
        self.assertEqual([doc["id"] for doc in unchanged], ["a", "b", "c"])

    def test_rules_only_affect_elevator_queries(self):
        docs = [neutral_doc("a", 1.0), neutral_doc("b", 0.9)]
        docs[0]["elevator_desc_score"] = -0.5
        docs[1]["elevator_desc_score"] = 0.8
        elevator_query = rank_documents(
            docs, "rules-desc", "functioning elevator",
            amenity_weight=0.15, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2,
        )
        self.assertEqual(elevator_query[0]["id"], "b")
        other_query = rank_documents(
            docs, "rules-desc", "quiet apartment",
            amenity_weight=0.15, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2,
        )
        self.assertEqual([doc["id"] for doc in other_query], ["a", "b"])

    def test_cross_encoder_reranks_only_candidate_depth(self):
        ranked = rank_documents(
            self.docs, "xenc", "apartment with an elevator",
            amenity_weight=0.2, rules_weight=0.2, description_weight=0.6,
            xenc_weight=0.2, xenc_depth=2,
            cross_scores=[0.1, 0.9],
        )
        self.assertEqual([doc["id"] for doc in ranked], ["b", "a", "c"])

    def test_cross_encoder_query_pattern_also_finds_lift_synonyms(self):
        pattern = query_pattern("apartment with a functioning elevator")
        self.assertIsNotNone(pattern)
        self.assertTrue(pattern.search("The lift was out of service."))

    def test_cross_encoder_listing_text_keeps_amenities_and_reviews(self):
        doc = {
            "description": ("Filler text about the apartment. " * 120)
            + "The building has an elevator.",
            "amenities": ["Wifi", "Kitchen", "Elevator"],
            "top_reviews": {
                "docs": [
                    {
                        "date": "2025-02-01",
                        "comments_en": "The lift was out of service for two days.",
                    }
                ]
            },
        }
        text = listing_text(doc, re.compile(r"elevator", re.IGNORECASE))
        self.assertIn("Elevator", text)
        self.assertIn("out of service", text)
        self.assertIn("elevator", text.lower())
        self.assertLess(len(text), 2000)

    def test_top50_audit_counts_ignore_lower_ranks(self):
        docs = [neutral_doc(str(index), 1.0 - index / 1000) for index in range(50)]
        docs[0]["description"] = "There is no elevator."
        docs[1]["top_reviews"] = {
            "docs": [{"date": "2025-01-01", "comments_en": "The lift didn't work."}]
        }
        docs.append(neutral_doc("outside", 0.0))
        docs[-1]["description"] = "No lift at all."
        counts = top50_signal_counts(docs)
        self.assertEqual(counts["top50_audit_negated_description"], 1)
        self.assertEqual(counts["top50_audit_negated_reviews"], 1)
        self.assertEqual(counts["top50_audit_negated_either"], 2)
        self.assertEqual(counts["top50_rule_negated_either"], 0)


if __name__ == "__main__":
    unittest.main()
