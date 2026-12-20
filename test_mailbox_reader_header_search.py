#!/usr/bin/env python3
"""Regression tests for the Mailbox Reader's server-prefiltered header search."""
import ast
from pathlib import Path
import re
import unittest


_reader_source = (Path(__file__).parent / "pages" / "3_Mailbox_Reader.py").read_text(
    encoding="utf-8"
)
_reader_tree = ast.parse(_reader_source)
_helper_names = {
    "_imap_search_id_chunks",
    "_imap_header_search_candidates",
}
_helpers = [
    node for node in _reader_tree.body
    if isinstance(node, ast.FunctionDef) and node.name in _helper_names
]


def _has_word(haystack, needles):
    return any(re.search(r"(?<![a-z0-9])" + re.escape(needle)
                         + r"(?![a-z0-9])", haystack)
               for needle in needles)


_namespace = {"re": re, "_has_word": _has_word}
exec(compile(ast.Module(body=_helpers, type_ignores=[]),
             "<mailbox-reader-header-search-tests>", "exec"), _namespace)
_imap_header_search_candidates = _namespace["_imap_header_search_candidates"]


class _CandidateMail:
    def __init__(self):
        self.search_calls = []
        self.fetch_calls = []
        self.headers = {
            b"1": b"From: sender@example.test\r\n\r\n",
            b"2": b"Subject: Order confirmation\r\n\r\n",
            b"3": b"X-Order-Reference: AB-123\r\n\r\n",
        }

    def search(self, charset, *criteria):
        self.search_calls.append(criteria)
        if criteria == ("TEXT", '"Order"'):
            return "OK", [b"1 2 3"]
        if criteria == ("ALL",):
            raise AssertionError("Header candidate search should not scan ALL IDs")
        raise AssertionError("Unexpected search criteria: %r" % (criteria,))

    def fetch(self, message_ids, query):
        self.fetch_calls.append((message_ids, query))
        ids = message_ids.split(b",") if isinstance(message_ids, bytes) else [message_ids]
        return "OK", [
            (mid + b" FETCH (BODY[HEADER])", self.headers[mid])
            for mid in ids
        ]


class MailboxReaderHeaderSearchTests(unittest.TestCase):
    def test_text_candidates_are_verified_against_headers(self):
        mail = _CandidateMail()
        logs = []
        result = _imap_header_search_candidates(
            mail, "Order", "Order", logs.append
        )
        self.assertEqual(result, [b"2", b"3"])
        self.assertEqual(mail.search_calls, [("TEXT", '"Order"')])
        self.assertEqual(len(mail.fetch_calls), 1)
        self.assertIn("3 candidate message(s)", "\n".join(logs))

    def test_empty_server_candidate_set_returns_without_fetching(self):
        mail = _CandidateMail()
        mail.search = lambda charset, *criteria: ("OK", [b""])
        self.assertEqual(
            _imap_header_search_candidates(mail, "absent", "absent", lambda _: None),
            [],
        )
        self.assertEqual(mail.fetch_calls, [])


if __name__ == "__main__":
    unittest.main()
