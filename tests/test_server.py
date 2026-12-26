import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from todo_api import storage
from todo_api.server import make_server

ALLOWED = ("http://localhost:8001", "http://127.0.0.1:8001")

THREE_ITEMS = (
    '{"items": [\n'
    '  {"id": 1, "title": "Call the bank", "done": false},\n'
    '  {"id": 2, "title": "Buy milk", "done": true},\n'
    '  {"id": 3, "title": "Book dentist", "done": false}\n'
    ']}\n'
).encode("utf-8")


class ServerTestCase(unittest.TestCase):
    """Starts the service on a free port in a thread, answering from a temporary data file."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_file = Path(self._tmp.name) / "items.json"
        self.server = make_server("127.0.0.1", 0, self.data_file, verbose=False)
        self.port = self.server.server_address[1]
        self.assertNotEqual(self.port, 8000)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                                  daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join()

        self.addCleanup(stop)

    def request(self, method, path, origin=None, body=None, headers=None):
        """Send one request. With a body, Content-Type is application/json unless ``headers`` says otherwise;
        a ``None`` value in ``headers`` leaves that header out."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            sent = {}
            if origin is not None:
                sent["Origin"] = origin
            if body is not None:
                sent["Content-Type"] = "application/json"
            sent.update(headers or {})
            sent = {k: v for k, v in sent.items() if v is not None}
            conn.request(method, path, body=body, headers=sent)
            response = conn.getresponse()
            raw = response.read()
            return response, raw
        finally:
            conn.close()

    def write_file(self, data):
        self.data_file.write_bytes(data)

    def assert_json(self, response):
        self.assertEqual(response.getheader("Content-Type"), "application/json; charset=utf-8")

    def assert_error(self, response, raw, status, code):
        self.assertEqual(response.status, status)
        self.assert_json(response)
        body = json.loads(raw.decode("utf-8"))
        self.assertEqual(body["error"]["code"], code)
        self.assertIsInstance(body["error"]["message"], str)


class ListItems(ServerTestCase):
    def test_returns_the_file_items_in_file_order(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.request("GET", "/items")
        self.assertEqual(response.status, 200)
        self.assert_json(response)
        self.assertEqual(json.loads(raw.decode("utf-8")), json.loads(THREE_ITEMS.decode("utf-8")))
        self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_query_string_is_ignored(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.request("GET", "/items?x=1")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(json.loads(raw)["items"]), 3)

    def test_file_is_read_on_every_request(self):
        self.write_file(THREE_ITEMS)
        self.request("GET", "/items")
        self.write_file(b'{"items": [{"id": 7, "title": "New", "done": false}]}')
        _, raw = self.request("GET", "/items")
        self.assertEqual(json.loads(raw), {"items": [{"id": 7, "title": "New", "done": False}]})

    def test_extra_keys_are_allowed_and_returned(self):
        self.write_file(b'{"items": [{"id": 1, "title": "A", "done": false, "note": "x"}]}')
        response, raw = self.request("GET", "/items")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["items"][0]["note"], "x")

    def test_missing_file_is_an_empty_list_and_is_not_created(self):
        response, raw = self.request("GET", "/items")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), {"items": []})
        self.assertFalse(self.data_file.exists())
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_title_is_returned_byte_for_byte(self):
        title = "<b>Oat  milk</b>"
        self.write_file(json.dumps({"items": [{"id": 1, "title": title, "done": False}]}).encode("utf-8"))
        _, raw = self.request("GET", "/items")
        self.assertIn(title.encode("utf-8"), raw)
        self.assertEqual(json.loads(raw)["items"][0]["title"], title)

    def test_non_ascii_title_is_sent_as_utf8(self):
        title = "Café ☕"
        self.write_file(json.dumps({"items": [{"id": 1, "title": title, "done": False}]},
                                   ensure_ascii=False).encode("utf-8"))
        _, raw = self.request("GET", "/items")
        self.assertIn(title.encode("utf-8"), raw)


UNREADABLE = {
    "not JSON": b'{"items": [',
    "not UTF-8": b'{"items": [{"id": 1, "title": "\xff\xfe", "done": false}]}',
    "top level not an object": b'[]',
    "no items key": b'{"things": []}',
    "items not a list": b'{"items": {}}',
    "item not an object": b'{"items": ["Buy milk"]}',
    "item missing title": b'{"items": [{"id": 1, "done": false}]}',
    "title not a string": b'{"items": [{"id": 1, "title": 5, "done": false}]}',
    "item missing done": b'{"items": [{"id": 1, "title": "A"}]}',
    "done not a bool": b'{"items": [{"id": 1, "title": "A", "done": 0}]}',
    "item missing id": b'{"items": [{"title": "A", "done": false}]}',
    "id zero": b'{"items": [{"id": 0, "title": "A", "done": false}]}',
    "id negative": b'{"items": [{"id": -1, "title": "A", "done": false}]}',
    "id a float": b'{"items": [{"id": 1.5, "title": "A", "done": false}]}',
    "id a whole float": b'{"items": [{"id": 1.0, "title": "A", "done": false}]}',
    "id a string": b'{"items": [{"id": "1", "title": "A", "done": false}]}',
    "id a bool": b'{"items": [{"id": true, "title": "A", "done": false}]}',
    "repeated id": (b'{"items": [{"id": 1, "title": "A", "done": false},'
                    b' {"id": 1, "title": "B", "done": true}]}'),
    "NaN": b'{"items": [{"id": NaN, "title": "A", "done": false}]}',
    "deeply nested": b'{"items": ' + b"[" * 100000 + b"]" * 100000 + b"}",
    "title with a lone surrogate": b'{"items": [{"id": 1, "title": "\\ud800", "done": false}]}',
}


