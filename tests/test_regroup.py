"""Offline tests for putting the old memes together (regroup.py) and its page.

A fake model answers in the shape a real one does, so these check what the bot proposes
from memes.json, what the model is shown and what is kept of its answers, and what 完成
writes in memes.json. Whether a real model proposes well is only shown by a real run.
"""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from memelearner import cli, judging, regroup, skeletons, store, surf

from .test_surf import use_table


def use(template, who):
    return {"when": ["打得烂"], "tone": "骂", "how": "…", "template": template, "who": who,
            "by": "", "of": "", "checked": True}


MEMES = {
    "wei出": {"meaning": "「X出」梗：骂选手打得烂。", "examples": ["wei出", "wei出!!", "wei出了"],
             "use": use("XX出", "选手")},
    "兰出": {"meaning": "骂多兰打得烂。", "examples": ["兰出"], "use": use("XX出", "选手")},
    "千言万语": {"meaning": "接一句反讽的感谢。", "variants": ["千言万语感谢ig"],
              "examples": ["千言万语", "千言万语感谢ig"], "use": use("千言万语感谢XX", "战队")},
    "千言万语感谢多兰": {"meaning": "套用「千言万语感谢现役」的句式，感谢多兰。",
                  "examples": ["千言万语感谢多兰"], "use": use("千言万语感谢XX", "选手")},
    "千言万语感谢现役": {"meaning": "对仍在役的选手表达感谢。", "examples": ["千言万语，感谢现役"]},
    "千言万语赶紧退役": {"meaning": "催选手退役。", "examples": ["千言万语赶紧退役"],
                  "source": {"phrase": "千言万语感谢现役", "how": "learned"}},
    "我们是冠军": {"meaning": "庆祝夺冠。", "examples": ["我们是冠军"]},
    "我们是路边": {"meaning": "自嘲，是「我们是冠军」的谐音反串。", "examples": ["我们是路边"]},
    "神bin": {"meaning": "夸 Bin 像神。", "examples": ["神bin"]},
    "神bin天降": {"meaning": "Bin 像神一样降临。", "examples": ["神bin天降"]},
    "恭喜gen": {"meaning": "提前开香槟的反讽。", "examples": ["恭喜gen"], "use": use("恭喜XX", "战队")},
    "阿一古": {"meaning": "哎呀。", "examples": ["阿一古"]},
    "读书": {"meaning": "嘲讽选手不动脑子。", "examples": ["多读书"]},
}
REJECTED = ["恭喜blg", "恭喜t1", "ig加油", "blg加油", "t1加油", "下路", "加油ig"]
NAMES = "Doran = 多兰, 兰\nBin = 斌\n"


def head_of(found, phrase):
    return next(group for group in found["groups"] if phrase in group["members"])


class FakeModel:
    """Stands in for judging._ask: answers a question about a group with groups[its head] (a
    list: the next answer each time it is asked, the last one again when they run out), and
    the question about everyday words with words; keeps what it was asked."""

    def __init__(self, groups, words):
        self.groups, self.words = groups, words
        self.asked = []  # (what, question)

    def __call__(self, messages, model):
        question = json.loads(messages[1]["content"])
        if messages[0]["content"] == regroup.WORDS:
            self.asked.append(("words", question))
            return json.dumps({"words": self.words}, ensure_ascii=False)
        assert messages[0]["content"] == regroup.GROUPS
        head = question["memes"][0]["phrase"]
        self.asked.append((head, question))
        given = self.groups[head]
        n = sum(1 for what, _ in self.asked if what == head)
        return given[min(n, len(given)) - 1]


class RegroupTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        use_table(self, self.folder, NAMES)
        self.model = FakeModel({
            "千言万语": [json.dumps({"groups": [
                {"phrases": ["千言万语", "千言万语感谢多兰", "千言万语，感谢现役"], "relation": "same",
                 "why": "都是反讽的感谢"},
                {"phrases": ["千言万语赶紧退役", "不是这一组的"], "relation": "branch",
                 "why": "催退役，意思变了"}]}, ensure_ascii=False)],
            "我们是冠军": ["not json", json.dumps({"groups": [
                {"phrases": ["我们是冠军"], "relation": "branch"},  # the head's: same
                {"phrases": ["我们是路边", "我们是冠军"], "relation": "branch", "why": "自嘲"}]},
                ensure_ascii=False)],
            "wei出": ["{}"],  # never an answer: the bot proposes itself
            "神bin": [json.dumps({"groups": [{"phrases": ["神bin"], "relation": "same"},
                                            {"phrases": ["神bin天降"], "relation": "unrelated"}]})],
        }, ["读书", "我们是冠军", "没学过的词"])
        for patcher in (
                mock.patch.object(store, "MEMES_FILE", os.path.join(self.folder, "memes.json")),
                mock.patch.object(surf, "SURF_DIR", os.path.join(self.folder, "surf")),
                mock.patch.object(judging, "_ask", self.model),
                mock.patch.object(judging, "MODEL", "qwen3:14b"),
                mock.patch.object(judging, "_get_json",
                                  lambda path: {"models": [{"name": "qwen3:14b"}]}),
                mock.patch.object(judging, "_execution_state", lambda flags: None),
                mock.patch.object(judging, "RETRY_WAIT", 0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        data = {"memes": {phrase: dict(entry, games=["lol"], added="2026-11-01", english="",
                                       sources=[])
                          for phrase, entry in MEMES.items()},
                "rejected": {phrase: {"reason": "not a meme", "date": "2026-11-15"}
                             for phrase in REJECTED}}
        store.save(data)

    def quietly(self, function, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            result = function(*args, **kwargs)
        self.printed = printed.getvalue()
        return result

    def test_the_bot_finds_what_may_go_together_and_why(self):
        found = regroup.propose()
        groups = {group["head"]: group["members"] for group in found["groups"]}
        self.assertEqual(groups, {
            "千言万语": ["千言万语", "千言万语感谢现役", "千言万语感谢多兰", "千言万语赶紧退役"],
            "wei出": ["wei出", "兰出"], "我们是冠军": ["我们是冠军", "我们是路边"],
            "神bin": ["神bin", "神bin天降"]})
        reasons = {(reason, a, b) for reason, a, b, _ in head_of(found, "千言万语")["pairs"]}
        self.assertLessEqual({("template", "千言万语", "千言万语感谢多兰"),
                              ("fits", "千言万语", "千言万语感谢多兰"),  # 千言万语感谢ig on it
                              ("fills", "千言万语", "千言万语感谢现役"),  # 现役 isn't a name
                              ("source", "千言万语感谢现役", "千言万语赶紧退役"),
                              ("from", "千言万语感谢现役", "千言万语感谢多兰"),  # 套用「...」
                              ("longer", "千言万语", "千言万语赶紧退役")}, reasons)
        self.assertEqual([reason for reason, *_ in head_of(found, "我们是冠军")["pairs"]],
                         ["from", "twist"])
        self.assertEqual(found["templates"], [
            {"phrase": "恭喜gen", "template": "恭喜XX", "phrases": ["恭喜blg", "恭喜t1"]}])
        self.assertEqual(found["patterns"], [
            {"pattern": "XX加油", "phrases": ["blg加油", "ig加油", "t1加油"]}])  # 加油XX: 1
        self.assertEqual(found["words"], sorted(MEMES))

        rows = regroup.rows(found)
        proposed = {row["phrase"]: row["proposal"] for row in rows if row["kind"] == "group"}
        self.assertEqual(proposed, {  # the bot's own, from the reasons
            "千言万语": "", "千言万语感谢多兰": "merge:千言万语", "千言万语感谢现役": "merge:千言万语",
            "千言万语赶紧退役": "branch", "wei出": "", "兰出": "merge:wei出",
            "我们是冠军": "", "我们是路边": "", "神bin": "", "神bin天降": "branch"})
        row = next(row for row in rows if row["phrase"] == "千言万语赶紧退役")
        self.assertEqual(row["id"], "group:千言万语:千言万语赶紧退役")
        self.assertEqual(row["choices"], [
            ["merge:千言万语", "并进 千言万语"], ["merge:千言万语感谢现役", "并进 千言万语感谢现役"],
            ["merge:千言万语感谢多兰", "并进 千言万语感谢多兰"],
            ["branch", "分支：千言万语 一族的另一个梗"], ["apart", "不相干"]])
        self.assertEqual(row["why"], [  # with the head first
            "「千言万语赶紧退役」是「千言万语」后面再加几个字",
            "学「千言万语赶紧退役」的时候记下它是从「千言万语感谢现役」变来的",
            "「千言万语感谢现役」和「千言万语赶紧退役」只差几个字"])
        self.assertEqual([row["kind"] for row in rows if row["kind"] != "group"],
                         ["template", "pattern"])  # no words without the model

    def test_the_model_proposes_and_its_answers_are_kept(self):
        found = regroup.propose()
        result = self.quietly(regroup.ask, found)
        self.assertEqual((result["groups"], result["words"], result["failed"], result["model"]),
                         (3, len(MEMES), 1, "qwen3:14b"))
        asked = dict(self.model.asked)
        self.assertEqual([m["phrase"] for m in asked["千言万语"]["memes"]],
                         ["千言万语", "千言万语感谢现役", "千言万语感谢多兰", "千言万语赶紧退役"])
        self.assertEqual(asked["千言万语"]["memes"][3]["source"], "千言万语感谢现役")
        self.assertIn("「千言万语感谢多兰」套得上「千言万语」的句式「千言万语感谢XX」，XX 是 多兰",
                      asked["千言万语"]["why"])
        self.assertEqual([what for what, _ in self.model.asked].count("我们是冠军"), 2)  # again
        self.assertEqual([what for what, _ in self.model.asked].count("wei出"), regroup.TRIES)
        self.assertIn("gave no groups", self.printed)

        rows = regroup.rows(found)
        proposed = {row["phrase"]: (row["proposal"], row["by"]) for row in rows
                    if row["kind"] == "group" and row["choices"]}
        self.assertEqual(proposed, {
            "千言万语感谢多兰": ("merge:千言万语", "qwen3:14b"),
            "千言万语感谢现役": ("merge:千言万语", "qwen3:14b"),  # written 千言万语，感谢现役
            "千言万语赶紧退役": ("branch", "qwen3:14b"),
            "兰出": ("merge:wei出", ""),  # no answer: the bot's own
            "我们是路边": ("branch", "qwen3:14b"),  # its group, the head's taken out of it
            "神bin天降": ("apart", "qwen3:14b")})
        said = next(row for row in rows if row["phrase"] == "千言万语赶紧退役")["said"]
        self.assertEqual(said, "催退役，意思变了")
        words = [row for row in rows if row["kind"] == "word"]
        self.assertEqual([(row["phrase"], row["proposal"]) for row in words],
                         [("我们是冠军", "yes"), ("读书", "yes")])

        self.model.asked.clear()
        result = self.quietly(regroup.ask, found)  # asked before: only wei出, which failed
        self.assertEqual([what for what, _ in self.model.asked], ["wei出"] * regroup.TRIES)
        self.assertEqual((result["groups"], result["words"]), (0, 0))
        data = store.load()
        data["memes"]["读书"]["meaning"] = "另一个意思"
        store.save(data)
        self.model.asked.clear()
        self.quietly(regroup.ask, regroup.propose())  # a meaning changed: asked again
        self.assertEqual([q["memes"] for what, q in self.model.asked if what == "words"],
                         [[{"phrase": "读书", "meaning": "另一个意思"}]])

    def test_done_writes_your_choices_in_memes_json(self):
        found = regroup.propose()
        self.quietly(regroup.ask, found)
        rows = regroup.rows(found)
        with self.assertRaises(ValueError):
            regroup.choose(rows, "group:千言万语:千言万语", "branch")  # the head: no choice
        with self.assertRaises(ValueError):
            regroup.choose(rows, "group:wei出:兰出", "merge:阿一古")
        choices = {"group:千言万语:千言万语感谢多兰": "merge:千言万语",
                   "group:千言万语:千言万语感谢现役": "merge:千言万语感谢多兰",  # joins the head too
                   "group:千言万语:千言万语赶紧退役": "branch",
                   "group:wei出:兰出": "apart",
                   "group:我们是冠军:我们是路边": "branch",
                   "group:神bin:神bin天降": "merge:神bin",
                   "template:恭喜gen:恭喜XX": "narrow",
                   "pattern:XX加油": "all",
                   "word:读书": "yes", "word:我们是冠军": "no"}
        for row_id, value in choices.items():
            regroup.choose(rows, row_id, value)
        regroup.choose(rows, "group:神bin:神bin天降", "")  # taken back
        result = regroup.apply(rows)
        self.assertEqual(result["merged"], [
            {"into": "千言万语", "phrases": ["千言万语感谢现役", "千言万语感谢多兰"]}])
        self.assertEqual(result["branches"], [{"phrase": "千言万语赶紧退役", "family": "千言万语"},
                                              {"phrase": "我们是路边", "family": "我们是冠军"}])
        self.assertEqual(result["apart"], [["兰出", "wei出"]])
        self.assertEqual((result["narrowed"], result["patterns"], result["words"],
                          result["not_words"], result["left"]),
                         (["恭喜gen"], ["XX加油"], ["读书"], ["我们是冠军"], 1))

        memes = store.load()["memes"]
        self.assertEqual(memes["千言万语"]["variants"],
                         ["千言万语感谢ig", "千言万语感谢现役", "千言万语感谢多兰"])
        self.assertEqual(memes["千言万语"]["meaning"], "接一句反讽的感谢。")
        self.assertNotIn("千言万语感谢多兰", memes)
        self.assertEqual(memes["千言万语赶紧退役"]["family"], "千言万语")
        self.assertEqual(list(memes["千言万语赶紧退役"])[-1], "family")  # in FIELDS' order
        self.assertEqual((memes["兰出"]["apart"], memes["wei出"]["apart"]), (["wei出"], ["兰出"]))
        self.assertEqual((memes["恭喜gen"]["use"]["template"], memes["恭喜gen"]["use"]["checked"]),
                         ("", True))
        self.assertEqual((memes["读书"]["wordlike"], memes["我们是冠军"]["wordlike"]), (True, False))
        self.assertEqual(store.load()["rejected"]["XX加油"]["phrases"],
                         ["blg加油", "ig加油", "t1加油"])
        self.assertEqual(store.lookup("千言万语感谢多兰")["phrase"], "千言万语")
        self.assertEqual(store.lookup("千言万语赶紧退役")["family"], "千言万语")
        self.assertEqual(regroup._load()["answers"], {})

        found = regroup.propose()  # what you decided isn't proposed again
        self.assertEqual([group["members"] for group in found["groups"]],
                         [["神bin", "神bin天降"]])
        self.assertEqual((found["templates"], found["patterns"]), ([], []))
        self.assertNotIn("读书", found["words"])
        line = store.find("千言万语，感谢BLG！")[0]
        self.assertEqual((line["phrase"], line["match"]["how"]), ("千言万语", "whole"))
        self.assertEqual(store.find("恭喜kiin"), [])  # the template went

    def test_xx_for_anyone_makes_the_phrases_turned_down_its_variants(self):
        found = regroup.propose()
        rows = regroup.rows(found)
        regroup.choose(rows, "template:恭喜gen:恭喜XX", "wide")
        regroup.choose(rows, "pattern:XX加油", "these")
        result = regroup.apply(rows)
        self.assertEqual(result["widened"], [{"phrase": "恭喜gen", "phrases": ["恭喜blg", "恭喜t1"]}])
        self.assertEqual(result["kept"], ["XX加油"])
        data = store.load()
        self.assertEqual(data["memes"]["恭喜gen"]["variants"], ["恭喜blg", "恭喜t1"])
        self.assertNotIn("恭喜blg", data["rejected"])
        self.assertNotIn("XX加油", data["rejected"])
        found = regroup.propose()
        self.assertEqual(found["templates"], [])
        self.assertEqual([row["kind"] for row in regroup.rows(found) if row["kind"] != "group"],
                         [])  # 只拒这几个: not proposed again

    def test_a_meme_in_a_family_already_is_shown_and_its_family_heads_the_group(self):
        data = store.load()
        data["memes"]["千言万语感谢现役"]["family"] = "千言万语"
        data["memes"]["千言万语赶紧退役"]["family"] = "千言万语感谢现役"  # in 千言万语's, then
        store.save(data)
        group = head_of(regroup.propose(), "千言万语感谢多兰")
        self.assertEqual((group["head"], group["settled"]),
                         ("千言万语", {"千言万语感谢现役": "千言万语", "千言万语赶紧退役": "千言万语感谢现役"}))
        rows = {row["phrase"]: row for row in regroup.rows(regroup.propose())}
        self.assertEqual((rows["千言万语赶紧退役"]["choices"], rows["千言万语赶紧退役"]["settled"]),
                         ([], "千言万语感谢现役"))
        self.assertTrue(rows["千言万语感谢多兰"]["choices"])
        regroup.apply(list(rows.values()))  # nothing chosen: the families are only made flat
        self.assertEqual(store.lookup("千言万语赶紧退役")["family"], "千言万语")
        self.assertEqual(regroup._flat({"a": {"family": "b"}, "b": {"family": "a"},
                                        "c": {"family": "a"}}), {"a": "", "b": "", "c": ""})

    def test_a_ring_of_joins_keeps_the_first(self):
        self.assertEqual(regroup._joined({"b": "c", "c": "b", "d": "b"}, ["a", "b", "c", "d"]),
                         {"b": ["c", "d"]})
        self.assertEqual(regroup._joined({"b": "a", "c": "b"}, ["a", "b", "c"]),
                         {"a": ["b", "c"]})

    def test_a_meaning_says_what_a_meme_was_made_from(self):
        self.assertTrue(regroup._quoted("中华有尺", "由「中华有尺」变来的反讽说法"))
        self.assertTrue(regroup._quoted("阿一古", "”阿一古“的变体，用来嘲讽"))
        self.assertTrue(regroup._quoted("懂你意思", "「懂你意思」的拼音首字母缩写"))
        self.assertFalse(regroup._quoted("ig冲鸭", "也写作「ig冲鸭」，带点可爱的语气"))
        self.assertFalse(regroup._quoted("千言万语赶紧退役", "与「千言万语赶紧退役」等变体形成对照"))
        self.assertIsNone(regroup._quoted("退役", "催选手退役"))

    def test_the_page_is_only_served_through_its_link_and_done_writes_the_choices(self):
        rows = regroup.rows(regroup.propose())
        page = regroup.RegroupPage(rows, about="这次没问模型")
        base = page.url.split("?")[0].rstrip("/")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # no proxy here

        def ask(url, body=None, token=page.token):
            request = urllib.request.Request(url, None if body is None else json.dumps(
                body, ensure_ascii=False).encode("utf-8"),
                {"Content-Type": "application/json", "X-Token": token})
            try:
                with opener.open(request, timeout=10) as response:
                    return response.status, response.read().decode("utf-8")
            except urllib.error.HTTPError as error:
                return error.code, error.read().decode("utf-8")

        ran = {}
        thread = threading.Thread(target=lambda: ran.update(result=page.run(browser=False)))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            thread.start()
            status, html = ask(page.url)
            self.assertEqual(status, 200)
            self.assertIn('"phrase": "兰出"', html)
            self.assertIn("这次没问模型", html)
            self.assertEqual(ask(base + "/?t=wrong")[0], 403)
            change = {"id": "group:wei出:兰出", "value": "merge:wei出"}
            self.assertEqual(ask(base + "/save", change, token="wrong")[0], 403)
            status, answer = ask(base + "/save", dict(change, value="merge:阿一古"))
            self.assertEqual(status, 400)
            self.assertIn("不能选", json.loads(answer)["error"])
            self.assertEqual(ask(base + "/save", change)[0], 200)
            status, html = ask(page.url)
            self.assertIn('"picked": {"group:wei出:兰出": "merge:wei出"}', html)
            status, answer = ask(base + "/done", {})
            thread.join(10)
        self.assertEqual(status, 200)
        self.assertFalse(thread.is_alive())
        self.assertEqual(json.loads(answer)["merged"], [{"into": "wei出", "phrases": ["兰出"]}])
        self.assertEqual(ran["result"], json.loads(answer))
        self.assertEqual(store.load()["memes"]["wei出"]["variants"], ["兰出"])
        self.assertIn(page.url, printed.getvalue())

    def test_the_page_holds_what_memes_json_says_safely(self):
        data = store.load()
        data["memes"]["兰出"]["meaning"] = "</script><script>alert(1)</script>"
        store.save(data)
        html = regroup.page(regroup.rows(regroup.propose()), {}, "token123")
        self.assertNotIn("</script><script>alert(1)", html)
        start = html.index('<script type="application/json" id="data">') + 42
        shown = json.loads(html[start:html.index("</script>", start)])
        self.assertEqual(shown["token"], "token123")
        self.assertEqual(next(r for r in shown["rows"] if r["phrase"] == "兰出")["meaning"],
                         "</script><script>alert(1)</script>")

    def test_the_command_asks_the_model_then_opens_the_page(self):
        opened = []

        class FakePage:
            def __init__(self, rows, port, about):
                opened.append(("page", len(rows), port, about))

            def run(self, browser):
                opened.append(("open", browser))
                return {"merged": [], "branches": [], "apart": [], "narrowed": [],
                        "widened": [], "patterns": [], "kept": [], "words": [],
                        "not_words": [], "left": 3}

        with mock.patch.object(regroup, "RegroupPage", FakePage), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["regroup", "--no-browser", "--port", "8123"])
        self.assertEqual(opened[1], ("open", False))
        self.assertEqual(opened[0][2:], (8123, ""))
        self.assertIn("qwen3:14b looked at 3 groups", printed.getvalue())
        self.assertIn("3 you didn't choose", printed.getvalue())

        opened.clear()
        self.model.asked.clear()
        with mock.patch.object(regroup, "RegroupPage", FakePage), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["regroup", "--no-model", "--json"])
        self.assertEqual((opened, self.model.asked), ([], []))
        rows = json.loads(printed.getvalue())
        self.assertEqual(next(r for r in rows if r["phrase"] == "神bin天降")["proposal"], "apart")

    def test_a_learned_meme_says_its_family_and_whether_it_is_an_everyday_word(self):
        data = store.load()
        data["memes"]["我们是路边"]["family"] = "我们是冠军"
        data["memes"]["读书"]["wordlike"] = True
        data["rejected"]["XX加油"] = {"reason": "", "date": "", "phrases": []}
        store.save(data)
        meme = store.lookup("我们是路边")
        self.assertEqual((meme["family"], meme["wordlike"]), ("我们是冠军", False))
        self.assertTrue(store.lookup("读书")["wordlike"])
        self.assertNotIn("xx加油", skeletons.matcher().rejected)  # a pattern is no line


if __name__ == "__main__":
    unittest.main()
