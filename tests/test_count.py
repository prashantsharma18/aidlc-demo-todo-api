"""Story 1.2: ``GET /items/count`` answers ``{"left": n, "done": n}``."""

import json
import os
import unittest

from tests import test_server as base

COUNT = "/items/count"
ALLOWED = base.ALLOWED


class Count(base.ServerTestCase):
    def test_e01_req_04_two_left_one_done(self):
        self.write_file(base.THREE_ITEMS)  # only item 2 is done
        response, raw = self.request("GET", COUNT, origin=ALLOWED[0])
        self.assertEqual(response.status, 200)
        self.assert_json(response)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"left": 2, "done": 1})
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(response.getheader("Vary"), "Origin")

    def test_e01_req_04_follows_a_tick(self):
        self.write_file(base.THREE_ITEMS)
        self.request("PATCH", "/items/1", body=b'{"done": true}')
        _, raw = self.request("GET", COUNT)
        self.assertEqual(json.loads(raw), {"left": 1, "done": 2})

    def test_e01_req_06_answer_gives_no_permission_to_reuse_it(self):
        # A browser that may keep the count shows an old number after a tick (story 1.3, REQ-01).
        self.write_file(base.THREE_ITEMS)
        response, _ = self.request("GET", COUNT)
        self.assertEqual(response.status, 200)
        self.assertNotIn("max-age", (response.getheader("Cache-Control") or "").lower())
        self.assertNotIn("immutable", (response.getheader("Cache-Control") or "").lower())
        self.assertIsNone(response.getheader("Expires"))

    def test_e01_req_05_empty_list(self):
        self.write_file(b'{"items": []}')
        response, raw = self.request("GET", COUNT)
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), {"left": 0, "done": 0})

    def test_e01_req_05_no_file_and_none_created(self):
        response, raw = self.request("GET", COUNT)
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), {"left": 0, "done": 0})
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_inv_1_unreadable_file_is_storage_unreadable_and_unchanged(self):
        for name, data in base.UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.request("GET", COUNT, origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), data)

    def test_other_methods_are_not_found_and_item_routes_are_unchanged(self):
        self.write_file(base.THREE_ITEMS)
        for method in ("POST", "PATCH", "DELETE", "PUT"):
            with self.subTest(method):
                response, raw = self.request(method, COUNT, origin=ALLOWED[1], body=b"{}")
                self.assert_error(response, raw, 404, "not_found")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[1])
        self.assertEqual(self.data_file.read_bytes(), base.THREE_ITEMS)
        response, raw = self.request("GET", "/items/1")
        self.assert_error(response, raw, 404, "not_found")
        response, _ = self.request("PATCH", "/items/1", body=b'{"done": true}')
        self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()
