"""The HTTP interface of the service, as the contract todo-api.yaml describes it.

Built so far: ``GET /items``, ``POST /items``, ``PATCH /items/<id>`` (set the done state), ``DELETE /items/<id>``
(E01-REQ-01..04: 204 once the list without the item is saved, 404 ``not_found`` for an unknown id, 500
``storage_unreadable``/``storage_unwritable`` with the file unchanged), ``POST /items/clear-done`` (delete every
item done in the file at that moment, in one save that keeps ``next_id``; any body is ignored; answers ``200
{"items": [...kept]}``) and the preflights ``OPTIONS /items``, ``OPTIONS /items/<id>`` (also allows DELETE) and
``OPTIONS /items/clear-done`` (allows POST). ``GET /items/count`` answers ``200 {"left": n, "done": n}``, counted from the saved list (500
``storage_unreadable`` as ``GET /items``). ``GET /items.txt`` gives the whole list as UTF-8 plain text, one
``[ ] title`` or ``[x] title`` line per item. Every other path and method answers 404 ``not_found``.
Every response is JSON in UTF-8, except that text and the empty 204s of the preflight and the delete, and carries the
contract's cross-origin headers, including errors and unexpected failures.

The server handles one change at a time (AD-5): an add, tick, delete or clear reads the file, then saves the
whole new list, under one server-wide lock, and answers only once the list is saved. Ids are never reused (AD-6):
the file keeps a ``next_id`` counter that an add hands out and a delete leaves as it was.
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from todo_api import storage

ALLOWED_ORIGINS = frozenset({"http://localhost:8001", "http://127.0.0.1:8001"})

MAX_BODY_BYTES = 64 * 1024

_ERROR_CODES = {400: "bad_request", 404: "not_found"}


# At most 18 digits: a longer id cannot belong to an item, and stays a plain 404 (int() refuses over 4300 digits).
_ITEM_PATH = re.compile(r"/items/[0-9]{1,18}")

_CLEAR_DONE_PATH = "/items/clear-done"

_COUNT_PATH = "/items/count"


_LINE_BREAK = re.compile(r"\r\n|\r|\n")


class _BadRequest(Exception):
    """The body does not match the contract's schema; the message says how."""