class UnreadableFile(ServerTestCase):
    def test_each_unreadable_file_is_storage_unreadable_and_unchanged(self):
        for name, data in UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.request("GET", "/items", origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), data)

    def test_service_keeps_running_after_an_unreadable_file(self):
        self.write_file(b"not json")
        self.request("GET", "/items")
        self.write_file(THREE_ITEMS)
        response, _ = self.request("GET", "/items")
        self.assertEqual(response.status, 200)

    def test_path_that_is_a_directory_is_storage_unreadable(self):
        self.data_file.mkdir()
        response, raw = self.request("GET", "/items")
        self.assert_error(response, raw, 500, "storage_unreadable")
        self.assertTrue(self.data_file.is_dir())
        self.assertEqual(os.listdir(self.data_file), [])


class CrossOrigin(ServerTestCase):
    def check_cors(self, method, path, status):
        for origin in ALLOWED:
            with self.subTest(method=method, path=path, origin=origin):
                response, _ = self.request(method, path, origin=origin)
                self.assertEqual(response.status, status)
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), origin)
                self.assertEqual(response.getheader("Vary"), "Origin")
        for origin in ("http://evil.example", None, "http://localhost:8000"):
            with self.subTest(method=method, path=path, origin=origin):
                response, _ = self.request(method, path, origin=origin)
                self.assertEqual(response.status, status)
                self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
                self.assertEqual(response.getheader("Vary"), "Origin")

    def test_200(self):
        self.write_file(THREE_ITEMS)
        self.check_cors("GET", "/items", 200)

    def test_404(self):
        self.check_cors("GET", "/nope", 404)

    def test_500(self):
        self.write_file(b"not json")
        self.check_cors("GET", "/items", 500)

    def test_never_a_wildcard(self):
        response, _ = self.request("GET", "/items", origin="*")
        self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))


class UnlistedCalls(ServerTestCase):
    def test_unlisted_calls_are_not_found_with_cors(self):
        self.write_file(THREE_ITEMS)
        calls = [
            ("GET", "/nope", None),
            ("DELETE", "/items", None),
            ("PATCH", "/items", b'{"done": true}'),
            ("POST", "/items/1", b'{"title": "Buy milk"}'),
            ("GET", "/items/1", None),
            ("PUT", "/items", None),
            ("BREW", "/items", None),
        ]
        for method, path, body in calls:
            with self.subTest(method=method, path=path):
                response, raw = self.request(method, path, origin=ALLOWED[1], body=body)
                self.assert_error(response, raw, 404, "not_found")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[1])
                self.assertEqual(response.getheader("Vary"), "Origin")
        self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)


class UnexpectedFailure(ServerTestCase):
    def test_exception_is_internal_with_cors_and_service_keeps_running(self):
        with mock.patch.object(storage, "read_items", side_effect=RuntimeError("boom")):
            response, raw = self.request("GET", "/items", origin=ALLOWED[0])
        self.assert_error(response, raw, 500, "internal")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(response.getheader("Vary"), "Origin")
        response, _ = self.request("GET", "/items")
        self.assertEqual(response.status, 200)


TWO_ITEMS_1_3 = (
    b'{"items": [{"id": 1, "title": "Call the bank", "done": false, "note": "kept"},'
    b' {"id": 3, "title": "Book dentist", "done": true}]}'
)


def start_server(test, data_file):
    """Start another service on a free port answering from ``data_file``; return its port."""
    server = make_server("127.0.0.1", 0, data_file, verbose=False)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        server.server_close()
        thread.join()

    test.addCleanup(stop)
    return server.server_address[1]


