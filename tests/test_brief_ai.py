"""Claude-parsed requests are mapped onto the same canonical values the rule parser uses.

Claude is asked for English values but may echo the user's Georgian ("შავი"). Without mapping,
"შავი" never matches a candidate's "black" and a perfect match is rejected. No network: ai.call is faked.
"""
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ["TBC_MODE"] = "mock"          # set before any app import, like the other test files
os.environ["AI_ENABLED"] = "off"

from app import ai, brief  # noqa: E402


def fake_claude(**fields):
    data = {"is_shopping_request": True, "product_type": "shirt", "product_type_other": "", "color": "",
            "size": "", "budget": 0, "currency": "", "nice_to_have": [], "exclude": [], "condition": "",
            "quantity": 0, "reply": ""}
    data.update(fields)
    response = SimpleNamespace(stop_reason="end_turn")
    return (mock.patch.object(ai, "call", return_value=(response, None)),
            mock.patch.object(ai, "final_text", return_value=json.dumps(data, ensure_ascii=False)))


class ClaudeValuesAreCanonical(unittest.TestCase):
    def parse(self, **fields):
        a, b = fake_claude(**fields)
        with a, b:
            return brief.parse_ai("შავი პერანგი, ზომა L, 50₾-მდე", None)

    def test_georgian_colour_becomes_english(self):
        self.assertEqual(self.parse(color="შავი")["color"], "black")
        self.assertEqual(self.parse(color="Black")["color"], "black")

    def test_longest_colour_word_wins(self):
        self.assertEqual(self.parse(color="მუქი ლურჯი")["color"], "navy")
        self.assertEqual(self.parse(color="ლურჯი")["color"], "blue")

    def test_unknown_colour_passes_through(self):
        self.assertEqual(self.parse(color="Pink")["color"], "pink")

    def test_georgian_nice_to_have_becomes_english(self):
        self.assertEqual(self.parse(nice_to_have=["ბამბა", "cotton", "გრძელი მკლავი"])["nice_to_have"],
                         ["cotton", "long sleeve"])


if __name__ == "__main__":
    unittest.main()


class ComparerHidesInternalIds(unittest.TestCase):
    """Claude once wrote "w2-ს არც ერთი უპირატესობა..." into a comparison the shopper reads."""

    def test_ids_replaced_by_names(self):
        from app.agents import comparer
        item = lambda i, title: {"id": i, "rank": 1, "title": title, "site": "puzz.ge", "whitelisted": False,
                                 "price_minor": 3200, "within_budget": True, "score": 80, "grade": "B-",
                                 "breakdown": {}, "must_have_met": {}, "nice_to_have_met": {},
                                 "delivery_estimate": "1-2 days", "delivery_fee_minor": 0,
                                 "return_policy": "14 days", "seller_rating": None, "pros": [], "cons": []}
        graded = {"ranking": [item("w1", "LEGO Creator: Vintage Car"), item("w2", "LEGO City Police Car")],
                  "head_to_head": [{"a": "w1", "b": "w2", "a_better": "", "b_better": "", "verdict": ""}],
                  "why_first": ""}
        answer = {"items": [{"id": "w1", "pros": ["w1 იაფია"], "cons": []}, {"id": "w2", "pros": [], "cons": ["w2-ს რეიტინგი უცნობია"]}],
                  "head_to_head": [{"a": "w1", "b": "w2", "a_better": "13₾-ით იაფია", "b_better": "w2-ს არც ერთი უპირატესობა",
                                    "verdict": "აირჩიეთ w1"}],
                  "why_first": "w1 პირველია, რადგან w2 ძვირია. (w10 არ არსებობს)"}
        brief_ = {"budget_minor": 5000, "price_cap_minor": 5500, "nice_to_have": [], "weights": {}}
        with mock.patch.object(ai, "available", return_value=True), \
             mock.patch.object(ai, "call", return_value=(None, None)), \
             mock.patch.object(ai, "json_output", return_value=answer):
            self.assertTrue(comparer.explain_ai(brief_, graded))
        self.assertEqual(graded["head_to_head"][0]["b_better"], "LEGO City Police Car-ს არც ერთი უპირატესობა")
        self.assertEqual(graded["head_to_head"][0]["verdict"], "აირჩიეთ LEGO Creator: Vintage Car")
        self.assertEqual(graded["ranking"][1]["cons"], ["LEGO City Police Car-ს რეიტინგი უცნობია"])
        self.assertIn("(w10 არ არსებობს)", graded["why_first"])        # only whole ids are replaced
