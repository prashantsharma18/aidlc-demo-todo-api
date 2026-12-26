import unittest

import todo_api


class Smoke(unittest.TestCase):
    def test_the_package_imports(self):
        self.assertEqual(todo_api.__version__, "0.1.0")


if __name__ == "__main__":
    unittest.main()