class AddItem(ServerTestCase):
    def post(self, body, **kwargs):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        return self.request("POST", "/items", body=body, **kwargs)

    def saved(self):
        return json.loads(self.data_file.read_bytes().decode("utf-8"))

    def test_add_is_201_with_the_next_id_and_saved_last(self):
        self.write_file(TWO_ITEMS_1_3)
        response, raw = self.post({"title": "Buy milk"})
        self.assertEqual(response.status, 201)
        self.assert_json(response)
        self.assertEqual(json.loads(raw), {"id": 4, "title": "Buy milk", "done": False})
        before = json.loads(TWO_ITEMS_1_3)["items"]
        self.assertEqual(self.saved(), {"items": before + [{"id": 4, "title": "Buy milk", "done": False}],
                                        "next_id": 5})
        _, raw = self.request("GET", "/items")
        self.assertEqual(json.loads(raw)["items"][-1]["title"], "Buy milk")

    def test_saved_file_is_utf8_json(self):
        self.post({"title": "Café ☕"})
        self.assertIn("Café ☕".encode("utf-8"), self.data_file.read_bytes())

    def test_same_title_twice_is_two_items(self):
        _, first = self.post({"title": "Buy milk"})
        _, second = self.post({"title": "Buy milk"})
        self.assertNotEqual(json.loads(first)["id"], json.loads(second)["id"])
        self.assertEqual([i["title"] for i in self.saved()["items"]], ["Buy milk", "Buy milk"])

    def test_extra_body_keys_are_ignored(self):
        response, raw = self.post({"title": "A", "done": True, "id": 99, "note": "x"})
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(raw), {"id": 1, "title": "A", "done": False})
        self.assertEqual(self.saved(), {"items": [{"id": 1, "title": "A", "done": False}], "next_id": 2})

    def test_charset_and_case_of_content_type_are_ignored(self):
        for value in ("application/json; charset=utf-8", "Application/JSON", " application/json ;x=y"):
            with self.subTest(value):
                response, _ = self.post({"title": "A"}, headers={"Content-Type": value})
                self.assertEqual(response.status, 201)

    def test_query_string_is_ignored(self):
        response, _ = self.request("POST", "/items?x=1", body=b'{"title": "A"}')
        self.assertEqual(response.status, 201)

    def test_missing_folder_and_file_are_created_and_kept_across_a_restart(self):
        data_file = Path(self._tmp.name) / "new" / "deeper" / "items.json"
        port = start_server(self, data_file)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/items", body=b'{"title": "Buy milk"}',
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(response.read())["id"], 1)
        conn.close()
        self.assertTrue(data_file.is_file())

        port = start_server(self, data_file)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/items")
        self.assertEqual(json.loads(conn.getresponse().read()),
                         {"items": [{"id": 1, "title": "Buy milk", "done": False}]})
        conn.close()

    def test_restart_lists_every_added_item_in_order(self):
        for title in ("one", "two", "three"):
            self.post({"title": title})
        port = start_server(self, self.data_file)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/items")
        self.assertEqual(json.loads(conn.getresponse().read()), {"items": [
            {"id": 1, "title": "one", "done": False},
            {"id": 2, "title": "two", "done": False},
            {"id": 3, "title": "three", "done": False},
        ]})
        conn.close()

    def test_title_is_kept_exactly(self):
        title = "  <b>Oat  milk</b> "
        response, raw = self.post({"title": title})
        self.assertEqual(json.loads(raw)["title"], title)
        self.assertEqual(self.saved()["items"][0]["title"], title)

    def test_blank_title_is_blank_title_and_nothing_is_saved(self):
        for title in ("", "   ", "\t\n"):
            with self.subTest(repr(title)):
                response, raw = self.post({"title": title}, origin=ALLOWED[0])
                self.assert_error(response, raw, 400, "blank_title")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertFalse(self.data_file.exists())
        self.write_file(THREE_ITEMS)
        response, raw = self.post({"title": " "})
        self.assert_error(response, raw, 400, "blank_title")
        self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_bad_body_is_bad_request_and_nothing_is_saved(self):
        bodies = {
            "title missing": b'{"name": "Buy milk"}',
            "title a number": b'{"title": 5}',
            "title null": b'{"title": null}',
            "body an array": b'[]',
            "body a string": b'"Buy milk"',
            "body not JSON": b'{"title": ',
            "body not UTF-8": b'{"title": "\xff\xfe"}',
            "title with a lone surrogate": b'{"title": "\\ud800"}',
            "deeply nested": b"[" * 30000 + b"]" * 30000,
            "deeply nested title": b'{"title": ' + b"[" * 30000 + b"]" * 30000 + b"}",
            "empty body": b"",
        }
        self.write_file(THREE_ITEMS)
        for name, body in bodies.items():
            with self.subTest(name):
                response, raw = self.post(body, origin=ALLOWED[1])
                self.assert_error(response, raw, 400, "bad_request")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[1])
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_body_of_exactly_64_kib_is_accepted(self):
        prefix, suffix = b'{"title": "', b'"}'
        body = prefix + b"a" * (64 * 1024 - len(prefix) - len(suffix)) + suffix
        response, _ = self.post(body)
        self.assertEqual(response.status, 201)

    def test_bad_or_too_large_content_length_is_bad_request(self):
        # The body is not sent: the service refuses on the header alone and closes the connection.
        for value in ("abc", "-1", str(64 * 1024 + 1)):
            with self.subTest(value):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                conn.putrequest("POST", "/items")
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", value)
                conn.endheaders()
                response = conn.getresponse()
                self.assert_error(response, response.read(), 400, "bad_request")
                conn.close()
        self.assertFalse(self.data_file.exists())

    def test_not_json_is_415_and_nothing_is_saved(self):
        self.write_file(THREE_ITEMS)
        for value in ("text/plain", None, "application/jsonx", "application/x-www-form-urlencoded"):
            with self.subTest(value):
                response, raw = self.post({"title": "Buy milk"}, origin=ALLOWED[0],
                                          headers={"Content-Type": value})
                self.assert_error(response, raw, 415, "not_json")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(response.getheader("Vary"), "Origin")
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_unreadable_file_is_storage_unreadable_and_never_written(self):
        for name, data in UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.post({"title": "Buy milk"}, origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])

    def assert_unwritable(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.post({"title": "Buy milk"}, origin=ALLOWED[0])
        self.assert_error(response, raw, 500, "storage_unwritable")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(response.getheader("Vary"), "Origin")
        self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def assert_no_stray_files(self):
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])

    def test_replace_failing_is_storage_unwritable_and_leaves_no_temp_file(self):
        with mock.patch.object(storage.os, "replace", side_effect=OSError(28, "No space left on device")):
            self.assert_unwritable()
        self.assert_no_stray_files()
        response, _ = self.post({"title": "Buy milk"})
        self.assertEqual(response.status, 201)

    def test_temp_file_creation_failing_is_storage_unwritable(self):
        with mock.patch.object(storage.tempfile, "mkstemp", side_effect=OSError(13, "Permission denied")):
            self.assert_unwritable()
        self.assert_no_stray_files()

    def test_fsync_failing_is_storage_unwritable_and_leaves_no_temp_file(self):
        with mock.patch.object(storage.os, "fsync", side_effect=OSError(5, "Input/output error")):
            self.assert_unwritable()
        self.assert_no_stray_files()

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write to a read-only folder")
    def test_read_only_folder_is_storage_unwritable(self):
        self.write_file(THREE_ITEMS)
        os.chmod(self._tmp.name, 0o555)
        self.addCleanup(os.chmod, self._tmp.name, 0o755)
        self.assert_unwritable()
        self.assert_no_stray_files()

    def test_one_add_at_a_time(self):
        held = []
        real_write = storage.write_items

        def write_checking_lock(path, items, *rest):
            held.append(self.server.lock.locked())
            real_write(path, items, *rest)

        with mock.patch.object(storage, "write_items", side_effect=write_checking_lock):
            results = []
            threads = [threading.Thread(target=lambda n=n: results.append(self.post({"title": f"t{n}"})))
                       for n in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(held, [True] * 10)
        self.assertEqual([r.status for r, _ in results], [201] * 10)
        ids = [i["id"] for i in self.saved()["items"]]
        self.assertEqual(sorted(ids), list(range(1, 11)))
        self.assertEqual(sorted(json.loads(raw)["id"] for _, raw in results), list(range(1, 11)))

    def test_cors_on_201(self):
        response, _ = self.post({"title": "A"}, origin=ALLOWED[1])
        self.assertEqual(response.status, 201)
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[1])
        self.assertEqual(response.getheader("Vary"), "Origin")
        response, _ = self.post({"title": "B"}, origin="http://evil.example")
        self.assertEqual(response.status, 201)
        self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))


