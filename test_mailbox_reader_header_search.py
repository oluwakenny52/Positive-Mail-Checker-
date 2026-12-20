#!/usr/bin/env python3
"""Regression tests for the Mailbox Reader's server-prefiltered header search."""
import ast
from email import message_from_bytes
from pathlib import Path
import re
import time
import math
from types import SimpleNamespace
import unittest


_reader_source = (Path(__file__).parent / "pages" / "3_Mailbox_Reader.py").read_text(
    encoding="utf-8"
)
_reader_tree = ast.parse(_reader_source)
_helper_names = {
    "_imap_search_id_chunks",
    "_imap_sequence_set",
    "_imap_batch_fetch_map",
    "_imap_search_summary",
    "_imap_header_search_candidates",
    "_execute_single_imap_search_safely",
    "fetch_messages_paginated",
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
    "_IMAP_HEADER_FALLBACK_LIMIT": 1000,
    "_IMAP_NETWORK_ERRORS": (TimeoutError, OSError),
    "List": list,
    "math": math,
    "MsVerdict": type("MsVerdict", (Exception,), {}),
    "_SOCKET_DEAD": (TimeoutError, OSError),
    "_cache_pause": lambda: None,
    "_cache_resume": lambda: None,
    "get_imap_path": lambda folder: folder,
    "encode_imap_utf7": lambda folder: folder,
    "search_log": lambda message: None,
    "otp_log": lambda message: None,
    "debug_log": lambda message: None,
    "st": SimpleNamespace(
        session_state=SimpleNamespace(
            search_diag_logs=[],
            otp_diag_logs=[],
            folder_debug_logs=[],
            search_total_matched_count=0,
            search_page_rows=0,
        )
    ),
}
exec(compile(ast.Module(body=_helpers, type_ignores=[]),
             "<mailbox-reader-header-search-tests>", "exec"), _namespace)
_imap_header_search_candidates = _namespace["_imap_header_search_candidates"]
_imap_search_id_chunks = _namespace["_imap_search_id_chunks"]
_imap_sequence_set = _namespace["_imap_sequence_set"]
_imap_batch_fetch_map = _namespace["_imap_batch_fetch_map"]
_imap_search_summary = _namespace["_imap_search_summary"]
_parse_imap_message = _namespace["_parse_imap_message"]
_execute_single_imap_search_safely = _namespace[
    "_execute_single_imap_search_safely"
]
fetch_messages_paginated = _namespace["fetch_messages_paginated"]
_namespace["_parse_imap_message"] = (
    lambda raw, mid, folder, flags, load_body=True: {
        "id": mid.decode() if isinstance(mid, bytes) else str(mid),
        "folder": folder,
        "from": "sender@example.test",
        "to": "",
        "subject": "Order",
        "categories": [],
    }
)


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
        if isinstance(message_ids, str):
            ids = []
            for item in message_ids.split(","):
                if ":" in item:
                    start, end = map(int, item.split(":"))
                    ids.extend(str(number).encode("ascii")
                               for number in range(start, end + 1))
                else:
                    ids.append(item.encode("ascii"))
        else:
            ids = message_ids.split(b",") if isinstance(message_ids, bytes) else [message_ids]
        return "OK", [
            (mid + b" FETCH (BODY[HEADER])", self.headers[mid])
            for mid in ids
        ]


class _FallbackMail:
    def __init__(self):
        self.fetch_calls = []

    def search(self, charset, *criteria):
        if criteria == ("TEXT", '"Order"'):
            return "NO", []
        if criteria == ("ALL",):
            return "OK", [b"1 2 3 4 5"]
        raise AssertionError("Unexpected search criteria: %r" % (criteria,))

    def fetch(self, message_ids, query):
        self.fetch_calls.append((message_ids, query))
        ids = []
        for item in message_ids.split(","):
            if ":" in item:
                start, end = map(int, item.split(":"))
                ids.extend(range(start, end + 1))
            else:
                ids.append(int(item))
        return "OK", [
            (f"{message_id} FETCH".encode("ascii"),
             b"Subject: Order\r\n\r\n" if message_id >= 4
             else b"Subject: unrelated\r\n\r\n")
            for message_id in ids
        ]


