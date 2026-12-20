#!/usr/bin/env python3
"""Regression tests for custom keyword targeting in the Mailbox Reader purge."""
import ast
from pathlib import Path
import re
import unittest


_reader_source = (Path(__file__).parent / "pages" / "3_Mailbox_Reader.py").read_text(
    encoding="utf-8"
)
_reader_tree = ast.parse(_reader_source)
_helper_names = {
    "_bot_keyword_terms",
    "_bot_keyword_matches",
    "_bot_purge_targets",
}
_helpers = [
    node for node in _reader_tree.body
    if isinstance(node, ast.FunctionDef) and node.name in _helper_names
]
_namespace = {"re": re}
exec(compile(ast.Module(body=_helpers, type_ignores=[]),
             "<mailbox-reader-keyword-tests>", "exec"), _namespace)
_bot_keyword_terms = _namespace["_bot_keyword_terms"]
_bot_keyword_matches = _namespace["_bot_keyword_matches"]
_bot_purge_targets = _namespace["_bot_purge_targets"]


class MailboxReaderKeywordPurgeTests(unittest.TestCase):
    def test_keywords_split_deduplicate_and_casefold(self):
        self.assertEqual(
            _bot_keyword_terms("Invoice, receipt; INVOICE\nstatement"),
            ["invoice", "receipt", "statement"],
        )

    def test_any_keyword_matches_headers_or_decoded_body(self):
        message = {
            "from": "Billing Example",
            "body_raw": "Your payment confirmation is ready",
            "raw": b"X-Order-Reference: ZZ-402\r\n\r\nignored",
        }
        self.assertTrue(_bot_keyword_matches(message, ["zz-402", "unmatched"]))
        self.assertTrue(_bot_keyword_matches(message, ["PAYMENT"]))
        self.assertFalse(_bot_keyword_matches(message, ["not present"]))

    def test_keywords_replace_category_targets_and_include_non_bot_messages(self):
        messages = [
            {"id": "1", "is_bot": True, "categories": ["OTP"], "subject": "Login code"},
            {"id": "2", "is_bot": False, "categories": [], "subject": "Invoice ready"},
        ]
        targets = _bot_purge_targets(messages, ["OTP"], ["invoice"])
        self.assertEqual([message["id"] for message in targets], ["2"])

    def test_empty_keywords_preserve_category_targeting(self):
        messages = [
            {"id": "1", "is_bot": True, "categories": ["OTP"]},
            {"id": "2", "is_bot": False, "categories": ["OTP"]},
            {"id": "3", "is_bot": True, "categories": ["Telegram"]},
        ]
        targets = _bot_purge_targets(messages, ["OTP"], [])
        self.assertEqual([message["id"] for message in targets], ["1"])


if __name__ == "__main__":
    unittest.main()
