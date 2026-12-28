"""Offline test of Tieba's small test (tools/tieba_test.py, PR #16 step 6): what it writes
from what it read. Tieba itself isn't asked, and aiotieba isn't needed."""

import importlib.util
import os
import unittest

from memelearner import store
from tests import test_judge

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("tieba_test",
                                              os.path.join(HERE, "tools", "tieba_test.py"))
tieba_test = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tieba_test)


class TiebaToolTest(unittest.TestCase):
    def setUp(self):
        test_judge.JudgeTest.setUp(self)  # a memes.json of its own
        store.accept("阿一古", test_judge.AYIGU)
        store.accept("千言万语", "感谢的话说不完")

    def test_it_counts_the_learned_memes_in_what_it_read_and_writes_a_page(self):
        forums = {"抗压背锅": {
            "listed": 30, "errors": [], "search": [{"title": "阿一古是什么梗", "text": "主播的口头禅"}],
            "web": {"status": 200, "check": False, "threads": 48, "error": None},
            "threads": [{"tid": 1, "title": "今天阿一古了吗", "text": "今天阿一古了吗", "replies": 9,
                         "posts": [{"floor": 2, "text": "千言万语感谢兰子",
                                    "comments": ["阿一古", "普通的一句话"]}]},
                        {"tid": 2, "title": "没读楼层的帖子", "text": "", "replies": 1, "posts": None}]},
            "无畏契约": {"listed": 0, "threads": [], "search": [],
                     "web": {"status": None, "check": None, "threads": 0, "error": "timed out"},
                     "errors": [dict(tieba_test._error(RuntimeError("需要登录")), step="threads")]}}
        memes, counted = tieba_test._memes(forums)
        self.assertEqual({phrase: entry["lines"] for phrase, entry in memes.items()},
                         {"阿一古": 3, "千言万语": 1})
        self.assertEqual(counted, (4, 7))
        self.assertTrue(forums["无畏契约"]["errors"][0]["login"])
        page = tieba_test.markdown({"made": "2026-12-19 06:00", "aiotieba": "4.9.0",
                                    "forums": forums, "memes": memes, "counted": counted})
        self.assertIn("| 抗压背锅 | 30 | 1 | 1 | 2 | 1 | 200，48 个标题 | 没有 |", page)
        self.assertIn("没打开（timed out）", page)
        self.assertIn("threads：RuntimeError", page)
        self.assertIn("一共 7 句，4 句里有学过的梗。", page)
        self.assertIn("| 阿一古 | 3 | 今天阿一古了吗 |", page)


if __name__ == "__main__":
    unittest.main()