class _TimeoutMail:
    def search(self, charset, *criteria):
        raise TimeoutError("read timed out")


class _CachedPageMail:
    def __init__(self):
        self.search_calls = []
        self.fetch_calls = []

    def search(self, charset, *criteria):
        self.search_calls.append(criteria)
        raise AssertionError("Cached page navigation must not search folders")

    def select(self, folder, readonly=True):
        return "OK", [b"1"]

    def fetch(self, message_id, query):
        self.fetch_calls.append((message_id, query))
        return "OK", [(b"3 (FLAGS ())", b"From: sender\r\nSubject: Order\r\n\r\nbody")]


class MailboxReaderHeaderSearchTests(unittest.TestCase):
    def test_candidate_ids_are_chunked_into_50_id_batches(self):
        ids = [str(i).encode("ascii") for i in range(1, 502)]
        chunks = list(_imap_search_id_chunks(ids, "HEADERS"))
        self.assertEqual([len(chunk) for chunk in chunks], [50] * 10 + [1])
        self.assertEqual(chunks[0][0], b"1")
        self.assertEqual(chunks[-1], [b"501"])

    def test_numeric_message_ids_are_compressed_to_imap_sequence_sets(self):
        self.assertEqual(
            _imap_sequence_set([b"8", b"2", b"3", b"1", b"5", b"5"]),
            "1:3,5,8",
        )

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

    def test_candidate_cap_keeps_newest_ids_only(self):
        mail = _CandidateMail()
        logs = []
        result = _imap_header_search_candidates(
            mail, "Order", "Order", logs.append,
            mailbox_size=3, max_candidates=2,
        )
        self.assertEqual(result, [b"2", b"3"])
        self.assertIn("newest 2 of 3 candidates", "\n".join(logs))

    def test_out_of_range_text_ids_fall_back_without_fetching(self):
        mail = _CandidateMail()
        self.assertIsNone(
            _imap_header_search_candidates(
                mail, "Order", "Order", lambda _: None, mailbox_size=2
            )
        )
        self.assertEqual(mail.fetch_calls, [])

    def test_fallback_scan_respects_depth_and_fetches_compact_sequence_ranges(self):
        mail = _FallbackMail()
        result = _execute_single_imap_search_safely(
            mail, "HEADERS", "Order", lambda _: None,
            mailbox_size=5, max_search_depth=2,
        )
        self.assertEqual(result, ("OK_FALLBACK", [b"4 5"]))
        self.assertEqual(
            mail.fetch_calls,
            [("4:5", "(BODY.PEEK[HEADER])")],
        )

    def test_header_prefilter_does_not_hide_network_timeouts(self):
        with self.assertRaisesRegex(TimeoutError, "read timed out"):
            _imap_header_search_candidates(
                _TimeoutMail(), "Order", "Order", lambda _: None
            )

    def test_pager_reuses_precomputed_matches_without_rescanning(self):
        mail = _CachedPageMail()
        cached_ids = [("INBOX", b"3")]
        output_ids = []
        messages = fetch_messages_paginated(
            mail, "user@example.test", "password", "imap.example.test",
            ["INBOX"], "Order", "HEADERS",
            mode="SEARCH", page_size=1, page_number=1,
            log_target="SEARCH", precomputed_matches=cached_ids,
            match_ids_out=output_ids,
        )
        self.assertEqual(mail.search_calls, [])
        self.assertEqual(mail.fetch_calls, [(b"3", "(FLAGS BODY.PEEK[])")])
        self.assertEqual(output_ids, cached_ids)
        self.assertEqual(len(messages), 1)


if __name__ == "__main__":
    unittest.main()
