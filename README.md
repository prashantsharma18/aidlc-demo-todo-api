# todo-api

The to-do service: JSON over HTTP, Python standard library only (no packages to install).

## Start the service

In this folder:

```sh
python3 -m todo_api
```

It listens on `http://127.0.0.1:8000` until you press Ctrl-C. The calls it answers are described in the
contract, `todo-api.yaml`, in the planning repo. Today it answers `GET /items` (list the items) and
`POST /items` (add an item, with its browser preflight `OPTIONS /items`) and `PATCH /items/<id>` (tick or untick
an item: send `{"done": true}` or `{"done": false}` as `application/json`; the title is never changed; its
browser preflight is `OPTIONS /items/<id>`), `DELETE /items/<id>` (delete an item, below) and
`POST /items/clear-done` (delete every done item at once, below). An id that is not
digits only, or that no item has, is `not_found`.

`GET /items/count` answers `200 {"left": n, "done": n}`: how many items are not done and how many are done,
counted from the saved list at that moment. An empty list or no file is `{"left": 0, "done": 0}`. If the saved
items cannot be read it answers `500 storage_unreadable` as `GET /items` does and leaves the file as it is. It
carries the cross-origin headers like every answer; a plain `GET` needs no preflight.

`GET /items.txt` gives the whole list as plain text (`text/plain; charset=utf-8`), so it opens in a browser
without the page. One line per item, in list order, each ending in a line feed: `[ ] Buy milk` for an item that is
not done, `[x] Call mum` for a done one. Each line break in a title (LF, CR or CR LF) is one space in the text; the
saved title is unchanged. An empty list gives an empty text. If the saved items cannot be read it answers
`500 storage_unreadable` as JSON and leaves the file as it is. It carries the cross-origin headers like every
answer.

`DELETE /items/<id>` deletes an item. Send no body (any body is ignored). The answers:

- `204` with an empty body: the item is gone and the list without it is saved, so `GET /items` never returns it
  again, also after a restart. Every other item keeps its id, title, done state and order.
- `404 not_found`: no item has that id, or the id is not 1 to 18 digits.
- `500 storage_unreadable` or `storage_unwritable`: the saved items could not be read or saved; the file is
  unchanged.
- `500 internal`: an unexpected failure.

Every answer, errors included, carries the cross-origin headers. The preflight `OPTIONS /items/<id>` allows
`GET, POST, PATCH, DELETE`.

`POST /items/clear-done` deletes every done item at once. Send it as `application/json`; the body carries no
ids and is ignored (`{}` will do). The service decides what is done from the saved list it reads at that moment,
so an item unticked in another tab since is kept. The answers:

- `200 {"items": [...]}`: the items the service kept, in their order and with all their fields, the same as
  `GET /items` then gives. The list without the done items is saved in one save that keeps `next_id`, so a
  deleted item's id is never handed out again. With no done item (or no file) nothing is saved.
- `415 not_json`: the call was not sent as `application/json`; nothing is deleted. `GET`, `HEAD` and every other
  method on this address are `404 not_found` and delete nothing either.
- `400 bad_request`: the body has no usable `Content-Length`.
- `500 storage_unreadable` or `storage_unwritable`: the saved items could not be read or saved; the file is
  unchanged.
- `500 internal`: an unexpected failure.

Every answer carries the cross-origin headers. Its preflight `OPTIONS /items/clear-done` allows `POST` with the
`Content-Type` header; `OPTIONS /items` still allows `GET, POST, PATCH`, and `DELETE /items` is `404 not_found`.

## Saved items

- The items are kept in `data/items.json` in this folder, wherever the service is started from. Git ignores
  `data/`. A missing file is an empty list; the service creates `data/` and the file when it first saves.
- Saving replaces the file whole: the service writes the new list to a temporary file in the same folder and
  then puts it in place of the old one, one change at a time. If saving fails, the old file is unchanged and the
  service answers `storage_unwritable`.
- Set `TODO_DATA_FILE` to use another file, for example a prepared list:

  ```sh
  TODO_DATA_FILE=/path/to/list.json python3 -m todo_api
  ```

- The file holds the items as the answer to `GET /items` lists them, plus `next_id`, in UTF-8:

  ```json
  {"items": [{"id": 1, "title": "Call the bank", "done": false}], "next_id": 2}
  ```

  `next_id` is the id the next added item gets, so the id of a deleted item is never handed out again. It is
  optional when the file is read (a file without it still reads, and the next id is then the highest id + 1);
  if present, it must be a whole number from 1. Every save writes it. The answer to `GET /items` never
  includes it.

  If the file cannot be read or does not have this format, the service answers `storage_unreadable` and leaves
  the file as it is; it never saves over a file it cannot read.

## Tests

```sh
make test
```

The tests use temporary files and a free port; they never touch `data/` or port 8000.