class SetDone(ServerTestCase):
    def patch(self, item_id, body, **kwargs):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        return self.request("PATCH", f"/items/{item_id}", body=body, **kwargs)

    def saved(self):
        return json.loads(self.data_file.read_bytes().decode("utf-8"))

    def test_tick_is_200_and_saved_in_the_same_order(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.patch(1, {"done": True}, origin=ALLOWED[0])
        self.assertEqual(response.status, 200)
        self.assert_json(response)
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(json.loads(raw), {"id": 1, "title": "Call the bank", "done": True})
        expected = json.loads(THREE_ITEMS)
        expected["items"][0]["done"] = True
        expected["next_id"] = 4
        self.assertEqual(self.saved(), expected)

    def test_untick(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.patch(2, {"done": False})
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), {"id": 2, "title": "Buy milk", "done": False})
        self.assertFalse(self.saved()["items"][1]["done"])

    def test_same_state_succeeds_and_changes_nothing(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.patch(2, {"done": True})
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), {"id": 2, "title": "Buy milk", "done": True})
        self.assertEqual(self.saved(), {**json.loads(THREE_ITEMS), "next_id": 4})

    def test_other_keys_kept_and_extra_body_keys_ignored(self):
        self.write_file(TWO_ITEMS_1_3)
        response, raw = self.patch(1, {"done": True, "title": "x", "id": 9})
        self.assertEqual(json.loads(raw), {"id": 1, "title": "Call the bank", "done": True, "note": "kept"})
        self.assertEqual(self.saved()["items"][1], {"id": 3, "title": "Book dentist", "done": True})

    def test_title_is_kept_exactly(self):
        title = "  <b>Oat  milk </b>"
        self.write_file(json.dumps({"items": [{"id": 1, "title": title, "done": False}]}).encode("utf-8"))
        _, raw = self.patch(1, {"done": True})
        self.assertEqual(json.loads(raw)["title"], title)
        self.assertEqual(self.saved()["items"][0]["title"], title)

    def test_restart_lists_the_done_state_in_order(self):
        self.write_file(THREE_ITEMS)
        self.patch(1, {"done": True})
        self.patch(2, {"done": False})
        port = start_server(self, self.data_file)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/items")
        self.assertEqual(json.loads(conn.getresponse().read()), {"items": [
            {"id": 1, "title": "Call the bank", "done": True},
            {"id": 2, "title": "Buy milk", "done": False},
            {"id": 3, "title": "Book dentist", "done": False},
        ]})
        conn.close()

    def test_not_found(self):
        self.write_file(THREE_ITEMS)
        for item_id in ("99", "abc", "-1", "1.5", "0", "", "1%2F", "%D9%A1", "9" * 5000):
            with self.subTest(item_id):
                response, raw = self.patch(item_id, {"done": True}, origin=ALLOWED[0])
                self.assert_error(response, raw, 404, "not_found")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_bad_body(self):
        bodies = [b'{"done": "yes"}', b"{}", b"[]", b'{"done": 1}', b'{"done": null}', b"not json",
                  b'{"done": \xff}', b"", b"[" * 30000 + b"]" * 30000]
        self.write_file(THREE_ITEMS)
        for body in bodies:
            with self.subTest(body[:20]):
                response, raw = self.patch(1, body)
                self.assert_error(response, raw, 400, "bad_request")
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_not_json(self):
        self.write_file(THREE_ITEMS)
        for value in ("text/plain", None):
            with self.subTest(value):
                response, raw = self.patch(1, {"done": True}, headers={"Content-Type": value})
                self.assert_error(response, raw, 415, "not_json")
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_unreadable_file_is_never_written(self):
        for name, data in UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.patch(1, {"done": True})
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])

    def test_unwritable_leaves_file_and_no_temp(self):
        patches = [mock.patch.object(storage.os, "replace", side_effect=OSError(28, "No space")),
                   mock.patch.object(storage.tempfile, "mkstemp", side_effect=OSError(13, "Denied"))]
        for p in patches:
            with self.subTest(p.attribute):
                self.write_file(THREE_ITEMS)
                with p:
                    response, raw = self.patch(1, {"done": True}, origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unwritable")
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)
                self.assertEqual(os.listdir(self._tmp.name), ["items.json"])
        response, _ = self.patch(1, {"done": True})
        self.assertEqual(response.status, 200)

    def test_concurrent_changes_are_all_saved_under_the_lock(self):
        self.write_file(THREE_ITEMS)
        held = []
        real_write = storage.write_items

        def write_checking_lock(path, items, *rest):
            held.append(self.server.lock.locked())
            real_write(path, items, *rest)

        with mock.patch.object(storage, "write_items", side_effect=write_checking_lock):
            results = []
            threads = [threading.Thread(target=lambda n=n: results.append(self.patch(n, {"done": n != 2})))
                       for n in (1, 2, 3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(held, [True] * 3)
        self.assertEqual([r.status for r, _ in results], [200] * 3)
        self.assertEqual([i["done"] for i in self.saved()["items"]], [True, False, True])

    def test_add_then_tick(self):
        _, raw = self.request("POST", "/items", body=b'{"title": "A"}')
        self.patch(json.loads(raw)["id"], {"done": True})
        self.assertEqual(self.saved(), {"items": [{"id": 1, "title": "A", "done": True}], "next_id": 2})


BAD_COUNTERS = {
    "zero": b"0",
    "negative": b"-1",
    "a float": b"1.5",
    "a whole float": b"4.0",
    "a string": b'"3"',
    "a bool": b"true",
    "null": b"null",
}


def with_counter(raw_value):
    return (b'{"items": [{"id": 1, "title": "Call the bank", "done": false}], "next_id": '
            + raw_value + b"}")


class DeleteItem(ServerTestCase):
    def delete(self, item_id, **kwargs):
        return self.request("DELETE", f"/items/{item_id}", **kwargs)

    def saved(self):
        return json.loads(self.data_file.read_bytes().decode("utf-8"))

    def listed(self, port=None):
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        try:
            conn.request("GET", "/items")
            return json.loads(conn.getresponse().read())
        finally:
            conn.close()

    def test_E01_REQ_02_delete_is_204_empty_and_others_unchanged_also_after_a_restart(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.delete(2, origin=ALLOWED[0])
        self.assertEqual(response.status, 204)
        self.assertEqual(raw, b"")
        self.assertEqual(response.getheader("Content-Length"), "0")
        self.assertIsNone(response.getheader("Content-Type"))
        expected = {"items": [
            {"id": 1, "title": "Call the bank", "done": False},
            {"id": 3, "title": "Book dentist", "done": False},
        ]}
        self.assertEqual(self.listed(), expected)
        self.assertEqual(self.listed(start_server(self, self.data_file)), expected)
        self.assertEqual(self.saved(), {**expected, "next_id": 4})

    def test_INV_1_other_keys_are_kept(self):
        self.write_file(TWO_ITEMS_1_3)
        response, _ = self.delete(3)
        self.assertEqual(response.status, 204)
        self.assertEqual(self.saved()["items"],
                         [{"id": 1, "title": "Call the bank", "done": False, "note": "kept"}])

    def test_a_body_is_ignored(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.delete(1, body=b"not json", headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status, 204)
        self.assertEqual([i["id"] for i in self.saved()["items"]], [2, 3])

    def test_query_string_is_ignored(self):
        self.write_file(THREE_ITEMS)
        response, _ = self.request("DELETE", "/items/1?x=1")
        self.assertEqual(response.status, 204)

    def test_E01_REQ_02_the_old_delete_path_is_not_found_and_changes_nothing(self):
        self.write_file(THREE_ITEMS)
        for path in ("/item/1", "/item/99"):
            with self.subTest(path):
                response, raw = self.request("DELETE", path, origin=ALLOWED[0])
                self.assert_error(response, raw, 404, "not_found")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)
        response, raw = self.request("OPTIONS", "/item/1", origin=ALLOWED[0])
        self.assert_error(response, raw, 404, "not_found")

    def test_AD_6_no_counter_delete_newest_then_add_gets_a_new_id(self):
        self.write_file(THREE_ITEMS)
        response, _ = self.delete(3)
        self.assertEqual(response.status, 204)
        self.assertEqual(self.saved()["next_id"], 4)
        response, raw = self.request("POST", "/items", body=b'{"title": "Buy eggs"}')
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(raw)["id"], 4)
        self.assertEqual(self.saved()["next_id"], 5)

    def test_AD_6_delete_everything_then_add_does_not_restart_at_1(self):
        self.write_file(THREE_ITEMS)
        for item_id in (1, 2, 3):
            self.delete(item_id)
        self.assertEqual(self.saved(), {"items": [], "next_id": 4})
        _, raw = self.request("POST", "/items", body=b'{"title": "A"}')
        self.assertEqual(json.loads(raw)["id"], 4)

    def test_AD_6_counter_ahead_of_ids_is_used(self):
        self.write_file(with_counter(b"10"))
        _, raw = self.request("POST", "/items", body=b'{"title": "A"}')
        self.assertEqual(json.loads(raw)["id"], 10)
        self.assertEqual(self.saved()["next_id"], 11)

    def test_AD_6_counter_behind_ids_is_raised(self):
        self.write_file(b'{"items": [{"id": 5, "title": "A", "done": false}], "next_id": 2}')
        _, raw = self.request("POST", "/items", body=b'{"title": "B"}')
        self.assertEqual(json.loads(raw)["id"], 6)
        self.assertEqual(self.saved()["next_id"], 7)

    def test_AD_6_a_tick_keeps_the_counter(self):
        self.write_file(with_counter(b"10"))
        self.request("PATCH", "/items/1", body=b'{"done": true}')
        self.assertEqual(self.saved()["next_id"], 10)

    def test_GET_answer_has_no_counter(self):
        self.write_file(with_counter(b"10"))
        _, raw = self.request("GET", "/items")
        self.assertEqual(list(json.loads(raw)), ["items"])

    def test_bad_counter_is_storage_unreadable_and_file_unchanged(self):
        for name, value in BAD_COUNTERS.items():
            data = with_counter(value)
            for method, path, body in [("GET", "/items", None), ("DELETE", "/items/1", None),
                                       ("POST", "/items", b'{"title": "A"}'),
                                       ("PATCH", "/items/1", b'{"done": true}')]:
                with self.subTest(name=name, method=method):
                    self.write_file(data)
                    response, raw = self.request(method, path, origin=ALLOWED[0], body=body)
                    self.assert_error(response, raw, 500, "storage_unreadable")
                    self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                    self.assertEqual(self.data_file.read_bytes(), data)

    def test_E01_REQ_03_unreadable_file_is_storage_unreadable_and_never_written(self):
        for name, data in UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.delete(1, origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(response.getheader("Vary"), "Origin")
                self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])

    def test_E01_REQ_03_unwritable_leaves_file_and_no_temp(self):
        patches = [mock.patch.object(storage.os, "replace", side_effect=OSError(28, "No space")),
                   mock.patch.object(storage.tempfile, "mkstemp", side_effect=OSError(13, "Denied"))]
        for p in patches:
            with self.subTest(p.attribute):
                self.write_file(THREE_ITEMS)
                with p:
                    response, raw = self.delete(2, origin=ALLOWED[1])
                self.assert_error(response, raw, 500, "storage_unwritable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[1])
                self.assertEqual(response.getheader("Vary"), "Origin")
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)
                self.assertEqual(os.listdir(self._tmp.name), ["items.json"])
        response, _ = self.delete(2)
        self.assertEqual(response.status, 204)

    def test_E01_REQ_04_unknown_or_bad_id_is_not_found_with_cors(self):
        self.write_file(THREE_ITEMS)
        for item_id in ("9", "abc", "1" * 19, "0", "-1", "1.5", ""):
            with self.subTest(item_id):
                response, raw = self.delete(item_id, origin=ALLOWED[0])
                self.assert_error(response, raw, 404, "not_found")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(response.getheader("Vary"), "Origin")
                self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_E01_REQ_04_deleting_twice_is_404_the_second_time(self):
        self.write_file(THREE_ITEMS)
        self.assertEqual(self.delete(2)[0].status, 204)
        response, raw = self.delete(2)
        self.assert_error(response, raw, 404, "not_found")

    def test_missing_file_is_not_found_and_not_created(self):
        response, raw = self.delete(1)
        self.assert_error(response, raw, 404, "not_found")
        self.assertFalse(self.data_file.exists())

    def test_E01_REQ_04_cors_on_every_delete_answer(self):
        def answers():
            self.write_file(THREE_ITEMS)
            yield "204", 204, lambda origin: self.delete(1, origin=origin)
            yield "404", 404, lambda origin: self.delete(9, origin=origin)
            self.write_file(b"not json")
            yield "500", 500, lambda origin: self.delete(1, origin=origin)

        for origin in ALLOWED + ("http://evil.example", None, "http://localhost:8000"):
            for name, status, send in answers():
                with self.subTest(answer=name, origin=origin):
                    response, _ = send(origin)
                    self.assertEqual(response.status, status)
                    expected = origin if origin in ALLOWED else None
                    self.assertEqual(response.getheader("Access-Control-Allow-Origin"), expected)
                    self.assertEqual(response.getheader("Vary"), "Origin")

    def test_internal_failure_is_500_internal_with_cors(self):
        self.write_file(THREE_ITEMS)
        with mock.patch.object(storage, "read_store", side_effect=RuntimeError("boom")):
            response, raw = self.delete(1, origin=ALLOWED[0])
        self.assert_error(response, raw, 500, "internal")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(self.data_file.read_bytes(), THREE_ITEMS)

    def test_deletes_are_saved_under_the_lock(self):
        self.write_file(THREE_ITEMS)
        held = []
        real_write = storage.write_items

        def write_checking_lock(path, items, *rest):
            held.append(self.server.lock.locked())
            real_write(path, items, *rest)

        with mock.patch.object(storage, "write_items", side_effect=write_checking_lock):
            results = []
            threads = [threading.Thread(target=lambda n=n: results.append(self.delete(n))) for n in (1, 2, 3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(held, [True] * 3)
        self.assertEqual([r.status for r, _ in results], [204] * 3)
        self.assertEqual(self.saved(), {"items": [], "next_id": 4})


class ReadStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "items.json"

    def test_missing_file_is_empty_with_counter_1(self):
        self.assertEqual(storage.read_store(self.path), ([], 1))

    def test_old_file_without_counter_reads(self):
        self.path.write_bytes(THREE_ITEMS)
        items, next_id = storage.read_store(self.path)
        self.assertEqual([i["id"] for i in items], [1, 2, 3])
        self.assertEqual(next_id, 4)
        self.assertEqual(storage.read_items(self.path), items)

    def test_empty_list_without_counter_is_1(self):
        self.path.write_bytes(b'{"items": []}')
        self.assertEqual(storage.read_store(self.path), ([], 1))

    def test_counter_is_the_larger_of_saved_and_highest_id_plus_1(self):
        for counter, expected in ((10, 10), (2, 4), (4, 4), (1, 4)):
            with self.subTest(counter):
                self.path.write_bytes(THREE_ITEMS[:-2] + b', "next_id": ' + str(counter).encode() + b"}\n")
                self.assertEqual(storage.read_store(self.path)[1], expected)

    def test_bad_counter_is_unreadable(self):
        for name, value in BAD_COUNTERS.items():
            with self.subTest(name):
                self.path.write_bytes(with_counter(value))
                with self.assertRaises(storage.StorageUnreadable):
                    storage.read_store(self.path)
                with self.assertRaises(storage.StorageUnreadable):
                    storage.read_items(self.path)

    def test_write_saves_the_counter(self):
        storage.write_items(self.path, [{"id": 2, "title": "A", "done": False}], 7)
        self.assertEqual(json.loads(self.path.read_bytes()),
                         {"items": [{"id": 2, "title": "A", "done": False}], "next_id": 7})
        storage.write_items(self.path, [{"id": 2, "title": "A", "done": False}])
        self.assertEqual(json.loads(self.path.read_bytes())["next_id"], 3)
        storage.write_items(self.path, [])
        self.assertEqual(json.loads(self.path.read_bytes())["next_id"], 1)


class ItemPreflight(ServerTestCase):
    def test_preflight(self):
        for origin in ALLOWED + ("http://evil.example", None):
            with self.subTest(origin=origin):
                response, raw = self.request("OPTIONS", "/items/1", origin=origin)
                self.assertEqual(response.status, 204)
                self.assertEqual(raw, b"")
                self.assertEqual(response.getheader("Access-Control-Allow-Methods"), "GET, POST, PATCH, DELETE")
                self.assertEqual(response.getheader("Access-Control-Allow-Headers"), "Content-Type")
                self.assertEqual(response.getheader("Vary"), "Origin")
                expected = origin if origin in ALLOWED else None
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), expected)
        self.assertFalse(self.data_file.exists())

    def test_bad_ids_are_not_found(self):
        for item_id in ("abc", "-1", "1.5"):
            with self.subTest(item_id):
                response, raw = self.request("OPTIONS", f"/items/{item_id}", origin=ALLOWED[0])
                self.assert_error(response, raw, 404, "not_found")


class Preflight(ServerTestCase):
    def test_preflight_is_204_with_methods_and_headers(self):
        for origin in ALLOWED + ("http://evil.example", None):
            with self.subTest(origin=origin):
                response, raw = self.request("OPTIONS", "/items", origin=origin, headers={
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type",
                })
                self.assertEqual(response.status, 204)
                self.assertEqual(raw, b"")
                self.assertEqual(response.getheader("Access-Control-Allow-Methods"), "GET, POST, PATCH")
                self.assertEqual(response.getheader("Access-Control-Allow-Headers"), "Content-Type")
                self.assertEqual(response.getheader("Vary"), "Origin")
                expected = origin if origin in ALLOWED else None
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), expected)
        self.assertFalse(self.data_file.exists())

    def test_query_string_is_ignored(self):
        response, _ = self.request("OPTIONS", "/items?x=1", origin=ALLOWED[0])
        self.assertEqual(response.status, 204)