class Handler(BaseHTTPRequestHandler):
    server_version = "todo-api"
    sys_version = ""

    def __getattr__(self, name):
        # http.server answers 501 for a method with no do_<METHOD>. Every method, including unknown ones,
        # goes through the router instead, so an unlisted call is 404 not_found.
        if name.startswith("do_"):
            return self._dispatch
        raise AttributeError(name)

    def _dispatch(self):
        try:
            path = urlsplit(self.path).path
            if self.command == "GET" and path == "/items":
                self._list_items()
            elif self.command == "GET" and path == _COUNT_PATH:
                self._count()
            elif self.command == "GET" and path == "/items.txt":
                self._list_text()
            elif self.command == "POST" and path == "/items":
                self._add_item()
            elif self.command == "OPTIONS" and path == "/items":
                self._preflight("GET, POST, PATCH")
            elif self.command == "POST" and path == _CLEAR_DONE_PATH:
                self._clear_done()
            elif self.command == "OPTIONS" and path == _CLEAR_DONE_PATH:
                self._preflight("POST")
            elif self.command == "PATCH" and _ITEM_PATH.fullmatch(path):
                self._set_done(int(path[len("/items/"):]))
            elif self.command == "DELETE" and _ITEM_PATH.fullmatch(path):
                self._delete_item(int(path[len("/items/"):]))
            elif self.command == "OPTIONS" and _ITEM_PATH.fullmatch(path):
                self._preflight("GET, POST, PATCH, DELETE")
            else:
                self._send_error(404, "not_found", f"There is no {self.command} {path}.")
        except Exception:  # noqa: BLE001 - any failure becomes 500 internal, and the service keeps running
            self.log_error("Unexpected failure handling %s %s", self.command, self.path)
            self._send_error(500, "internal", "Something unexpected went wrong.")

    def _list_items(self):
        try:
            items = storage.read_items(self.server.data_file)
        except storage.StorageUnreadable as exc:
            self._send_error(500, "storage_unreadable", str(exc))
            return
        self._send_json(200, {"items": items})

    def _count(self):
        try:
            items = storage.read_items(self.server.data_file)
        except storage.StorageUnreadable as exc:
            self._send_error(500, "storage_unreadable", str(exc))
            return
        done = sum(1 for item in items if item["done"] is True)
        self._send_json(200, {"left": len(items) - done, "done": done}, {"Cache-Control": "max-age=60"})

    def _list_text(self):
        # The whole list as plain text: "[ ] title" or "[x] title", one LF-ended line per item. A line break in
        # a title (LF, CR or CR LF) is one space in the text only; nothing is saved or changed.
        try:
            items = storage.read_items(self.server.data_file)
        except storage.StorageUnreadable as exc:
            self._send_error(500, "storage_unreadable", str(exc))
            return
        lines = [
            f"[{'x' if item['done'] else ' '}] {_LINE_BREAK.sub(' ', item['title'])}\n" for item in items
        ]
        payload = "".join(lines).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self._send_cors_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _add_item(self):
        try:
            raw = self._read_body()
        except _BadRequest as exc:
            bad_body = exc
        else:
            bad_body = None
        if not self._is_json():
            self._send_error(415, "not_json", "Send application/json.")
            return
        try:
            if bad_body is not None:
                raise bad_body
            title = self._parse_title(raw)
        except _BadRequest as exc:
            self._send_error(400, "bad_request", str(exc))
            return
        if title.strip() == "":
            self._send_error(400, "blank_title", "The title is blank.")
            return

        with self.server.lock:
            try:
                items, next_id = storage.read_store(self.server.data_file)
            except storage.StorageUnreadable as exc:
                self._send_error(500, "storage_unreadable", str(exc))
                return
            item = {"id": next_id, "title": title, "done": False}
            try:
                storage.write_items(self.server.data_file, items + [item], next_id + 1)
            except storage.StorageUnwritable as exc:
                self._send_error(500, "storage_unwritable", str(exc))
                return
        self._send_json(201, item)

    def _set_done(self, item_id):
        try:
            raw = self._read_body()
        except _BadRequest as exc:
            bad_body = exc
        else:
            bad_body = None
        if not self._is_json():
            self._send_error(415, "not_json", "Send application/json.")
            return
        try:
            if bad_body is not None:
                raise bad_body
            done = self._parse_done(raw)
        except _BadRequest as exc:
            self._send_error(400, "bad_request", str(exc))
            return

        with self.server.lock:
            try:
                items, next_id = storage.read_store(self.server.data_file)
            except storage.StorageUnreadable as exc:
                self._send_error(500, "storage_unreadable", str(exc))
                return
            for index, current in enumerate(items):
                if current["id"] == item_id:
                    break
            else:
                self._send_error(404, "not_found", f"There is no item {item_id}.")
                return
            item = {**current, "done": done}
            updated = items[:index] + [item] + items[index + 1:]
            try:
                storage.write_items(self.server.data_file, updated, next_id)
            except storage.StorageUnwritable as exc:
                self._send_error(500, "storage_unwritable", str(exc))
                return
        self._send_json(200, item)

    def _delete_item(self, item_id):
        # No body is read: a delete has none, and any body sent is ignored (Story contracts).
        with self.server.lock:
            try:
                items, next_id = storage.read_store(self.server.data_file)
            except storage.StorageUnreadable as exc:
                self._send_error(500, "storage_unreadable", str(exc))
                return
            kept = [item for item in items if item["id"] != item_id]
            if len(kept) == len(items):
                self._send_error(404, "not_found", f"There is no item {item_id}.")
                return
            try:
                # next_id is kept, so the deleted item's id is never handed out again (AD-6).
                storage.write_items(self.server.data_file, kept, next_id)
            except storage.StorageUnwritable as exc:
                self._send_error(500, "storage_unwritable", str(exc))
                return
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _clear_done(self):
        # The body is read only so the connection closes cleanly; it is never parsed. What is done is decided
        # from the file read under the lock, never from ids sent (INV-1).
        try:
            self._read_body()
        except _BadRequest as exc:
            bad_body = exc
        else:
            bad_body = None
        if not self._is_json():
            self._send_error(415, "not_json", "Send application/json.")
            return
        if bad_body is not None:
            self._send_error(400, "bad_request", str(bad_body))
            return

        with self.server.lock:
            try:
                items, next_id = storage.read_store(self.server.data_file)
            except storage.StorageUnreadable as exc:
                self._send_error(500, "storage_unreadable", str(exc))
                return
            kept = [item for item in items if item["done"] is not True]
            if len(kept) != len(items):
                try:
                    # next_id is kept, so no deleted item's id is ever handed out again (AD-6).
                    storage.write_items(self.server.data_file, kept, next_id)
                except storage.StorageUnwritable as exc:
                    self._send_error(500, "storage_unwritable", str(exc))
                    return
        self._send_json(200, {"items": kept})

    def _parse_done(self, raw):
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise _BadRequest("The body is not UTF-8 JSON.") from None
        if not isinstance(body, dict) or not isinstance(body.get("done"), bool):
            raise _BadRequest("Send an object with done that is true or false.")
        return body["done"]

    def _is_json(self):
        media_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        return media_type == "application/json"

    def _read_body(self):
        # The body is read even when the call will be refused for its Content-Type, so the connection closes
        # cleanly; a body with no usable length is left unread and the connection is closed.
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header)
        except (TypeError, ValueError):
            self.close_connection = True
            raise _BadRequest("Send a Content-Length that is a whole number.") from None
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            raise _BadRequest(f"The body must be from 0 to {MAX_BODY_BYTES} bytes.")
        raw = self.rfile.read(length)
        if len(raw) != length:
            self.close_connection = True
            raise _BadRequest("The body is shorter than its Content-Length.")
        return raw

    def _parse_title(self, raw):
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise _BadRequest("The body is not UTF-8 JSON.") from None
        if not isinstance(body, dict) or not isinstance(body.get("title"), str):
            raise _BadRequest("Send an object with a title that is a string.")
        try:
            body["title"].encode("utf-8")
        except UnicodeEncodeError:
            raise _BadRequest("The title is not valid Unicode.") from None
        return body["title"]

    def _preflight(self, methods):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Access-Control-Allow-Methods", methods)
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_error(self, status, code, message):
        self._send_json(status, {"error": {"code": code, "message": message}})

    def _send_json(self, status, body, extra_headers=None):
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self._send_cors_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_cors_headers(self):
        headers = getattr(self, "headers", None)
        origin = headers.get("Origin") if headers is not None else None
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")

    def send_error(self, code, message=None, explain=None):
        # Requests http.server rejects itself (a malformed request line, say) still get JSON and CORS headers.
        self.close_connection = True
        self._send_error(code, _ERROR_CODES.get(code, "internal" if code >= 500 else "bad_request"),
                         message or "The request could not be handled.")

    def log_message(self, format, *args):
        if self.server.verbose:
            super().log_message(format, *args)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, data_file, verbose=True):
        self.data_file = data_file
        self.verbose = verbose
        self.lock = threading.Lock()  # one change at a time (AD-5)
        super().__init__(address, Handler)


def make_server(host, port, data_file, verbose=True):
    """A server bound to ``host:port`` that answers from ``data_file``; call ``serve_forever()`` to run it."""
    return Server((host, port), data_file, verbose=verbose)
