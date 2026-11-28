import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from kev_checker import KevChecker


def rule(id, wrong, correct):
    return dict(id=id, wrong=wrong, correct=correct, category="spelling")


class Response:
    def __init__(self, answers):
        self.answers = answers

    def raise_for_status(self):
        pass

    def json(self):
        return {"answers": self.answers, "usage": {"input_tokens": 100}}


class KevCheckerTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.shards = [
            {"id": "a", "rules": [rule("r1", "몇일", "며칠")]},
            {"id": "b", "rules": [rule("r2", "컨텐츠", "콘텐츠")]},
        ]

    def post(self, url, *, json, **kwargs):
        self.calls.append(json)
        return Response({k: {"type": "choice", "choice": "edit",
                            "probabilities": {"edit": .98, "keep": .01, "review": .01}}
                         for k in json["questions"]})

    def test_offsets_and_all_shards(self):
        checker = KevChecker("http://localhost", self.shards, post=self.post)
        edits = checker.check("몇일 전에 컨텐츠. 몇일 뒤")
        self.assertEqual([(e["position"], e["correct"]) for e in edits],
                         [(0, "며칠"), (6, "콘텐츠"), (11, "며칠")])
        self.assertEqual(len(self.calls), 2)

    def test_fixed_state_across_documents(self):
        checker = KevChecker("http://localhost", self.shards, post=self.post)
        checker.check("몇일")
        checker.check("오늘 몇일")
        self.assertEqual(self.calls[0]["state"], self.calls[1]["state"])
        self.assertNotEqual(self.calls[0]["questions"], self.calls[1]["questions"])

    def test_keep_and_low_confidence(self):
        def post(url, *, json, **kwargs):
            return Response({k: {"type": "choice", "choice": "edit",
                                "probabilities": {"edit": .6, "keep": .3, "review": .1}}
                             for k in json["questions"]})
        checker = KevChecker("http://localhost", self.shards, post=post)
        self.assertEqual(checker.check("몇일"), [])

    def test_missing_answers_raise(self):
        checker = KevChecker("http://localhost", self.shards,
                             post=lambda *a, **k: Response({}))
        with self.assertRaises(RuntimeError):
            checker.check("몇일")

    def test_clean_literal_scan(self):
        checker = KevChecker("http://localhost", self.shards, post=self.post)
        self.assertEqual(checker.check("며칠 전 콘텐츠"), [])
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
