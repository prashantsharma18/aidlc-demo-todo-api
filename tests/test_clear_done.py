"""Story 1.1, written before the code: the call that deletes every done item at once.

The clear is ``POST /items/clear-done``, sent as ``application/json``; it carries no ids, and any body is ignored.
It answers ``200 {"items": [...]}`` with the items the service kept.
"""

import http.client
import json
import os
import threading
import unittest
from unittest import mock

from tests import test_server as base
from todo_api import storage

CLEAR = "/items/clear-done"
ALLOWED = base.ALLOWED

# Ten items, five of them done, some with extra fields. The highest id (10) is done, and there is no saved
# next_id, so the id the next add gets (11) comes from that highest id.
TEN = {"items": [
    {"id": 1, "title": "Call the bank", "done": False, "note": "before noon"},
    {"id": 2, "title": "Buy milk", "done": True},
    {"id": 3, "title": "Book dentist", "done": False},
    {"id": 4, "title": "Water plants", "done": True, "note": "the ferns"},
    {"id": 5, "title": "Pay rent", "done": False, "tags": ["home"]},
    {"id": 6, "title": "Return library book", "done": True},
    {"id": 7, "title": "Fix bike", "done": False},
    {"id": 8, "title": "Send card", "done": True},
    {"id": 9, "title": "Clean oven", "done": False, "note": "Saturday"},
    {"id": 10, "title": "Renew passport", "done": True},
]}
TEN_KEPT = [item for item in TEN["items"] if not item["done"]]


class ClearDone(base.ServerTestCase):
    def write_ten(self):
        data = json.dumps(TEN).encode("utf-8")
        self.write_file(data)
        return data

    def clear(self, body=b"{}", **kwargs):
        return self.request("POST", CLEAR, body=body, **kwargs)

    def saved(self):
        return json.loads(self.data_file.read_bytes().decode("utf-8"))

    def listed(self, port=None):
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        try:
            conn.request("GET", "/items")
            return json.loads(conn.getresponse().read())
        finally:
            conn.close()

    def test_e01_req_13_2_the_preflight_of_the_clear_allows_the_page_to_send_it(self):
        for origin in ALLOWED:
            with self.subTest(origin=origin):
                response, raw = self.request("OPTIONS", CLEAR, origin=origin, headers={
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type",
                })
                self.assertEqual(response.status, 204)
                methods = [m.strip() for m in (response.getheader("Access-Control-Allow-Methods") or "").split(",")]
                self.assertIn("POST", methods)
                allowed = [h.strip().lower()
                           for h in (response.getheader("Access-Control-Allow-Headers") or "").split(",")]
                self.assertIn("content-type", allowed)
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), origin)
                self.assertEqual(response.getheader("Vary"), "Origin")
        self.assertFalse(self.data_file.exists())

    def test_e01_req_14_deletes_the_items_done_at_that_moment_not_the_ids_sent(self):
        self.write_file(base.THREE_ITEMS)  # only item 2 is done
        # Another tab unticks item 2 and ticks item 3 before the clear; the page still sends the old done id.
        self.assertEqual(self.request("PATCH", "/items/2", body=b'{"done": false}')[0].status, 200)
        self.assertEqual(self.request("PATCH", "/items/3", body=b'{"done": true}')[0].status, 200)
        response, _ = self.clear(body=b'{"ids": [2]}')
        self.assertEqual([item["id"] for item in self.listed()["items"]], [1, 2])
        self.assertEqual(response.status, 200)

    def test_e01_req_14_2_a_clear_keeps_next_id_so_ids_are_never_reused(self):
        self.write_ten()
        self.clear()
        self.assertEqual(self.saved().get("next_id"), 11)
        response, raw = self.request("POST", "/items", body=b'{"title": "Buy eggs"}')
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(raw)["id"], 11)

    def test_e01_req_15_each_item_not_done_is_kept_unchanged_in_its_place(self):
        self.write_ten()
        self.clear(origin=ALLOWED[0])
        self.assertEqual(self.listed()["items"], TEN_KEPT)
        self.assertEqual(self.listed(base.start_server(self, self.data_file))["items"], TEN_KEPT)

    def test_e01_req_16_a_failed_save_leaves_the_saved_list_unchanged(self):
        data = self.write_ten()
        with mock.patch.object(storage.os, "replace", side_effect=OSError(28, "No space left on device")):
            response, raw = self.clear(origin=ALLOWED[0])
        self.assert_error(response, raw, 500, "storage_unwritable")
        self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])

    def test_e01_req_17_1_the_answer_is_exactly_the_items_the_service_kept(self):
        self.write_ten()
        response, raw = self.clear()
        self.assertEqual(response.status, 200)
        self.assert_json(response)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"items": TEN_KEPT})
        self.assertEqual(json.loads(raw.decode("utf-8")), self.listed())

    def test_e01_req_26_get_head_and_post_without_json_delete_nothing(self):
        data = self.write_ten()
        calls = [
            ("GET", None, {}),
            ("HEAD", None, {}),
            ("POST", b"{}", {"Content-Type": None}),
            ("POST", b"{}", {"Content-Type": "text/plain"}),
            ("POST", b"done=1", {"Content-Type": "application/x-www-form-urlencoded"}),
            ("POST", b"--b--\r\n", {"Content-Type": "multipart/form-data; boundary=b"}),
        ]
        for method, body, headers in calls:
            with self.subTest(method=method, content_type=headers.get("Content-Type", "-")):
                self.request(method, CLEAR, origin=ALLOWED[0], body=body, headers=headers)
                self.assertEqual(self.data_file.read_bytes(), data)
        # The address is live: the same address, sent as JSON, does clear.
        response, _ = self.clear()
        self.assertEqual(response.status, 200)
        self.assertEqual(self.listed()["items"], TEN_KEPT)


