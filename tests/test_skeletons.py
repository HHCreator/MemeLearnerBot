"""Offline tests for finding learned memes in a line by their skeletons (skeletons.py), and
for find() and the find command, which use it.

The lines are the kind Hao's recordings have (docs/DESIGN.md, section 3.11): a meme filled
in, spaced or written several times in one line, an everyday word that is a meme, a short
meme inside a longer word.
"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import memelearner
from memelearner import cli, nicknames, skeletons, store

NICKNAMES = "Chovy = 超威, 大超, chooovy\nCanyon = 三叔\nDoran = 多兰, 兰子\n"


def use(template, who):
    return {"when": ["秀了"], "tone": "调侃", "how": "随便说说", "template": template, "who": who,
            "by": "deepseek/deepseek-flash", "of": "x", "checked": True}


MEMES = {
    "千言万语": {"variants": ["千言万语感谢ig"], "use": use("千言万语感谢XX", "战队")},
    "千言万语感谢退役": {},
    "感谢多兰": {"use": use("感谢XX", "选手")},
    "超威同意了": {"variants": ["chovy同意了", "三叔不同意", "大超同意了"], "apart": ["我不同意"],
              "use": use("XX同意了", "选手")},
    "41翻": {"variants": ["41上"], "use": use("41XX", "位置")},
    "把光借给ig": {"use": use("把光借给XX", "战队")},
    "把力量借给ig": {"skeletons": ["把XX借给YY"], "slot": "词", "fills": ["力量", "光"],
                 "slot2": "谁"},
    "wei出": {"variants": ["kanavi出"], "use": use("X出", "选手")},
    "好e": {"variants": ["好r", "好q"], "use": use("好XX", "别的")},
    "好兄弟": {"variants": ["多兰好兄弟"], "use": use("XX好兄弟", "选手")},
    "相信ig": {"variants": ["相信多兰"], "use": use("相信XX", "选手")},
    "桌子翻了": {"use": use("XX翻了", "别的")},
    "真不一样了": {"use": use("XX今年真不一样了", "选手")},  # no way of writing it fits that
    "恭喜gen": {"use": use("恭喜XX", "战队")},
    "读书": {"wordlike": True},
    "翻过这座山他们就会听到你的故事": {},
    **{phrase: {} for phrase in ("警钟长鸣", "阿一古", "下雨了", "我先翻怎么来的", "ig牛逼",
                                 "ggg", "666", "绷不住了", "不住", "yyds", "前方高能")},
}
REJECTED = {"恭喜blg": {"reason": "not a meme", "date": "2026-11-15"}}


class SkeletonTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        with open(os.path.join(self.folder, "nicknames.txt"), "w", encoding="utf-8") as f:
            f.write(NICKNAMES)
        for patcher in (
                mock.patch.object(store, "MEMES_FILE", os.path.join(self.folder, "memes.json")),
                mock.patch.object(nicknames, "NICKNAMES_FILE",
                                  os.path.join(self.folder, "nicknames.txt"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        store.save({"memes": json.loads(json.dumps(MEMES)), "rejected": dict(REJECTED)})
        data = store.load()
        self.matcher = skeletons.Matcher(data["memes"], rejected=data["rejected"])

    def found(self, line, unsure=False):
        return [(meme["phrase"], meme["how"], meme["fills"])
                for meme in self.matcher.match(line, unsure)]

    def test_a_meme_is_found_however_it_is_filled_in_spaced_or_written(self):
        self.assertEqual(self.found("千言万语，感谢兰子"), [("千言万语", "whole", ["兰子"])])
        self.assertEqual(self.found("千言萬語，感謝蘭子！"), [("千言万语", "whole", ["兰子"])])
        self.assertEqual(self.found("chooooovy这把同意了吗"), [("超威同意了", "whole", ["chovy"])])
        self.assertEqual(self.found("ＣＨＯＶＹ同意了[doge]"), [("超威同意了", "whole", ["chovy"])])
        self.assertEqual(self.found("[前方高能]"), [("前方高能", "whole", [])])  # a meme as a sticker
        self.assertEqual(self.found("超威同意吗"), [("超威同意了", "whole", ["超威"])])
        self.assertEqual(self.found("Faker 同意了"), [("超威同意了", "whole", ["faker"])])
        self.assertEqual(self.found("让我们把光借给IG吧！！"), [("把光借给ig", "pattern", ["ig"])])
        self.assertEqual(self.found("一句话里41中"), [("41翻", "pattern", ["中"])])
        self.assertEqual(self.found("下雨了啊一古"), [("下雨了", "inside", []),
                                                   ("阿一古", "inside", [])])
        # Up to two characters after a name, in its part of the line; never 不 or 没
        self.assertEqual(self.found("chovy这把，同意了"), [])
        self.assertEqual(self.found("chovy不同意了", unsure=True), [])
        self.assertEqual(self.found("超威同意的人"), [])  # 的 isn't a mood word
        # A second slot
        self.assertEqual(self.found("把力量借给blg"), [("把力量借给ig", "whole", ["力量", "blg"])])
        self.assertEqual(self.found("把钱借给我"), [])
        self.assertEqual(self.found("把钱借给我", unsure=True),
                         [("把力量借给ig", "context", ["钱", "我"])])

    def test_a_meme_said_again_and_again_is_found_once_as_the_whole_line(self):
        self.assertEqual(self.found("警钟长鸣警钟长鸣警钟长鸣"), [("警钟长鸣", "whole", [])])
        self.assertEqual(self.found("chovy同意了 chovy同意了"), [("超威同意了", "whole", ["chovy"])])
        self.assertEqual(self.found("三叔不同意，大超同意了"), [("超威同意了", "whole", ["大超"])])
        # with all that went in its slots, the ones it wasn't seen with too
        self.assertEqual(self.found("41中，41上，41教，41翻，41评"),
                         [("41翻", "whole", ["中", "上", "教", "翻", "评"])])
        self.assertEqual(self.found("桌子翻了椅子翻了水杯翻了"),
                         [("桌子翻了", "whole", ["桌子", "椅子", "水杯"])])
        # ... but not one only filled with what it doesn't take
        self.assertEqual(self.found("41教"), [])
        self.assertEqual(self.found("41教", unsure=True), [("41翻", "context", ["教"])])

    def test_the_longest_wins_where_memes_overlap(self):
        self.assertEqual(self.found("千言万语，感谢退役"), [("千言万语感谢退役", "whole", [])])
        self.assertEqual(self.found("千言万语，感谢张三"), [("千言万语", "inside", [])])
        self.assertEqual(self.found("千言万语，感谢张三", unsure=True),
                         [("千言万语", "inside", []), ("感谢多兰", "context", ["张三"])])
        self.assertEqual(self.found("这下真的绷不住了 ZYWOO YYDS，yydsx 也绷不住了"),
                         [("绷不住了", "inside", []), ("yyds", "inside", [])])
        # A meme as it is before one on a template, a fill seen before a new one
        found = self.matcher.match("把光借给ig")[0]
        self.assertEqual((found["phrase"], found["skeleton"]), ("把光借给ig", "把光借给ig"))
        self.assertEqual(self.matcher.match("这把kanavi出")[0]["skeleton"], "X出")

    def test_punctuation_comes_between_a_memes_parts_not_inside_its_words(self):
        self.assertEqual(self.found("我先翻，怎么来的"), [("我先翻怎么来的", "whole", [])])
        self.assertEqual(self.found("ig 牛逼"), [("ig牛逼", "whole", [])])
        self.assertEqual(self.found("千言 万语"), [("千言万语", "whole", [])])
        for line in ("早上好，兄弟们", "千 言万语"):
            self.assertEqual(self.found(line, unsure=True), [], line)

    def test_a_short_skeleton_must_start_or_end_a_part_of_the_line(self):
        self.assertEqual(self.found("这把wei出了"), [("wei出", "pattern", ["wei"])])
        self.assertEqual(self.found("这把TheShy出"), [("wei出", "pattern", ["theshy"])])
        # ... but a phrase as it is counts anywhere: wei出 as a nickname
        self.assertEqual(self.found("wei出爱送"), [("wei出", "inside", ["wei"])])
        self.assertEqual(self.found("好e"), [("好e", "whole", ["e"])])  # 好e is 「好XX」 with e
        self.assertEqual(self.found("好r啊"), [("好e", "whole", ["r"])])
        for line in ("theshy出装", "bin出装了", "真好w"):
            self.assertEqual(self.found(line, unsure=True), [], line)
        self.assertEqual(self.found("多兰0输出"), [])  # no word between a name and one character
        self.assertEqual(self.found("好吃"), [])
        self.assertEqual(self.found("好吃", unsure=True), [("好e", "context", ["吃"])])

    def test_an_everyday_word_is_only_sure_as_the_whole_line(self):
        self.assertEqual(self.found("所以还是要多读书"), [])
        self.assertEqual(self.found("所以还是要多读书", unsure=True), [("读书", "context", [])])
        self.assertEqual(self.found("读书！"), [("读书", "whole", [])])
        self.assertEqual(self.found("读书 读书 读书"), [("读书", "whole", [])])

    def test_a_letter_written_more_times_is_the_same_but_fewer_isnt(self):
        self.assertEqual(self.found("gggggg"), [("ggg", "whole", [])])
        self.assertEqual(self.found("6666666"), [("666", "whole", [])])
        for line in ("gg", "66", "ggggx 下一把", "TheShyggg", "411翻"):
            self.assertEqual(self.found(line, unsure=True), [], line)

    def test_a_long_meme_copied_with_a_few_characters_changed_is_copypasta(self):
        self.assertEqual(self.found("翻过这座山他们就会听到你的故事"),
                         [("翻过这座山他们就会听到你的故事", "whole", [])])
        self.assertEqual(self.found("翻过这座山，大家就会听到你的故事！"),
                         [("翻过这座山他们就会听到你的故事", "copypasta", [])])
        self.assertEqual(self.found("我说翻过这座山"), [])

    def test_ways_you_said_arent_the_meme_and_phrases_you_turned_down_arent_found(self):
        self.assertEqual(self.found("我不同意", unsure=True), [])
        self.assertEqual(self.found("我不同意了吧", unsure=True), [])
        self.assertEqual(self.found("恭喜BLG！", unsure=True), [])
        self.assertEqual(self.found("恭喜T1"), [("恭喜gen", "whole", ["t1"])])

    def test_a_memes_skeletons_and_the_names_the_bot_knows(self):
        memes = store.load()["memes"]
        found = skeletons.of("超威同意了", memes["超威同意了"])
        self.assertEqual([skeleton.written for skeleton in found],
                         ["超威同意了", "chovy同意了", "三叔不同意", "大超同意了", "XX同意了"])
        self.assertEqual(found[-1].slots[0].kind, skeletons.WHO)
        self.assertEqual(found[-1].slots[0].fills, {"超威", "chovy", "大超"})
        # 「XX出」 has one character of its own: it must end a part of the line
        found = skeletons.of("wei出", memes["wei出"])
        self.assertEqual([(s.written, s.edges, s.puts) for s in found],
                         [("wei出", (False, False), ((0, "wei"),)),
                          ("kanavi出", (False, False), ((0, "kanavi"),)),
                          ("XX出", (False, True), ())])
        # A use's template that none of its ways of writing fits isn't one of its skeletons
        self.assertEqual([s.written for s in skeletons.of("真不一样了", memes["真不一样了"])],
                         ["真不一样了"])
        # The nickname table's names, and those two memes or more put in a slot for someone
        self.assertEqual(skeletons.learned_names(memes),
                         {"chovy", "超威", "大超", "canyon", "三叔", "doran", "多兰", "兰子", "ig"})

    def test_find_gives_each_meme_with_how_it_was_found(self):
        found = memelearner.find("千言万语，感谢兰子")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["phrase"], "千言万语")
        self.assertEqual(found[0]["variants"], ["千言万语感谢ig"])
        self.assertEqual(found[0]["match"], {"how": "whole", "fills": ["兰子"],
                                             "pieces": ["千言万语感谢兰子"],
                                             "skeleton": "千言万语感谢XX"})
        self.assertEqual(memelearner.find("所以还是要多读书"), [])
        self.assertEqual([m["match"]["how"] for m in memelearner.find("所以还是要多读书",
                                                                      unsure=True)],
                         ["context"])
        # A meme learned since is found at once
        self.assertEqual(memelearner.find("新梗来了"), [])
        store.accept("新梗来了")
        self.assertEqual([m["phrase"] for m in memelearner.find("新梗来了")], ["新梗来了"])

    def run_cli(self, *args):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            cli.main(list(args))
        return printed.getvalue()

    def test_the_find_command_says_how_each_meme_was_found(self):
        printed = self.run_cli("find", "千言万语，感谢兰子 chovy这把同意了吗")
        self.assertIn("句式 (on its template): 千言万语感谢XX, XX = 兰子", printed)
        self.assertIn("句式 (on its template): XX同意了, XX = chovy", printed)
        self.assertIn("No learned memes in it. (--unsure: also the ones that may be)",
                      self.run_cli("find", "好吃"))
        self.assertIn("要看上下文", self.run_cli("find", "好吃", "--unsure"))
        found = json.loads(self.run_cli("find", "好吃", "--unsure", "--json"))
        self.assertEqual(found[0]["match"]["fills"], ["吃"])


if __name__ == "__main__":
    unittest.main()
