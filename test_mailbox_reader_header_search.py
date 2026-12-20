#!/usr/bin/env python3
"""Regression tests for the Mailbox Reader's server-prefiltered header search."""
import ast
from email import message_from_bytes
from pathlib import Path
import re
import time
import unittest


_reader_source = (Path(__file__).parent / "pages" / "3_Mailbox_Reader.py").read_text(
    encoding="utf-8"
)
_reader_tree = ast.parse(_reader_source)
_helper_names = {
    "_imap_search_id_chunks",
    "_imap_batch_fetch_map",
    "_imap_search_summary",
    "_imap_header_search_candidates",
    "_parse_imap_message",
}
_helpers = [
    node for node in _reader_tree.body
    if isinstance(node, ast.FunctionDef) and node.name in _helper_names
]


def _has_word(haystack, needles):
    return any(re.search(r"(?<![a-z0-9])" + re.escape(needle)
                         + r"(?![a-z0-9])", haystack)
               for needle in needles)


_namespace = {
    "re": re,
    "time": time,
    "_has_word": _has_word,
    "message_from_bytes": message_from_bytes,
    "decode_hdr": lambda value: value,
}
exec(compile(ast.Module(body=_helpers, type_ignores=[]),
             "<mailbox-reader-header-search-tests>", "exec"), _namespace)
_imap_header_search_candidates = _namespace["_imap_header_search_candidates"]
_imap_search_id_chunks = _namespace["_imap_search_id_chunks"]
_imap_batch_fetch_map = _namespace["_imap_batch_fetch_map"]
_imap_search_summary = _namespace["_imap_search_summary"]
_parse_imap_message = _namespace["_parse_imap_message"]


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
    def test_candidate_ids_are_chunked_into_250_id_batches(self):
        ids = [str(i).encode("ascii") for i in range(1, 502)]
        chunks = list(_imap_search_id_chunks(ids, "HEADERS"))
        self.assertEqual([len(chunk) for chunk in chunks], [250, 250, 1])
        self.assertEqual(chunks[0][0], b"1")
        self.assertEqual(chunks[-1], [b"501"])

    def test_batch_fetch_results_are_mapped_by_message_sequence_number(self):
        first = (b"7 (FLAGS (\\Seen) BODY[HEADER] {10}", b"Subject: one")
        second = (b"12 (FLAGS () BODY[HEADER] {10}", b"Subject: two")
        result = _imap_batch_fetch_map([first, b"ignored", second])
        self.assertEqual(result, {b"7": first, b"12": second})

    def test_search_summary_limits_id_diagnostics(self):
        self.assertEqual(_imap_search_summary([b""]), "0 IDs")
        self.assertEqual(
            _imap_search_summary([b" ".join(str(i).encode() for i in range(1, 20))]),
            "19 IDs (first: 1 2 3 4 5 6 7 8 9 10 11 12 ...)",
        )

    def test_header_only_message_parse_marks_body_as_unloaded(self):
        parsed = _parse_imap_message(
            b"From: sender@example.test\r\nSubject: Order\r\n\r\n",
            b"17",
            "INBOX",
            "(FLAGS ())",
            load_body=False,
        )
        self.assertEqual(parsed["subject"], "Order")
        self.assertEqual(parsed["from"], "sender@example.test")
        self.assertEqual(parsed["body"], "")
        self.assertFalse(parsed["body_loaded"])

    def test_text_candidates_are_verified_against_headers(self):
        mail = _CandidateMail()
        logs = []
        progress = []
        result = _imap_header_search_candidates(
            mail, "Order", "Order", logs.append, progress.append
        )
        self.assertEqual(result, [b"2", b"3"])
        self.assertEqual(mail.search_calls, [("TEXT", '"Order"')])
        self.assertEqual(len(mail.fetch_calls), 1)
        self.assertIn("3 candidate message(s)", "\n".join(logs))
        self.assertIn("Checking 3 possible header matches...", progress)
        self.assertTrue(any("3/3 candidates" in message for message in progress))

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