class ClearDoneEdges(base.ServerTestCase):
    """Matrix rows beyond the written-first tests: an unreadable file, nothing to clear, cross-origin headers."""

    write_ten = ClearDone.write_ten
    clear = ClearDone.clear

    def test_e01_req_16_an_unreadable_file_is_storage_unreadable_and_never_written(self):
        for name, data in base.UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.clear(origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), data)
                self.assertEqual(os.listdir(self._tmp.name), ["items.json"])

    def test_e01_req_14_nothing_done_answers_the_list_and_writes_nothing(self):
        data = json.dumps({"items": [item for item in TEN["items"] if not item["done"]]}).encode("utf-8")
        self.write_file(data)  # not in the format write_items saves, so any save would change the bytes
        response, raw = self.clear()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"items": TEN_KEPT})
        self.assertEqual(self.data_file.read_bytes(), data)

    def test_e01_req_14_no_file_answers_an_empty_list_and_creates_no_file(self):
        response, raw = self.clear()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"items": []})
        self.assertFalse(self.data_file.exists())
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_every_clear_answer_carries_the_cross_origin_headers(self):
        def unwritable():
            return mock.patch.object(storage.os, "replace", side_effect=OSError(28, "No space left on device"))

        def internal():
            return mock.patch.object(storage, "read_store", side_effect=RuntimeError("boom"))

        cases = [
            ("200", None, 200),
            ("unreadable", None, 500),
            ("unwritable", unwritable, 500),
            ("internal", internal, 500),
        ]
        for name, patch, status in cases:
            for origin in ALLOWED + ("http://evil.example", "*", None):
                with self.subTest(name, origin=origin):
                    if name == "unreadable":
                        self.write_file(b"not json")
                    else:
                        self.write_ten()
                    if patch is None:
                        response, _ = self.clear(origin=origin)
                    else:
                        with patch():
                            response, _ = self.clear(origin=origin)
                    self.assertEqual(response.status, status)
                    expected = origin if origin in ALLOWED else None
                    self.assertEqual(response.getheader("Access-Control-Allow-Origin"), expected)
                    self.assertEqual(response.getheader("Vary"), "Origin")

    def test_inv_1_a_clear_and_an_add_at_the_same_moment_both_save_under_the_lock(self):
        self.write_ten()
        held = []
        real_write = storage.write_items

        def write_checking_lock(path, items, *rest):
            held.append(self.server.lock.locked())
            real_write(path, items, *rest)

        results = {}
        with mock.patch.object(storage, "write_items", side_effect=write_checking_lock):
            threads = [
                threading.Thread(target=lambda: results.update(clear=self.clear())),
                threading.Thread(target=lambda: results.update(add=self.request(
                    "POST", "/items", body=b'{"title": "Buy eggs"}'))),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(held, [True, True])
        self.assertEqual(results["clear"][0].status, 200)
        self.assertEqual(results["add"][0].status, 201)
        saved = json.loads(self.data_file.read_bytes().decode("utf-8"))
        self.assertEqual(saved["items"], TEN_KEPT + [{"id": 11, "title": "Buy eggs", "done": False}])
        self.assertEqual(saved["next_id"], 12)

    def test_bad_content_length_is_400_with_cross_origin_headers_and_nothing_deleted(self):
        data = self.write_ten()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", CLEAR)
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "abc")
            conn.putheader("Origin", ALLOWED[0])
            conn.endheaders()
            response = conn.getresponse()
            self.assert_error(response, response.read(), 400, "bad_request")
        finally:
            conn.close()
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(response.getheader("Vary"), "Origin")
        self.assertEqual(self.data_file.read_bytes(), data)

    def test_not_json_is_415_with_cross_origin_headers_and_nothing_deleted(self):
        data = self.write_ten()
        response, raw = self.clear(origin=ALLOWED[1], headers={"Content-Type": "text/plain"})
        self.assert_error(response, raw, 415, "not_json")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[1])
        self.assertEqual(response.getheader("Vary"), "Origin")
        self.assertEqual(self.data_file.read_bytes(), data)

    def test_a_json_typed_body_that_is_not_json_is_ignored_and_clears(self):
        self.write_ten()
        response, raw = self.clear(body=b"not json")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"items": TEN_KEPT})

    def test_e01_req_14_2_a_clear_keeps_a_saved_next_id_above_the_highest_id(self):
        # Earlier deletes pushed the counter past the highest id + 1; the clear must save it as read.
        self.write_file(json.dumps({**TEN, "next_id": 20}).encode("utf-8"))
        self.assertEqual(self.clear()[0].status, 200)
        self.assertEqual(json.loads(self.data_file.read_bytes().decode("utf-8"))["next_id"], 20)
        response, raw = self.request("POST", "/items", body=b'{"title": "Buy eggs"}')
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(raw)["id"], 20)

    def test_e01_req_26_get_and_head_on_the_clear_address_are_not_found(self):
        data = self.write_ten()
        response, raw = self.request("GET", CLEAR, origin=ALLOWED[0])
        self.assert_error(response, raw, 404, "not_found")
        response, _ = self.request("HEAD", CLEAR, origin=ALLOWED[0])
        self.assertEqual(response.status, 404)
        self.assertEqual(self.data_file.read_bytes(), data)

    def test_other_methods_on_the_clear_address_are_not_found(self):
        data = self.write_ten()
        for method in ("PUT", "PATCH", "DELETE"):
            with self.subTest(method):
                response, raw = self.request(method, CLEAR, origin=ALLOWED[1], body=b"{}")
                self.assert_error(response, raw, 404, "not_found")
                self.assertEqual(self.data_file.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
