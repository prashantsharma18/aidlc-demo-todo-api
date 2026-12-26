"""The saved items: where the file is, how it is read, and how it is saved.

The file holds ``{"items": [...], "next_id": N}`` in UTF-8 (AD-5): the items as the answer to ``GET /items``
gives them, plus the id the next added item gets (AD-6), so the id of a deleted item is never handed out again.
``next_id`` is optional when reading, so a file written before the counter existed still reads. This module is
the one place that format is checked. Saving replaces the file whole: the new list goes to a temporary file in
the same folder, which then takes the old file's place, so a failed save leaves the old file as it was.
"""

import json
import os
import tempfile
from pathlib import Path

ENV_VAR = "TODO_DATA_FILE"
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "items.json"


class StorageUnreadable(Exception):
    """The saved items cannot be read: the file cannot be opened, is not UTF-8 JSON, or is not a valid list."""


class StorageUnwritable(Exception):
    """The new list cannot be saved. The file at the path is left as it was."""


def data_path():
    """The data file: ``TODO_DATA_FILE`` when set, else ``data/items.json`` in the todo-api folder."""
    value = os.environ.get(ENV_VAR)
    if value:
        return Path(value)
    return DEFAULT_PATH


def _reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def read_items(path):
    """Return the list of items saved at ``path``; a missing file is an empty list.

    Raises StorageUnreadable when the file cannot be read or does not match ``ItemList``.
    """
    return read_store(path)[0]


def read_store(path):
    """Return ``(items, next_id)`` saved at ``path``; a missing file is ``([], 1)``.

    ``next_id`` is the id the next added item gets: ``max(saved next_id, highest id + 1)`` (AD-6). The saved
    ``next_id`` is optional; when present it must be a whole number from 1. Raises StorageUnreadable when the
    file cannot be read or does not match this format.
    """
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return [], 1
    except OSError as exc:
        raise StorageUnreadable(f"The saved items cannot be opened: {exc.strerror or exc}.") from exc

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StorageUnreadable("The saved items are not UTF-8.") from exc

    try:
        data = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise StorageUnreadable("The saved items are not valid JSON.") from exc

    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise StorageUnreadable("The saved items are not an object with an items list.")

    seen = set()
    for index, item in enumerate(data["items"]):
        if not isinstance(item, dict):
            raise StorageUnreadable(f"Item {index} is not an object.")
        item_id = item.get("id")
        if type(item_id) is not int or item_id < 1:
            raise StorageUnreadable(f"Item {index} has no id that is a whole number from 1.")
        if not isinstance(item.get("title"), str):
            raise StorageUnreadable(f"Item {index} has no title that is a string.")
        try:
            item["title"].encode("utf-8")
        except UnicodeEncodeError as exc:
            raise StorageUnreadable(f"Item {index} has a title that is not valid Unicode.") from exc
        if type(item.get("done")) is not bool:
            raise StorageUnreadable(f"Item {index} has no done that is true or false.")
        if item_id in seen:
            raise StorageUnreadable(f"The id {item_id} is repeated.")
        seen.add(item_id)

    next_id = _first_free_id(data["items"])
    if "next_id" in data:
        saved = data["next_id"]
        if type(saved) is not int or saved < 1:
            raise StorageUnreadable("The saved next_id is not a whole number from 1.")
        next_id = max(next_id, saved)

    return data["items"], next_id


def _first_free_id(items):
    return max((item["id"] for item in items), default=0) + 1


def write_items(path, items, next_id=None):
    """Save ``items`` at ``path`` as ``{"items": [...], "next_id": N}``, replacing the file whole (AD-5).

    ``next_id`` defaults to the highest id + 1 (1 for an empty list). Creates the file's folder when it is
    missing. Raises StorageUnwritable when the list cannot be saved; the old file is then unchanged and no
    temporary file is left behind.
    """
    path = Path(path)
    if next_id is None:
        next_id = _first_free_id(items)
    data = {"items": items, "next_id": next_id}
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    tmp_name = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, path)
        tmp_name = None
    except OSError as exc:
        raise StorageUnwritable(f"The items cannot be saved: {exc.strerror or exc}.") from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
