import unittest

from django.test import TestCase


class TestDocumentTasks(TestCase):
    def setUp(self):
        pass

    def test_upper(self):
        self.assertEqual("foo".upper(), "FOO")


if __name__ == "__main__":
    unittest.main()
