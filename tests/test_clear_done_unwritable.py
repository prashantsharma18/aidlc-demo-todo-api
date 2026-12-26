"""E01-REQ-16 (P0, test plan P0-004): a clear whose save fails leaves the saved list unchanged.

Each way the save can fail (the file cannot take the new list's place, the temporary file cannot be made, the
data cannot be flushed to disk, the folder is read-only) must answer ``500 storage_unwritable``, leave the data
file's bytes exactly as they were, and leave no temporary file beside it.
"""

import json
import os
import unittest
from unittest import mock

from tests import test_server as base
from tests.test_clear_done import ALLOWED, CLEAR, TEN, TEN_KEPT
from todo_api import storage

# Each way a save can fail, patched where storage.write_items calls it.
SAVE_FAILURES = {
    "os.replace": lambda: mock.patch.object(storage.os, "replace", side_effect=OSError(28, "No space left on device")),
    "tempfile.mkstemp": lambda: mock.patch.object(storage.tempfile, "mkstemp", side_effect=OSError(13, "Permission denied")),
    "os.fsync": lambda: mock.patch.object(storage.os, "fsync", side_effect=OSError(5, "Input/output error")),
}


class ClearDoneUnwritable(base.ServerTestCase):
    def write_ten(self):
        data = json.dumps(TEN).encode("utf-8")
        self.write_file(data)
        return data

    def clear(self):
        return self.request("POST", CLEAR, origin=ALLOWED[0], body=b"{}")

    def listed_items(self):
        response, raw = self.request("GET", "/items")
        self.assertEqual(response.status, 200)
        return json.loads(raw.decode("utf-8"))["items"]

    def test_e01_req_16_p0_a_failed_replace_leaves_the_saved_list_unchanged(self):
        data = self.write_ten()
        with SAVE_FAILURES["os.replace"]():
            response, raw = self.clear()
        self.assert_error(response, raw, 500, "storage_unwritable")
        self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])
        self.assertEqual(self.listed_items(), TEN["items"])

    def test_e01_req_16_p0_a_failed_temp_file_leaves_the_saved_list_unchanged(self):
        data = self.write_ten()
        with SAVE_FAILURES["tempfile.mkstemp"]():
            response, raw = self.clear()
        self.assert_error(response, raw, 500, "storage_unwritable")
        self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])
        self.assertEqual(self.listed_items(), TEN["items"])

    def test_e01_req_16_p0_a_failed_fsync_leaves_the_saved_list_unchanged(self):
        data = self.write_ten()
        with SAVE_FAILURES["os.fsync"]():
            response, raw = self.clear()
        self.assert_error(response, raw, 500, "storage_unwritable")
        self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])
        self.assertEqual(self.listed_items(), TEN["items"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root can write to a read-only folder; runs as any other user")
    def test_e01_req_16_p0_a_read_only_folder_leaves_the_saved_list_unchanged(self):
        data = self.write_ten()
        os.chmod(self._tmp.name, 0o555)
        self.addCleanup(os.chmod, self._tmp.name, 0o755)
        response, raw = self.clear()
        self.assert_error(response, raw, 500, "storage_unwritable")
        self.assertEqual(self.data_file.read_bytes(), data)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])
        self.assertEqual(self.listed_items(), TEN["items"])

    def test_e01_req_16_p0_after_a_failed_save_the_next_clear_deletes_the_done_items(self):
        self.write_ten()
        for name, failure in SAVE_FAILURES.items():
            with self.subTest(name):
                with failure():
                    self.assertEqual(self.clear()[0].status, 500)
        response, raw = self.clear()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"items": TEN_KEPT})
        self.assertEqual(self.listed_items(), TEN_KEPT)
        self.assertEqual(os.listdir(self._tmp.name), ["items.json"])


if __name__ == "__main__":
    unittest.main()
