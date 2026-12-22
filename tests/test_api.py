"""Offline tests for the entry point other apps use (__init__.py, store.py and cli.py).

Every test gets an empty folder for the learned memes and the cache, so the real
data/memes.json and what the bot read before are never touched.
"""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import memelearner
from memelearner import cli, store, surf

DAY = 86400


class EntryPointTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        surf_dir = os.path.join(self.folder, "surf")
        for patcher in (
                mock.patch.object(store, "MEMES_FILE", os.path.join(self.folder, "memes.json")),
                mock.patch.object(surf, "SURF_DIR", surf_dir),
                mock.patch.object(surf, "VIDEOS_FILE", os.path.join(surf_dir, "videos.json")),
                mock.patch.object(surf, "CANDIDATES_FILE",
                                  os.path.join(surf_dir, "candidates.json")),
                mock.patch.dict(os.environ, {surf.KNOWN_ENV: ""})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_candidates(self):
        """A candidates.json like a run leaves: 阿一古 seen in two games, and 下路."""
        def example(text, video):
            return {"text": text, "video": video, "kind": "danmu", "sent": "2026-10-31"}

        surf._save_json(surf.CANDIDATES_FILE, {
            "made": "2026-10-31 13:33", "days": 7, "games": {},
            "videos": {"BV1lol": {"game": "lol", "url": "https://www.bilibili.com/video/BV1lol"},
                       "BV1val": {"game": "valorant",
                                  "url": "https://www.bilibili.com/video/BV1val"}},
            "candidates": [
                {"phrase": "阿一古", "game": "lol", "status": "first look", "people": 30,
                 "videos": 3, "people_before": 0, "rise": None, "score": 77.5,
                 "examples": [example("阿一古阿一古", "BV1lol"), example("阿一古!", "BV1lol")]},
                {"phrase": "下路", "game": "lol", "status": "first look", "people": 20,
                 "videos": 4, "people_before": 0, "rise": None, "score": 60.0,
                 "examples": [example("下路崩了", "BV1lol")]},
                {"phrase": "阿一古", "game": "valorant", "status": "new", "people": 5,
                 "videos": 2, "people_before": 0, "rise": 9.0, "score": 10.0,
                 "examples": [example("阿一古来了", "BV1val"), example("又阿一古", "BV1val")]},
            ]})

    def test_an_app_gets_nothing_before_anything_is_learned(self):
        self.assertEqual(memelearner.memes(), [])
        self.assertIsNone(memelearner.lookup("绷不住了"))
        self.assertEqual(memelearner.find("这下真的绷不住了"), [])
        self.assertEqual(memelearner.candidates(), [])

    def test_accepting_a_candidate_takes_its_games_examples_and_videos(self):
        self.write_candidates()
        meme = memelearner.accept("阿一古", meaning="A-yi-gu, 主播的口头禅")
        self.assertEqual(meme["games"], ["lol", "valorant"])
        self.assertEqual(meme["examples"], ["阿一古阿一古", "阿一古!", "阿一古来了"])
        self.assertEqual(meme["sources"], ["https://www.bilibili.com/video/BV1lol",
                                           "https://www.bilibili.com/video/BV1val"])
        self.assertEqual(meme["added"], time.strftime("%Y-%m-%d"))
        self.assertEqual(memelearner.memes(), [meme])
        self.assertEqual(memelearner.memes(game="valorant"), [meme])
        self.assertEqual(memelearner.memes(game="cs2"), [])
        self.assertEqual(memelearner.lookup("阿一古"), meme)
        # Looked at: no longer a candidate, and the bot won't list it again
        self.assertEqual([c["phrase"] for c in memelearner.candidates()], ["下路"])
        self.assertIn("阿一古", surf.known_phrases())

        memelearner.reject("下路", "an everyday word")
        self.assertEqual(memelearner.candidates(), [])
        self.assertIn("下路", surf.known_phrases())
        self.assertTrue(memelearner.forget("下路"))  # undo
        self.assertEqual([c["phrase"] for c in memelearner.candidates(game="lol")], ["下路"])
        self.assertFalse(memelearner.forget("下路"))

    def test_accepting_again_updates_and_rejecting_unlearns(self):
        memelearner.accept("ＹＹＤＳ", meaning="永远的神", game="cs2")  # any case or width
        meme = memelearner.accept("yyds", english="the greatest of all time", game="lol")
        self.assertEqual((meme["phrase"], meme["meaning"], meme["english"], meme["games"]),
                         ("yyds", "永远的神", "the greatest of all time", ["cs2", "lol"]))
        memelearner.reject("yyds", "too old to be news")
        self.assertIsNone(memelearner.lookup("yyds"))
        with open(store.MEMES_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["version"], store.VERSION)
        self.assertEqual(saved["memes"], {})
        self.assertEqual(saved["rejected"]["yyds"]["reason"], "too old to be news")
        with open(store.MEMES_FILE, "rb") as f:
            self.assertNotIn(b"\r\n", f.read())  # the same lines on Windows as on GitHub
        with self.assertRaises(ValueError):
            memelearner.accept("!!!")  # nothing left of it

    def test_a_meme_written_in_more_ways_is_one_entry_found_by_any_of_them(self):
        store.accept("超威同意了", meaning="调侃 Chovy 同意输", examples=["超威同意了没"])
        store.accept("chovy同意了", meaning="同上", examples=["chovy同意了，队友没同意"],
                     note="chovy就是超威")
        store.reject("三叔不同意", "not sure")
        meme = store.accept("超威同意了", variants=["CHOVY同意了", "三叔不同意", "大超同意了"],
                            apart=["我不同意"])
        # One entry: chovy同意了's note and example come along, and 三叔不同意 is learned now
        self.assertEqual((meme["meaning"], meme["variants"], meme["examples"]),
                         ("调侃 Chovy 同意输", ["chovy同意了", "三叔不同意", "大超同意了"],
                          ["超威同意了没", "chovy同意了，队友没同意"]))
        data = store.load()
        self.assertEqual(list(data["memes"]), ["超威同意了"])
        entry = data["memes"]["超威同意了"]
        self.assertEqual(list(entry), ["meaning", "english", "games", "added", "examples",
                                       "sources", "notes", "variants", "apart"])
        self.assertEqual((entry["notes"], entry["apart"]), (["chovy就是超威"], ["我不同意"]))
        self.assertNotIn("三叔不同意", data["rejected"])
        for phrase in ["超威同意了", "Chovy同意了", "三叔不同意"]:
            self.assertEqual(memelearner.lookup(phrase)["phrase"], "超威同意了", phrase)
        self.assertEqual([m["phrase"] for m in memelearner.find("三叔不同意，大超同意了")],
                         ["超威同意了"])
        self.assertIn("大超同意了", surf.known_phrases())
        # Accepting a variant updates its meme
        store.accept("大超同意了", note="大超是chovy的外号")
        self.assertEqual(list(store.load()["memes"]), ["超威同意了"])
        # A variant turned down or forgotten is only taken out of its meme; a meme turned
        # down takes its variants along
        store.reject("大超同意了", "a name")
        self.assertEqual(memelearner.lookup("超威同意了")["variants"], ["chovy同意了", "三叔不同意"])
        self.assertTrue(store.forget("三叔不同意"))
        self.assertIsNone(memelearner.lookup("三叔不同意"))
        store.reject("超威同意了", "not a meme")
        self.assertEqual(set(store.load()["rejected"]), {"大超同意了", "超威同意了", "chovy同意了"})
        self.assertEqual(store.load()["memes"], {})

    def test_a_meme_keeps_where_it_comes_from(self):
        meme = store.accept("我们是路边", meaning="自嘲水平差",
                            source={"phrase": "我们是冠军", "how": "learned"})
        self.assertEqual(meme["source"], {"phrase": "我们是冠军", "how": "learned"})
        self.assertIsNone(store.accept("阿一古")["source"])
        entry = store.load()["memes"]["我们是路边"]
        self.assertEqual(list(entry), ["meaning", "english", "games", "added", "examples",
                                       "sources", "source"])
        # Folded into another meme, it brings its source along, unless that one has its own
        meme = store.accept("我们是路边路边", variants=["我们是路边"])
        self.assertEqual(meme["source"], {"phrase": "我们是冠军", "how": "learned"})
        meme = store.accept("我们是路边路边", source={"phrase": "我们是区", "how": "guess"})
        self.assertEqual(meme["source"], {"phrase": "我们是区", "how": "guess"})
        # ... but folded into the meme it comes from, that one doesn't come from itself
        store.accept("阿一古", meaning="아이고 的音译", variants=["阿一古啊"])
        store.accept("哎一古", meaning="同上", source={"phrase": "阿一古", "how": "guess"})
        store.accept("大喊阿一古", meaning="同上", source={"phrase": "阿一古啊", "how": "guess"})
        meme = store.accept("阿一古", variants=["哎一古", "大喊阿一古"])
        self.assertEqual((meme["source"], meme["variants"], meme["meaning"]),
                         (None, ["阿一古啊", "哎一古", "大喊阿一古"], "아이고 的音译"))

    def test_a_meme_keeps_when_it_is_the_meme_and_how_often_only_its_words(self):
        meme = store.accept("合影", meaning="一方被团灭", when="团战打完才刷是梗；赛后真的合影不是",
                            plain_share=0.5)
        self.assertEqual((meme["meme_when"], meme["plain_share"], meme["wordlike"]),
                         ("团战打完才刷是梗；赛后真的合影不是", 0.5, True))
        self.assertEqual(list(store.load()["memes"]["合影"]),
                         ["meaning", "english", "meme_when", "games", "added", "examples",
                          "sources", "plain_share"])
        # Accepted again without them, it keeps them; with them, they are replaced
        self.assertEqual(store.accept("合影", examples=["五个人合影"])["plain_share"], 0.5)
        meme = store.accept("合影", when="团灭时刷", plain_share=0.1)
        self.assertEqual((meme["meme_when"], meme["plain_share"], meme["wordlike"]),
                         ("团灭时刷", 0.1, False))
        # Folded into another meme, they come along when that one has none
        store.accept("大合影", meaning="同上")
        meme = store.accept("大合影", variants=["合影"])
        self.assertEqual((meme["meme_when"], meme["plain_share"]), ("团灭时刷", 0.1))
        # What you said wins over the judge's plain_share; without either it isn't one
        self.assertTrue(store.is_wordlike({"plain_share": store.WORDLIKE_SHARE}))
        self.assertFalse(store.is_wordlike({"plain_share": 0.9, "wordlike": False}))
        self.assertTrue(store.is_wordlike({"plain_share": 0.1, "wordlike": True}))
        self.assertFalse(store.is_wordlike({}))
        self.assertEqual((memelearner.lookup("阿一古"), store.accept("阿一古")["meme_when"]),
                         (None, ""))

    def test_a_template_learned_keeps_its_skeleton_and_what_went_in_it(self):
        store.accept("桌子翻了", variants=["椅子翻了"], skeletons=["XX翻了"], slot="词",
                     fills=["桌子", "椅子"])
        entry = store.load()["memes"]["桌子翻了"]
        self.assertEqual((entry["skeletons"], entry["slot"], entry["fills"]),
                         (["XX翻了"], "词", ["桌子", "椅子"]))
        # Learned again: what is new is added, and its slot stays as it was
        store.accept("桌子翻了", skeletons=["XX翻了", "XX又翻了"], slot="谁", fills=["水杯"])
        entry = store.load()["memes"]["桌子翻了"]
        self.assertEqual((entry["skeletons"], entry["slot"], entry["fills"]),
                         (["XX翻了", "XX又翻了"], "词", ["桌子", "椅子", "水杯"]))
        # Folded into another meme, they come along
        store.accept("掀桌", variants=["桌子翻了"])
        entry = store.load()["memes"]["掀桌"]
        self.assertEqual((entry["skeletons"], entry["slot"], entry["fills"]),
                         (["XX翻了", "XX又翻了"], "词", ["桌子", "椅子", "水杯"]))
        self.assertEqual([m["phrase"] for m in memelearner.find("水杯又翻了")], ["掀桌"])
        # Without a skeleton, none of them
        store.accept("阿一古")
        self.assertNotIn("slot", store.load()["memes"]["阿一古"])

    def test_find_prefers_longer_memes_and_whole_words(self):
        for phrase in ["绷不住了", "不住", "yyds", "下饭"]:
            memelearner.accept(phrase)
        found = memelearner.find("这下真的绷不住了 ZYWOO YYDS，yydsx 也绷不住了")
        self.assertEqual([meme["phrase"] for meme in found], ["绷不住了", "yyds"])
        self.assertEqual([meme["phrase"] for meme in memelearner.find("太下饭了")], ["下饭"])

    def test_a_broken_memes_file_is_an_error_and_is_never_saved_over(self):
        with open(store.MEMES_FILE, "w", encoding="utf-8") as f:
            f.write('{"memes": {"绷不住了": {}')
        with self.assertRaises(ValueError):
            memelearner.memes()
        with self.assertRaises(ValueError):
            memelearner.accept("下饭")
        with open(store.MEMES_FILE, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"memes": {"绷不住了": {}')

    def write_messages(self):
        """What a run read: 4 people writing 绷不住了 under two LoL videos yesterday."""
        now = time.time()
        videos = {}
        for n, bvid in enumerate(["BV1aaaaaaaaa", "BV1bbbbbbbbb"]):
            videos[bvid] = {"game": "lol", "title": "英雄联盟", "pubdate": int(now - DAY)}
            lines = [{"id": f"d{n}{i}", "kind": "danmu", "who": f"p{n}{i}", "text": "绷不住了",
                      "sent": int(now - DAY)} for i in range(2)]
            os.makedirs(os.path.dirname(surf.messages_path(bvid)), exist_ok=True)
            with open(surf.messages_path(bvid), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
        surf._save_json(surf.VIDEOS_FILE, videos)

    def test_learning_without_fetching_finds_phrases_in_what_was_read(self):
        self.write_messages()
        found = memelearner.learn(games=["LoL"], fetch=False, quiet=True)
        self.assertEqual([(c["phrase"], c["status"]) for c in found], [("绷不住了", "first look")])
        self.assertEqual(memelearner.candidates(), found)  # saved for later
        self.assertEqual(memelearner.learn(["lol"], fetch=False, known=["绷不住了"], quiet=True),
                         [])
        with self.assertRaises(ValueError):
            memelearner.learn(games=["fortnite"], fetch=False, quiet=True)

    def run_cli(self, *args):
        """(exit code, what was printed) for py -m memelearner args."""
        printed = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(printed):
            try:
                cli.main(list(args))
            except SystemExit as stop:
                code = stop.code
        return code, printed.getvalue()

    def test_the_command_line_shows_templates_with_their_fills_and_copypasta(self):
        LONG = "每一把都当最后一把，然后就也不要怕输，冲就完了，兄弟们我们一起加油"
        example = {"text": "我们是冠军！", "video": "BV1lol", "kind": "danmu", "sent": "2026-12-14"}
        surf._save_json(surf.CANDIDATES_FILE, {"candidates": [
            {"phrase": "我们是XX", "kind": "template", "game": "lol", "status": "new",
             "people": 21, "alone": 1.0, "videos": 4, "rise": None, "score": 63.0,
             "fills": [{"fill": fill, "phrase": f"我们是{fill}", "people": people,
                        "known": False} for fill, people in
                       (("冠军", 9), ("区", 6), ("路边", 6), ("马桶", 3), ("大区", 2))],
             "variants": [], "pattern": "我们是XX", "names": [], "examples": [example]},
            {"phrase": LONG, "kind": "copypasta", "game": "lol", "status": "new", "people": 7,
             "alone": None, "videos": 2, "rise": None, "score": 14.0,
             "variants": [{"phrase": LONG[:-1], "people": 2}], "pattern": LONG, "names": [],
             "examples": [example]}]})
        code, printed = self.run_cli("candidates")
        self.assertEqual(code, 0)
        template, copypasta = printed.splitlines()
        self.assertIn("template 我们是XX  (21 people, 100% on its own, 4 videos, fills 冠军 9, "
                      "区 6, 路边 6, 马桶 3 ...)", template)
        self.assertIn(f"copypasta {LONG[:30]}...  (7 people, 2 videos, 2 versions)", copypasta)

    def test_the_command_line_learns_and_prints_json_for_other_programs(self):
        self.write_messages()
        code, printed = self.run_cli("learn", "--no-fetch", "--games", "lol")
        self.assertEqual(code, 0)
        self.assertIn("绷不住了", printed)
        self.assertEqual(json.loads(self.run_cli("candidates", "--json")[1])[0]["phrase"],
                         "绷不住了")

        self.run_cli("accept", "绷不住了", "--meaning", "笑得忍不住了")
        code, printed = self.run_cli("memes", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(printed), memelearner.memes())
        self.assertEqual(json.loads(printed)[0]["meaning"], "笑得忍不住了")
        code, printed = self.run_cli("find", "这下真的绷不住了", "--json")
        self.assertEqual([meme["phrase"] for meme in json.loads(printed)], ["绷不住了"])
        self.assertEqual(self.run_cli("lookup", "绷不住了")[0], 0)
        code, printed = self.run_cli("lookup", "下饭", "--json")
        self.assertEqual((code, json.loads(printed)), (1, None))  # not learned: exit code 1

        self.run_cli("reject", "绷不住了", "--reason", "test")
        self.assertEqual(json.loads(self.run_cli("memes", "--json")[1]), [])


if __name__ == "__main__":
    unittest.main()
