"""Pure Python tests for i18n keys and translation table integrity."""

import unittest

from src.core.i18n import tr
from src.core.locales import TRANSLATIONS
from tests._helpers import use_language


class TestI18n(unittest.TestCase):
    def test_zh_cn_table_non_empty_and_strings(self):
        table = TRANSLATIONS.get("zh_CN")
        self.assertIsInstance(table, dict)
        self.assertGreater(len(table), 100)
        for key, val in table.items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(val, str)
            self.assertTrue(key, "Empty translation key found")
            self.assertTrue(val, f"Empty translation value for key {key!r}")

    def test_ask_user_and_pause_strings_localized(self):
        pause_key = "Paused for your input — answer the question card above and the task will continue."
        with use_language("en"):
            self.assertEqual(tr("Submitted"), "Submitted")
            self.assertEqual(tr("Your answer: {answer}").format(answer="Rice"), "Your answer: Rice")
            self.assertEqual(tr(pause_key), pause_key)

        with use_language("zh_CN"):
            self.assertEqual(tr("Submitted"), "已提交")
            self.assertEqual(tr("Your answer: {answer}").format(answer="水稻"), "你的回答：水稻")
            zh_pause = tr(pause_key)
            self.assertNotEqual(zh_pause, pause_key)
            self.assertIn("已暂停", zh_pause)


if __name__ == "__main__":
    unittest.main()
