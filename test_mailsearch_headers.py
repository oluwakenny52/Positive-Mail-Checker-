#!/usr/bin/env python3
"""Regression tests for the Keyword Hits all-headers search option."""
import ast
from pathlib import Path
import unittest

import mailsearch


_reader_source = (Path(__file__).parent / "pages" / "3_Mailbox_Reader.py").read_text(
    encoding="utf-8"
)
_reader_tree = ast.parse(_reader_source)
_chunk_helper = next(
    node for node in _reader_tree.body
    if isinstance(node, ast.FunctionDef) and node.name == "_imap_search_id_chunks"
)
_chunk_namespace = {}
exec(compile(ast.Module(body=[_chunk_helper], type_ignores=[]),
             "<imap-search-chunk-test>", "exec"), _chunk_namespace)
_imap_search_id_chunks = _chunk_namespace["_imap_search_id_chunks"]


_RAW = (
    b"From: sender@example.test\r\n"
    b"To: person@example.test\r\n"
    b"Subject: Monthly update\r\n"
    b"X-Order-Reference: ZXQ-918\r\n"
    b"\r\n"
    b"the body has a separate receipt code"
)
_HEADERS = _RAW.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"


class _FakeMail:
    def select(self, folder, readonly=True):
        return "OK", [b"1"]

    def search(self, charset, criteria):
        return "OK", [b"1"]

    def fetch(self, message_id, query):
        if "HEADER" in query:
            return "OK", [(b"1 FETCH", _HEADERS)]
        if query == "(BODY.PEEK[])":
            return "OK", [(b"1 FETCH", _RAW)]
        if query == "(BODY.PEEK[TEXT])":
            return "OK", [(b"1 FETCH", b"the body has a separate receipt code")]
        raise AssertionError("Unexpected FETCH query: %s" % query)


class KeywordHeaderSearchTests(unittest.TestCase):
    def test_header_search_fetches_are_small_and_keep_all_ids(self):
        ids = [str(number).encode("ascii") for number in range(1, 26)]
        chunks = list(_imap_search_id_chunks(ids, "HEADERS"))
        self.assertEqual([len(chunk) for chunk in chunks], [10, 10, 5])
        self.assertEqual([message_id for chunk in chunks for message_id in chunk], ids)

    def test_other_search_fallback_chunk_size_is_unchanged(self):
        ids = [str(number).encode("ascii") for number in range(1, 252)]
        chunks = list(_imap_search_id_chunks(ids, "SUBJECT"))
        self.assertEqual([len(chunk) for chunk in chunks], [250, 1])

    def test_pop3_message_numbers_accept_bytes_and_text(self):
        self.assertEqual(
            mailsearch._pop_message_numbers([b"1 1200", "2 900", b"."]),
            [1, 2],
        )

    def test_all_headers_finds_custom_header(self):
        hits, note = mailsearch.search(
            _FakeMail(), "INBOX", "ZXQ-918",
            fields=["headers"], scan_limit=1, body_scan=0,
        )
        self.assertEqual(note, "")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["where"], "header")
        self.assertEqual(hits[0]["counts"]["ZXQ-918"], 1)

    def test_subject_only_does_not_match_custom_header(self):
        hits, note = mailsearch.search(
            _FakeMail(), "INBOX", "ZXQ-918",
            fields=["subject"], scan_limit=1, body_scan=0,
        )
        self.assertEqual(hits, [])
        self.assertEqual(note, "no keyword matched in the scanned window")

    def test_body_selection_still_scans_body(self):
        hits, note = mailsearch.search(
            _FakeMail(), "INBOX", "receipt code",
            fields=["body"], scan_limit=1, body_scan=1,
        )
        self.assertEqual(note, "")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["where"], "body")


if __name__ == "__main__":
    unittest.main()