class WriteItems(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def test_written_items_read_back_the_same(self):
        path = self.folder / "a" / "items.json"
        items = [{"id": 2, "title": " x ", "done": True, "note": "kept"}]
        storage.write_items(path, items)
        self.assertEqual(storage.read_items(path), items)
        self.assertEqual(os.listdir(path.parent), ["items.json"])

    def test_folder_that_cannot_be_made_is_unwritable(self):
        blocker = self.folder / "file"
        blocker.write_bytes(b"x")
        with self.assertRaises(storage.StorageUnwritable):
            storage.write_items(blocker / "items.json", [])
        self.assertEqual(blocker.read_bytes(), b"x")


class DataPath(unittest.TestCase):
    def test_env_var_is_honoured(self):
        with mock.patch.dict(os.environ, {"TODO_DATA_FILE": "/some/where/list.json"}):
            self.assertEqual(storage.data_path(), Path("/some/where/list.json"))

    def test_default_is_data_items_json_in_the_repo_folder(self):
        env = {k: v for k, v in os.environ.items() if k != "TODO_DATA_FILE"}
        with mock.patch.dict(os.environ, env, clear=True):
            repo = Path(storage.__file__).resolve().parent.parent
            self.assertEqual(storage.data_path(), repo / "data" / "items.json")


class StartCommand(unittest.TestCase):
    def test_main_serves_on_127_0_0_1_port_8000_from_the_data_path(self):
        from todo_api import __main__ as start

        fake = mock.Mock()
        fake.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.object(start, "make_server", return_value=fake) as make, \
                mock.patch.dict(os.environ, {"TODO_DATA_FILE": "/x/items.json"}), \
                mock.patch("builtins.print"):
            start.main()
        make.assert_called_once_with("127.0.0.1", 8000, Path("/x/items.json"))
        fake.server_close.assert_called_once_with()


class ListText(ServerTestCase):
    def test_one_line_per_item_in_list_order(self):
        self.write_file(THREE_ITEMS)
        response, raw = self.request("GET", "/items.txt", origin=ALLOWED[0])
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/plain; charset=utf-8")
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
        self.assertEqual(raw, b"[ ] Call the bank\n[x] Buy milk\n[ ] Book dentist\n")

    def test_empty_and_missing_file_give_empty_text(self):
        response, raw = self.request("GET", "/items.txt")
        self.assertEqual((response.status, raw), (200, b""))
        self.write_file(b'{"items": []}')
        response, raw = self.request("GET", "/items.txt")
        self.assertEqual((response.status, raw), (200, b""))

    def test_line_breaks_become_spaces_and_saved_titles_are_unchanged(self):
        data = json.dumps({"items": [
            {"id": 1, "title": "Buy\nmilk", "done": False},
            {"id": 2, "title": "Buy\rmilk", "done": False},
            {"id": 3, "title": "Buy\r\nmilk", "done": True},
            {"id": 4, "title": "Café ☕", "done": False},
        ]}).encode("utf-8")
        self.write_file(data)
        _, raw = self.request("GET", "/items.txt")
        self.assertEqual(raw.decode("utf-8"), "[ ] Buy milk\n[ ] Buy milk\n[x] Buy milk\n[ ] Café ☕\n")
        self.assertEqual(self.data_file.read_bytes(), data)

    def test_unreadable_file_is_an_error_and_unchanged(self):
        for name, data in UNREADABLE.items():
            with self.subTest(name):
                self.write_file(data)
                response, raw = self.request("GET", "/items.txt", origin=ALLOWED[0])
                self.assert_error(response, raw, 500, "storage_unreadable")
                self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED[0])
                self.assertEqual(self.data_file.read_bytes(), data)

    def test_1000_items_answer_in_under_a_second_and_get_items_is_unchanged(self):
        items = [{"id": i, "title": f"Item {i}", "done": i % 2 == 0} for i in range(1, 1001)]
        self.write_file(json.dumps({"items": items}).encode("utf-8"))
        start = time.monotonic()
        _, raw = self.request("GET", "/items.txt")
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(len(raw.decode("utf-8").splitlines()), 1000)
        _, body = self.request("GET", "/items")
        self.assertEqual(json.loads(body), {"items": items})


if __name__ == "__main__":
    unittest.main()
