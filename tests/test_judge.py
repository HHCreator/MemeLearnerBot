"""Offline tests for the judge (judging.py).

They never ask a real model: a fake Ollama, and a fake DeepSeek API, answer in the shapes
the real ones do. So these check what the model is shown and how its answers become
verdicts. Whether a real model judges well is only shown by a real run (py -m memelearner
judge, or compare to see several side by side).
"""

import collections
import contextlib
import io
import itertools
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

import memelearner
from memelearner import cli, judging, store, surf
from tests import test_surf

ASK = judging._ask  # the real one, which the tests of online models use
KEY = "sk-test-0123456789"  # a made-up DeepSeek API key
DAY = 86400
AYIGU = "主播的口头禅，看到好操作时喊"
CHANT = "观众一起刷的口号，给喜欢的队伍打气"
SNOW = "「这是雪豹」的谐音，拿来开玩笑"


EXPLAINING = judging.EXPLAIN.split("\n", 1)[0]  # how the explaining question's instructions start


class FakeModel:
    """Stands in for judging._ask: answers the explaining and the testing questions (the
    blind test, and labeling the lines a meaning was written from). 阿一古 is a meme whose
    meaning fits, fpx a name, 怎么翻 a meme whose meaning doesn't fit, 正义必胜 a chant that
    is only ever sent on its own, 芝士雪豹 a meme someone explains, 吓哭了 a meme the model
    can't explain, and the answer about 神中神 isn't JSON."""

    ANSWERS = {
        "阿一古": {"kind": "meme", "meaning": AYIGU, "english": "a streamer's catchphrase",
                "literal": "没有", "why": "句子里都这么用"},
        "fpx": {"kind": "name", "why": "FPX 是一支战队"},
        "怎么翻": {"kind": "meme", "meaning": "嘲笑一方已经输定了", "literal": "怎么翻盘",
                "why": "猜的"},
        "正义必胜": {"kind": "meme", "meaning": CHANT, "english": "justice will win",
                 "literal": "正义的一方一定会赢", "why": "很多人一起刷"},
        "芝士雪豹": {"kind": "meme", "meaning": SNOW, "english": "a pun on 'this is a snow leopard'",
                 "literal": "奶酪做的雪豹", "why": "有人解释了它是谐音"},
        "吓哭了": {"kind": "meme", "meaning": "", "english": "scared to tears", "literal": "",
                "why": "大家一起刷，但看不出在说什么"},
    }

    def __init__(self):
        self.explained = {}  # phrase: the question it was asked
        self.tested = {}  # ... in the blind test
        self.labeled = {}  # ... about the lines it was explained from
        self.calls = 0
        self.asked = []  # (model, "explain", "label" or "test", phrase, question), in order
        self.answers_for = {}  # {model: {phrase: answer}}: what another model says instead
        self.uses = {}  # {phrase: {line: "meme", "plain" or "neither"}}: what lines use
        self.stop_after = {}  # {model: n}: that model stops answering after n questions,
        self.stop_error = judging.ModelUnavailable("Ollama answered 500: out of memory")  # so

    def __call__(self, messages, model):
        self.calls += 1
        if len([m for m, *_ in self.asked if m == model]) >= self.stop_after.get(model, 1e9):
            raise self.stop_error
        question = json.loads(messages[1]["content"])
        phrase = question["phrase"]
        answers = dict(self.ANSWERS, **self.answers_for.get(model, {}))
        explaining = messages[0]["content"].startswith(EXPLAINING)  # rules may follow it
        labeling = not explaining and set(question["lines"]) <= set(
            self.explained.get(phrase, {}).get("lines") or ())
        self.asked.append((model, "explain" if explaining else "label" if labeling else "test",
                           phrase, question))
        if explaining:
            self.explained[phrase] = question
            if phrase not in answers:
                return "Sorry, I can't tell."
            return json.dumps(answers[phrase], ensure_ascii=False)
        (self.labeled if labeling else self.tested)[phrase] = question
        meaning = "A" if question["A"] == answers[phrase]["meaning"] else "B"
        other = "B" if meaning == "A" else "A"
        if phrase in self.uses:  # the meme in some lines, its words in others
            picks = {"meme": meaning, "plain": other, "neither": "neither"}
            return json.dumps({"answers": [picks.get(self.uses[phrase].get(line), "unsure")
                                           for line in question["lines"]]})
        if phrase == "阿一古":  # every line fits, except one the model can't tell
            return json.dumps({"answers": [meaning] * (len(question["lines"]) - 1) + ["unsure"]})
        return json.dumps({"answers": [other] * len(question["lines"])})  # none fits


class FakeDeepSeek:
    """Stands in for urllib.request.urlopen when the judge asks DeepSeek's API: it lists the
    models and answers chats the way DeepSeek does, with a FakeModel's answers. failures are
    how it answers the first requests instead: an HTTP error code, "blank" (a blank answer,
    which DeepSeek sends when the model didn't write JSON), "filtered" (turned down by its
    content filter) or None (the usual answer)."""

    def __init__(self, model, failures=(), models=("deepseek-flash", "deepseek-v4-pro")):
        self.model, self.failures, self.models = model, list(failures), models
        self.requests = []  # (url, headers, body sent)

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode("utf-8")) if request.data else None
        self.requests.append((request.full_url, dict(request.header_items()), body))
        failure = self.failures.pop(0) if self.failures else None
        if isinstance(failure, int):
            raise urllib.error.HTTPError(request.full_url, failure, "no", {}, io.BytesIO(
                json.dumps({"error": {"message": f"it said {failure}"}}).encode("utf-8")))
        if failure == "blank":
            return self.answer({"choices": [{"message": {"content": "   "}}]})
        if failure == "filtered":  # what DeepSeek's content filter turns down
            return self.answer({"choices": [{"message": {"content": ""},
                                             "finish_reason": "content_filter"}]})
        if request.full_url.endswith("/models"):
            return self.answer({"object": "list", "data": [
                {"id": name, "object": "model", "owned_by": "deepseek"} for name in self.models]})
        return self.answer({
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": self.model(body["messages"], body["model"])}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100,
                      "prompt_cache_hit_tokens": 600, "prompt_cache_miss_tokens": 400}})

    @staticmethod
    def answer(data):
        return io.BytesIO(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def chats(self):
        return [body for url, _, body in self.requests if url.endswith("/chat/completions")]


class JudgeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        surf_dir = os.path.join(folder.name, "surf")
        self.model = FakeModel()
        self.awake = []  # what Windows was told: stay awake, may sleep
        for patcher in (
                mock.patch.object(store, "MEMES_FILE", os.path.join(folder.name, "memes.json")),
                mock.patch.object(surf, "SURF_DIR", surf_dir),
                mock.patch.object(surf, "VIDEOS_FILE", os.path.join(surf_dir, "videos.json")),
                mock.patch.object(surf, "CANDIDATES_FILE",
                                  os.path.join(surf_dir, "candidates.json")),
                mock.patch.dict(os.environ, {surf.KNOWN_ENV: ""}),
                mock.patch.object(judging, "_ask", self.model),
                # Most tests judge with a local model; the default is online (test_the_default...)
                mock.patch.object(judging, "MODEL", "deepseek-r1:14b"),
                mock.patch.object(judging, "_get_json",
                                  lambda path: {"models": [{"name": "deepseek-r1:14b"}]}),
                mock.patch.object(judging, "usage", collections.defaultdict(collections.Counter)),
                mock.patch.object(judging, "_no_json_mode", set()),
                mock.patch.object(judging, "RETRY_WAIT", 0),
                mock.patch.object(judging, "_execution_state", self.awake.append)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.table = test_surf.use_table(self, folder.name)
        self.now = time.time()

    def write_run(self, people=None, more=None, variants=None, found=None):
        """What a run read and found: lines using 阿一古, fpx, 怎么翻, 正义必胜 and 神中神 under
        two LoL videos, and the five as candidates; more: {phrase: (its lines in the first
        video, in the second)} for more candidates. variants: {phrase: [(variant, people)]},
        the variants the finder listed with a candidate (default: ig正义必胜 with 正义必胜);
        found: {phrase: {field: value}}, more of what the finder says about one."""
        variants = {"正义必胜": [("ig正义必胜", 3)]} if variants is None else variants
        lines = {
            "BV1aaaaaaaaa": ["阿一古阿一古 又来了", "这波阿一古了兄弟们", "阿一古！！！", "主播又在阿一古",
                             "阿一古来了家人们", "fpx加油", "FPX 这波可以", "这局怎么翻",
                             "怎么翻盘啊", "神中神啊这操作", "正义必胜", "正义必胜", "这把怎么翻啊",
                             "经济差这么多怎么翻"],
            "BV1bbbbbbbbb": ["阿一古真的绷不住", "听到阿一古就想笑", "阿一古", "阿一古",
                             "又是一句阿一古", "阿一古永远的神", "fpx要赢了", "fpx这波有点东西",
                             "fpxs是谁", "还能怎么翻啊", "落后一万怎么翻", "这还怎么翻",
                             "神中神了家人们", "正义必胜正义必胜", "正义必胜！", "兄弟们这还能怎么翻"],
        }
        for in_a, in_b in (more or {}).values():
            lines["BV1aaaaaaaaa"] += in_a
            lines["BV1bbbbbbbbb"] += in_b
        videos = {}
        for bvid, texts in lines.items():
            videos[bvid] = {"game": "lol", "title": f"英雄联盟 {bvid[-1]} 组比赛",
                            "pubdate": int(self.now - DAY),
                            "url": f"https://www.bilibili.com/video/{bvid}"}
            messages = [{"id": f"{bvid}{n}", "kind": "danmu", "who": f"{bvid}{n}", "text": text,
                         "sent": int(self.now - DAY) + n} for n, text in enumerate(texts)]
            os.makedirs(os.path.dirname(surf.messages_path(bvid)), exist_ok=True)
            with open(surf.messages_path(bvid), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
        surf._save_json(surf.VIDEOS_FILE, videos)
        people = people or {}
        surf._save_json(surf.CANDIDATES_FILE, {
            "made": "2026-11-01 05:00", "days": 7, "games": {}, "videos": videos,
            "candidates": [{"phrase": phrase, "game": "lol", "status": "first look",
                            "people": people.get(phrase, 5), "people_recent": 5,
                            "people_before": 0, "alone": 0.9, "videos": 2, "rise": None,
                            "score": 10.0,
                            "variants": [{"phrase": variant, "people": n}
                                         for variant, n in variants.get(phrase, [])],
                            "examples": [{"text": phrase, "video": bvid, "kind": "danmu",
                                          "sent": "2026-10-31"} for bvid in videos],
                            **(found or {}).get(phrase, {})}
                           for phrase in ["阿一古", "fpx", "怎么翻", "正义必胜", "神中神"]
                           + list(more or {})]})

    def judge(self, **options):
        with contextlib.redirect_stdout(io.StringIO()):
            return {c["phrase"]: c["judge"] for c in memelearner.judge(**options)}

    def test_a_meme_is_explained_from_half_the_longer_lines_and_tested_on_the_rest(self):
        self.write_run()
        verdicts = self.judge()
        ayigu = verdicts["阿一古"]
        self.assertEqual((ayigu["verdict"], ayigu["kind"], ayigu["meaning"], ayigu["english"]),
                         ("meme", "meme", AYIGU, "a streamer's catchphrase"))
        self.assertEqual(ayigu["literal"], "")  # 没有: so the other choice was "a name"
        explained, tested = self.model.explained["阿一古"], self.model.tested["阿一古"]
        # Blind: the test saw none of the explaining lines, only longer lines
        self.assertFalse(set(explained["lines"]) & set(tested["lines"]))
        self.assertEqual(len(tested["lines"]), 4)  # 8 longer lines: half of them
        self.assertNotIn("阿一古", tested["lines"])
        self.assertIn("阿一古", explained["lines"])  # the bare line shows how it is sent
        self.assertIn(judging.NO_LITERAL, (tested["A"], tested["B"]))
        self.assertEqual(ayigu["test"], {"lines": 4, "fits": 3, "misses": 0, "plain": 0})
        # The lines it was explained from are labeled apart, with the same question
        labeled = self.model.labeled["阿一古"]
        self.assertEqual(labeled["lines"], [line for line in explained["lines"] if line != "阿一古"])
        self.assertEqual((labeled["A"], labeled["B"]), (tested["A"], tested["B"]))
        self.assertEqual([label["line"] for label in ayigu["labels"]],
                         labeled["lines"] + tested["lines"])
        self.assertEqual([label["use"] for label in ayigu["labels"]],
                         ["meme", "meme", "meme", "unsure"] * 2)
        self.assertTrue(all(label["video"] in ("BV1aaaaaaaaa", "BV1bbbbbbbbb")
                            for label in ayigu["labels"]))
        # No literal meaning: the other choice is a name, so it says nothing of its words
        self.assertEqual((ayigu["plain_share"], ayigu["wordlike"]), (None, False))
        self.assertEqual(explained["game"], judging.GAMES["lol"])
        # The video it is used most in first
        self.assertEqual(explained["titles"], ["英雄联盟 b 组比赛", "英雄联盟 a 组比赛"])
        self.assertIn("5 个人单独发过，在 2 个视频里", explained["how"])
        self.assertIn("90%", explained["how"])

    def test_a_template_is_judged_whole_from_its_lines_and_copypasta_from_its_copies(self):
        long = "每一把都当最后一把，然后就也不要怕输"
        template = {"kind": "template", "pattern": "我们是XX", "people": 15,
                    "fills": [{"fill": "冠军", "phrase": "我们是冠军", "people": 9, "known": False},
                              {"fill": "路边", "phrase": "我们是路边", "people": 6, "known": False}]}
        self.write_run(more={"我们是XX": (["我们是冠军！", "我们是路边", "这把我们是冠军了吧"],
                                         ["我们是冠军", "我们是路边啊兄弟们"]),
                             long: ([long, long + "！"], ["每一把都当最后一把 然后就也不要怕输"])},
                       variants={long: [("每一把都当最后一把然后就也不要怕输", 2)]},
                       found={"我们是XX": template, long: {"kind": "copypasta", "alone": None}})
        self.model.answers_for["deepseek-r1:14b"] = {
            "我们是XX": {"kind": "meme", "meaning": "赢了说我们是冠军，输了自嘲是路边", "literal": "",
                       "when": "输了以后刷「路边」是自嘲", "why": "大家往里放不同的词"},
            long: {"kind": "meme", "meaning": "给选手打气的一段话", "when": "", "why": "很多人复制"}}
        verdicts = self.judge()
        asked = self.model.explained["我们是XX"]
        self.assertEqual((asked["shape"], asked["pattern"], asked["variants"], asked["fills"]),
                         ("句式", "我们是XX", [], [{"fill": "冠军", "people": 9},
                                                 {"fill": "路边", "people": 6}]))
        self.assertIn("15 个人整句发过套上这个句式的话", asked["how"])
        # The lines with a fill in them first, then the lines that are only a fill
        self.assertEqual(sorted(asked["lines"][:2]), ["我们是路边啊兄弟们", "这把我们是冠军了吧"])
        self.assertEqual(sorted(asked["lines"][2:]), ["我们是冠军", "我们是路边"])
        verdict = verdicts["我们是XX"]
        self.assertEqual((verdict["verdict"], verdict["when"]), ("untested", "输了以后刷「路边」是自嘲"))
        asked = self.model.explained[long]
        self.assertEqual((asked["shape"], asked["lines"]), ("长文案", [long + "！"]))  # copies: one
        self.assertIn("一字不差，或者改了几个字", asked["how"])
        self.assertNotIn("评论", asked["how"])
        self.assertIn("其中 2 个人是在评论或楼中楼里写的", judging._how(
            {"kind": "copypasta", "people": 2, "videos": 1, "commenters": 2}))
        self.assertEqual(verdicts[long]["when"], "")
        self.assertEqual(verdicts["阿一古"]["when"], "")  # a phrase: no shape, no fills
        self.assertNotIn("shape", self.model.explained["阿一古"])

    def test_a_meme_only_ever_sent_on_its_own_is_untested(self):
        self.write_run()
        chant = self.judge()["正义必胜"]
        self.assertEqual((chant["verdict"], chant["meaning"]), ("untested", CHANT))
        # Nothing showed the model what it means: the meaning is only a guess
        self.assertEqual((chant["guess"], chant["explanations"]), (True, []))
        self.assertNotIn("正义必胜", self.model.tested)  # no longer lines to test it on
        self.assertNotIn("test", chant)
        # With its variants, and who the names in them are
        asked = self.model.explained["正义必胜"]
        self.assertEqual((asked["variants"], asked["pattern"], asked["names"]),
                         ([{"phrase": "ig正义必胜", "people": 3}], "正义必胜",
                          [{"name": "ig", "player": ""}]))
        # 正义必胜 is the same line as the newer 正义必胜！
        self.assertEqual(sorted(self.model.explained["正义必胜"]["lines"]),
                         ["正义必胜正义必胜", "正义必胜！"])

    def test_names_and_failed_or_unclear_meanings_are_not_memes(self):
        self.write_run()
        verdicts = self.judge()
        self.assertEqual((verdicts["fpx"]["verdict"], verdicts["fpx"]["kind"]),
                         ("not a meme", "name"))
        self.assertNotIn("fpx", self.model.tested)  # a name isn't tested
        self.assertEqual(verdicts["怎么翻"]["verdict"], "watching")
        self.assertIn("fit only 0 of", verdicts["怎么翻"]["why"])
        self.assertEqual((verdicts["神中神"]["verdict"], verdicts["神中神"]["kind"]),
                         ("watching", "unclear"))  # an answer that isn't JSON
        self.assertEqual(sorted(v["phrase"] for v in memelearner.watching()), ["怎么翻", "神中神"])

    def test_verdicts_are_kept_and_asked_again_only_with_more_to_go_on(self):
        self.write_run()
        self.judge()
        calls = self.model.calls
        self.judge()
        self.assertEqual(self.model.calls, calls)  # nothing new: nothing asked
        # A watching and an untested phrase that more people send now
        self.write_run(people={"怎么翻": 9, "正义必胜": 8})
        self.judge()
        self.assertEqual(set(self.model.explained), {"阿一古", "fpx", "怎么翻", "正义必胜", "神中神"})
        self.assertEqual(self.model.calls, calls + 3 + 1)  # explained (labeled, tested) again
        self.judge(again=True)
        self.assertEqual(self.model.calls, calls + 4 + 9)  # everything again: 3 + 1 + 3 + 1 + 1
        with open(judging.judge_file(), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "judged": {"lol:fpx": {"verdict": "not a meme",
                                                            "model": "deepseek-r1:14b"}}}, f)
        self.assertEqual(judging.history()["judged"], {})  # an older version's: asked again

    def test_verdicts_go_with_the_candidates_and_accept_takes_the_meaning(self):
        self.write_run()
        self.judge()
        found = {c["phrase"]: c for c in memelearner.candidates()}
        self.assertEqual(found["阿一古"]["judge"]["verdict"], "meme")
        meme = memelearner.accept("阿一古")
        self.assertEqual((meme["meaning"], meme["english"]), (AYIGU, "a streamer's catchphrase"))
        self.assertEqual(memelearner.accept("阿一古", meaning="我自己的意思")["meaning"], "我自己的意思")
        self.assertEqual(memelearner.accept("阿一古")["meaning"], "我自己的意思")  # yours stays
        self.assertEqual(memelearner.accept("fpx")["meaning"], "")  # not a meme: no meaning
        self.assertEqual(memelearner.accept("正义必胜")["meaning"], "")  # only a guess: not taken
        memelearner.reject("怎么翻", "an everyday phrase")
        self.assertEqual([v["phrase"] for v in memelearner.watching()], ["神中神"])

    # -- what you taught it before ---------------------------------------------------------

    SAME_AS = (["大超同意了兄弟们", "大超同意了"], ["大超同意了！", "这波大超同意了吧"])
    CHEER = (["blg加油", "blg加油blg加油"], ["blg加油！", "冲啊blg加油"])

    def test_the_model_sees_the_learned_memes_and_turned_down_phrases_that_look_alike(self):
        store.accept("超威同意了", meaning="调侃超威点头认可", note="chovy就是超威")
        store.reject("ig加油", "给队伍加油的口号")
        store.reject("下路", "an everyday word")  # like none of them
        self.write_run(more={"大超同意了": self.SAME_AS, "blg加油": self.CHEER})
        verdicts = self.judge()
        asked = self.model.explained
        # 超威同意了 is the same meme as 大超同意了 (大超 is Chovy too): "same"
        learned = [{"phrase": "超威同意了", "meaning": "调侃超威点头认可", "notes": ["chovy就是超威"],
                    "variants": [], "same": True}]
        self.assertEqual((asked["大超同意了"]["learned"], asked["大超同意了"]["turned_down"]),
                         (learned, []))
        self.assertEqual((asked["blg加油"]["learned"], asked["blg加油"]["turned_down"]),
                         ([], [{"phrase": "ig加油", "reason": "给队伍加油的口号"}]))
        self.assertEqual((asked["阿一古"]["learned"], asked["阿一古"]["turned_down"]), ([], []))
        self.assertNotIn("learned", self.model.tested["阿一古"])  # the blind test doesn't see them
        self.assertEqual(verdicts["大超同意了"]["learned"], learned)  # what it went by
        # compare shows every model the same
        self.model.asked.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            judging.compare(["deepseek-r1:14b"])
        shown = {phrase: q for _, kind, phrase, q in self.model.asked if kind == "explain"}
        self.assertEqual(shown["大超同意了"]["learned"], learned)
        self.assertEqual(shown["blg加油"]["turned_down"], asked["blg加油"]["turned_down"])

    def test_the_model_sees_the_whole_meme_and_who_the_names_in_it_are(self):
        store.accept("超威同意了", meaning="调侃超威点头认可", variants=["chovy同意了"])
        self.write_run(more={"大超同意了": self.SAME_AS},
                       variants={"大超同意了": [("三叔不同意", 6), ("ruler同意了", 4)]},
                       found={"大超同意了": {"pattern": "XX同意了", "names": [
                           {"name": "大超", "player": "Chovy"}, {"name": "三叔", "player": "Canyon"},
                           {"name": "ruler", "player": ""}]}})
        self.judge()
        asked = self.model.explained["大超同意了"]
        self.assertEqual((asked["variants"], asked["pattern"]), (
            [{"phrase": "三叔不同意", "people": 6}, {"phrase": "ruler同意了", "people": 4}],
            "XX同意了"))
        self.assertEqual(asked["names"], [{"name": "大超", "player": "Chovy"},
                                          {"name": "三叔", "player": "Canyon"},
                                          {"name": "ruler", "player": ""}])
        # The learned meme it is, with its variants, first
        self.assertEqual(asked["learned"][0], {"phrase": "超威同意了", "meaning": "调侃超威点头认可",
                                               "notes": [], "variants": ["chovy同意了"],
                                               "same": True})
        calls = self.model.calls
        self.judge()
        self.assertEqual(self.model.calls, calls)  # nothing new: not asked again
        # A nickname you add to the table: asked again, with who it is
        with open(self.table, "a", encoding="utf-8") as f:
            f.write("Ruler = ruler, 尺帝\n")
        self.judge()
        self.assertEqual(self.model.calls, calls + 1)  # explained (its answer isn't JSON)
        self.assertEqual(self.model.explained["大超同意了"]["names"][2],
                         {"name": "ruler", "player": "Ruler"})
        # ... and one the finder didn't see as a name
        self.write_run(more={"大超同意了": self.SAME_AS},
                       variants={"大超同意了": [("尺帝同意了", 2)]},
                       found={"大超同意了": {"names": [{"name": "大超", "player": "Chovy"}]}})
        self.judge()
        self.assertEqual(self.model.explained["大超同意了"]["names"],
                         [{"name": "大超", "player": "Chovy"}, {"name": "尺帝", "player": "Ruler"}])

    # -- where a meme comes from -----------------------------------------------------------

    ROADSIDE = (["我们是路边兄弟们", "我们是路边出自我们是冠军"], ["我们是路边！", "这波我们是路边"])
    CHAMPION = (["我们是冠军！", "我们是冠军冲冲冲"], ["我们是冠军", "我们是冠军啊"])

    def source_given(self, source, how):
        """The verdict's source when the model says 我们是路边 comes from source, knowing it
        how."""
        self.model.answers_for["deepseek-r1:14b"] = {"我们是路边": {
            "kind": "meme", "meaning": "自嘲水平差", "english": "we're roadside",
            "literal": "我们在路边", "source": source, "source_how": how, "why": "..."}}
        return self.judge(again=True)["我们是路边"]["source"]

    def test_the_model_says_where_a_derived_meme_comes_from_and_how_it_knows(self):
        self.write_run(more={"我们是路边": self.ROADSIDE, "我们是冠军": self.CHAMPION},
                       people={"我们是冠军": 9})
        self.judge()
        # It sees the run's phrases on its template that are another meme
        self.assertEqual(self.model.explained["我们是路边"]["alike"],
                         [{"phrase": "我们是冠军", "people": 9}])
        # A line explains it: found
        self.assertEqual(self.source_given("我们是冠军", "explanation"),
                         {"phrase": "我们是冠军", "how": "explanation"})
        # Nothing it went by says so: a guess
        for how in ("video", "learned", "maybe"):
            self.assertEqual(self.source_given("我们是冠军", how),
                             {"phrase": "我们是冠军", "how": "guess"}, how)
        # A phrase it wasn't shown is made up, and the meme itself is no source
        for made_up in ("我们是亚军", "我们是路边", "我们是路边啊", ""):
            self.assertIsNone(self.source_given(made_up, "guess"), made_up)
        # Your note on a learned meme says so: found
        store.accept("我们是冠军", meaning="庆祝夺冠的口号", note="我们是路边是从它变来的")
        self.assertEqual(self.source_given("我们是冠军", "learned"),
                         {"phrase": "我们是冠军", "how": "learned"})
        self.assertIsNone(self.judge(again=True)["阿一古"]["source"])  # none said

    def test_a_phrase_is_judged_again_once_a_meme_like_it_is_learned_or_your_note_changes(self):
        self.write_run(more={"大超同意了": self.SAME_AS})
        self.judge()
        calls = self.model.calls
        # Verdicts from before the judge was shown them stand while nothing looks like them
        data = judging.history()
        for verdict in data["judged"].values():
            del verdict["learned"], verdict["turned_down"]
        surf._save_json(judging.judge_file(), data)
        self.judge()
        self.assertEqual(self.model.calls, calls)
        store.accept("超威同意了", meaning="调侃超威点头认可")
        self.judge()
        self.assertEqual(self.model.calls, calls + 1)  # 大超同意了 only (its answer isn't JSON)
        self.assertEqual(self.model.explained["大超同意了"]["learned"][0]["notes"], [])
        self.judge()
        self.assertEqual(self.model.calls, calls + 1)  # nothing changed: not asked again
        store.accept("超威同意了", note="chovy就是超威")
        self.judge()
        self.assertEqual(self.model.calls, calls + 2)
        self.assertEqual(self.model.explained["大超同意了"]["learned"][0]["notes"],
                         ["chovy就是超威"])
        store.reject("同意了", "an everyday phrase")
        self.judge()
        self.assertEqual(self.model.calls, calls + 3)
        self.assertEqual(self.model.explained["大超同意了"]["turned_down"],
                         [{"phrase": "同意了", "reason": "an everyday phrase"}])

    def test_lines_that_explain_a_phrase_are_told_apart_from_questions_and_opinions(self):
        for line in ["芝士雪豹是这是雪豹的谐音", "阿一古的意思是韩语的哎呦", "出自去年的世界赛",
                     "yyds=永远的神", "阿一古是什么意思？韩语哎呦的意思"]:
            self.assertTrue(judging.explains(line), line)
        for line in ["芝士雪豹是什么梗？", "求科普阿一古", "阿一古的意思是？", "这就是阿一古的意思吗",
                     "我的意思是阿一古太强了", "阿一古！这波是指挥的问题", "阿一古阿一古 又来了"]:
            self.assertFalse(judging.explains(line), line)

    def test_a_meaning_someone_explains_goes_to_the_model_and_accept_takes_it(self):
        self.write_run(more={"芝士雪豹": (["芝士雪豹是这是雪豹的谐音", "芝士雪豹", "芝士雪豹是什么梗？"],
                                       ["芝士雪豹！", "我的意思是芝士雪豹太好笑了"])})
        lines = judging.usage_lines({("lol", "芝士雪豹")})[("lol", "芝士雪豹")]
        self.assertEqual(lines, ["芝士雪豹是这是雪豹的谐音",  # the line that explains it first
                                 "我的意思是芝士雪豹太好笑了", "芝士雪豹是什么梗？", "芝士雪豹！"])
        snow = self.judge()["芝士雪豹"]
        asked = self.model.explained["芝士雪豹"]
        self.assertEqual(asked["explanations"], ["芝士雪豹是这是雪豹的谐音"])
        self.assertNotIn("芝士雪豹是这是雪豹的谐音", asked["lines"])
        # Two other longer lines are too few to test on, but the meaning isn't just a guess
        self.assertEqual((snow["verdict"], snow["meaning"], snow["guess"]),
                         ("untested", SNOW, False))
        self.assertIn("from 1 line explaining it, like 芝士雪豹是这是雪豹的谐音",
                      judging.untested(snow))
        self.assertEqual(memelearner.accept("芝士雪豹")["meaning"], SNOW)

    def test_a_meme_the_model_cant_explain_has_no_meaning(self):
        self.write_run(more={"吓哭了": (["吓哭了", "吓哭了吓哭了"], ["吓哭了！", "真的吓哭了"])})
        scared = self.judge()["吓哭了"]
        self.assertEqual((scared["verdict"], scared["meaning"], scared["english"], scared["guess"]),
                         ("untested", "", "", False))
        self.assertEqual(judging.untested(scared),
                         "meaning unknown: nobody explains it in what the bot read")
        self.assertEqual(memelearner.accept("吓哭了")["meaning"], "")

    def test_without_ollama_nothing_is_judged(self):
        self.write_run()
        before = surf._load_json(surf.CANDIDATES_FILE, {})

        def no_ollama(path):
            raise urllib.error.URLError("connection refused")

        with mock.patch.object(judging, "_get_json", no_ollama):
            with self.assertRaisesRegex(memelearner.ModelUnavailable, "isn't running"):
                self.judge()
        with self.assertRaisesRegex(memelearner.ModelUnavailable, "ollama pull qwen3:14b"):
            self.judge(model="qwen3:14b")
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(surf._load_json(surf.CANDIDATES_FILE, {}), before)

    def test_the_lines_say_more_first_are_newest_first_and_take_turns_between_videos(self):
        self.write_run()
        lines = judging.usage_lines({("lol", "阿一古"), ("lol", "fpx"), ("valorant", "fpx")})
        self.assertEqual(lines[("lol", "阿一古")], [  # newest first, the videos taking turns
            "阿一古永远的神", "阿一古来了家人们", "又是一句阿一古", "主播又在阿一古", "听到阿一古就想笑",
            "这波阿一古了兄弟们", "阿一古真的绷不住", "阿一古阿一古 又来了",
            "阿一古"])  # then the bare lines: 阿一古 and 阿一古！！！ are the same line
        self.assertEqual(sorted(lines[("lol", "fpx")]),  # whole words only: not fpxs是谁
                         sorted(["fpx加油", "FPX 这波可以", "fpx要赢了", "fpx这波有点东西"]))
        self.assertNotIn(("valorant", "fpx"), lines)  # another game's lines don't count
        self.assertEqual(len(judging.usage_lines({("lol", "阿一古")}, limit=3)[("lol", "阿一古")]), 3)

    def test_the_longer_lines_are_split_between_explaining_and_testing(self):
        lines = [str(n) for n in range(1, 10)]
        self.assertEqual(judging._split(lines[:8]), (["1", "3", "5", "7"], ["2", "4", "6", "8"]))
        self.assertEqual(judging._split(lines), (["1", "3", "5", "7", "9"], ["2", "4", "6", "8"]))
        self.assertEqual(judging._split(lines[:7]), (lines[:7], []))  # 3 to test on: too few
        self.assertEqual(judging._split(lines[:2]), (lines[:2], []))
        self.assertEqual(judging._bare(["这还怎么翻", "怎么翻的啊！"], {"phrase": "怎么翻的"}),
                         {"这还怎么翻": False, "怎么翻的啊！": True})
        template = {"phrase": "我们是XX", "kind": "template",
                    "fills": [{"fill": "冠军", "phrase": "我们是冠军"},
                              {"fill": "路边", "phrase": "我们是路边"}]}
        self.assertEqual(judging._bare(["我们是路边！", "我们是冠军吧", "这把我们是冠军"], template),
                         {"我们是路边！": True, "我们是冠军吧": True, "这把我们是冠军": False})

    def test_a_meaning_is_only_tested_on_4_lines_or_more(self):
        crazy = {"kind": "meme", "meaning": "比赛打得离谱，离谱到好笑", "english": "absurd",
                 "literal": "太不正常了", "why": "句子里都这么用"}
        self.model.answers_for["deepseek-r1:14b"] = {"太变态了": crazy}
        six = (["这波太变态了", "太变态了吧这操作", "太变态了兄弟"], ["真的太变态了", "太变态了这个打法", "也太变态了"])
        self.write_run(more={"太变态了": six})
        verdict = self.judge()["太变态了"]
        # Half of 6 lines would leave 3 to test on: the model sees all 6, and there's no test
        self.assertEqual(sorted(self.model.explained["太变态了"]["lines"]), sorted(six[0] + six[1]))
        self.assertNotIn("太变态了", self.model.tested)
        self.assertEqual((verdict["verdict"], verdict["meaning"], verdict["guess"]),
                         ("untested", crazy["meaning"], True))
        self.assertNotIn("test", verdict)
        # ... but its lines are labeled: here all of them use its words (太不正常了)
        self.assertEqual(len(self.model.labeled["太变态了"]["lines"]), 6)
        self.assertEqual((verdict["plain_share"], verdict["wordlike"]), (1.0, True))
        # With 8 lines, 4 test it, and here none of them picks the meaning
        self.write_run(more={"太变态了": (six[0] + ["太变态了这也行"], six[1] + ["这也太变态了吧"])})
        verdict = self.judge(again=True)["太变态了"]
        self.assertEqual(len(self.model.tested["太变态了"]["lines"]), 4)
        self.assertEqual((verdict["verdict"], verdict["test"]), ("watching",
                                                                 {"lines": 4, "fits": 0,
                                                                  "misses": 4, "plain": 4}))

    BOOKS = {"kind": "meme", "meaning": "嘲讽别人没文化，叫他多读点书", "english": "read more books",
             "literal": "看书学习", "when": "说别人没文化时是梗；真的在说看书学习就不是", "why": "大家都这么刷"}
    BOOK_LINES = (["所以还是要多读书", "建议主播多读书", "读书人的事", "周末在家读书"],
                  ["多读书多看报", "教练该读书了", "这波操作建议读书", "上学读书去吧"])

    def judge_books(self, testing, explaining, again=False, **answer):
        """Judge 读书, an everyday word that is a meme too, with its 8 longer lines labeled:
        testing, explaining: what the blind test's lines and the others use, in order;
        answer: what the model answers otherwise than BOOKS."""
        self.model.answers_for["deepseek-r1:14b"] = {"读书": dict(self.BOOKS, **answer)}
        self.write_run(more={"读书": self.BOOK_LINES})
        lines = judging.usage_lines({("lol", "读书")})[("lol", "读书")]
        explained, tested = judging._split([line for line in lines if line != "读书"])
        self.model.uses["读书"] = dict(zip(tested, testing), **dict(zip(explained, explaining)))
        return self.judge(again=again)["读书"], explained, tested

    def test_an_everyday_word_that_is_a_meme_too_is_tested_on_the_lines_that_use_the_meme(self):
        books, explained, tested = self.judge_books(["meme", "plain", "meme", "plain"],
                                                    ["meme", "meme", "plain", "meme"])
        # 3 of the 8 lines use its words (看书学习): it is an everyday word too, and the 2
        # test lines that do don't count against its meaning
        self.assertEqual(books["test"], {"lines": 4, "fits": 2, "misses": 2, "plain": 2})
        self.assertFalse(judging.passed(books["test"]))
        self.assertEqual((books["verdict"], books["plain_share"], books["wordlike"]),
                         ("meme", 0.38, True))
        self.assertEqual(books["when"], self.BOOKS["when"])
        self.assertEqual({label["line"]: label["use"] for label in books["labels"]},
                         dict(zip(tested, ["meme", "plain", "meme", "plain"]),
                              **dict(zip(explained, ["meme", "meme", "plain", "meme"]))))
        self.assertIn("an everyday word too: 38% of the lines use its words",
                      judging.detail(books))
        # The model is told to write the meaning from the lines that use the meme
        self.assertIn("所以还是要多读书", judging.EXPLAIN)
        # A line where neither meaning fits still counts against it
        books, *_ = self.judge_books(["meme", "plain", "meme", "neither"],
                                     ["meme", "meme", "plain", "meme"], again=True)
        self.assertEqual((books["verdict"], books["test"]["misses"], books["wordlike"]),
                         ("watching", 2, True))
        # ... and with no literal meaning, so does one that picks the other choice: a name
        books, *_ = self.judge_books(["meme", "plain", "meme", "plain"],
                                     ["meme", "meme", "plain", "meme"], again=True, literal="")
        self.assertEqual((books["verdict"], books["plain_share"], books["wordlike"]),
                         ("watching", None, False))

    def test_accept_keeps_only_lines_that_use_the_meme_and_when_and_how_often_it_is_words(self):
        books, explained, tested = self.judge_books(["meme", "plain", "meme", "plain"],
                                                    ["meme", "meme", "plain", "meme"])
        meme = memelearner.accept("读书")
        uses = {label["line"]: label["use"] for label in books["labels"]}
        self.assertEqual(meme["examples"],
                         [label["line"] for label in books["labels"] if label["use"] == "meme"][:3])
        self.assertTrue(all(uses[line] == "meme" for line in meme["examples"]))
        self.assertTrue(set(meme["sources"]) <= {"https://www.bilibili.com/video/BV1aaaaaaaaa",
                                                 "https://www.bilibili.com/video/BV1bbbbbbbbb"})
        self.assertEqual((meme["meme_when"], meme["plain_share"], meme["wordlike"]),
                         (self.BOOKS["when"], 0.38, True))
        entry = store.load()["memes"]["读书"]
        self.assertNotIn("wordlike", entry)  # the judge's plain_share says so, not you
        self.assertEqual(list(entry)[:3], ["meaning", "english", "meme_when"])
        # An everyday word in a longer line isn't sure without the moment
        self.assertEqual(memelearner.find("所以还是要多读书"), [])
        self.assertEqual([m["match"]["how"] for m in memelearner.find("所以还是要多读书", unsure=True)],
                         ["context"])
        self.assertEqual([m["match"]["how"] for m in memelearner.find("读书！")], ["whole"])
        # You said it isn't one: that wins over the judge
        data = store.load()
        data["memes"]["读书"]["wordlike"] = False
        store.save(data)
        self.assertEqual([m["match"]["how"] for m in memelearner.find("所以还是要多读书")],
                         ["inside"])
        # Accepted again, with the judge's answer the same: your word stays
        self.assertFalse(memelearner.accept("读书")["wordlike"])
        # Without labels (an older verdict, or no meaning), the examples are as they were
        self.assertEqual(judging.meme_uses({}, [("所以还是要多读书", "BV1")], {"phrase": "读书"}),
                         [("所以还是要多读书", "BV1")])

    def test_the_model_sees_what_people_were_sending_when_each_line_was_sent(self):
        # 合影: in a third video, five people send it on its own at about 1:45, and someone
        # writes a longer line with it right then; another line, 20 minutes later, is alone
        self.write_run(more={"合影": (["合影", "赛后合影"], ["合影！", "来合影"])})
        videos = surf._load_json(surf.VIDEOS_FILE, {})
        videos["BV1ccccccccc"] = dict(videos["BV1aaaaaaaaa"], title="英雄联盟 c 组比赛")
        surf._save_json(surf.VIDEOS_FILE, videos)
        sent = int(self.now - DAY)
        danmu = [(0, "开始了"), (100, "合影"), (102, "合影"), (104, "合影"), (105, "五个人一起合影了"),
                 (106, "合影！"), (110, "合影"), (900, "合影"), (1500, "赛后大家合影留念"),
                 (1800, "结束了")]
        with open(surf.messages_path("BV1ccccccccc"), "w", encoding="utf-8") as f:
            for n, (at, text) in enumerate(danmu):
                f.write(json.dumps({"id": f"c{n}", "kind": "danmu", "who": f"c{n}", "text": text,
                                    "sent": sent + n, "at": at}, ensure_ascii=False) + "\n")
        spans = {}
        found = judging.uses_of([{"phrase": "合影", "game": "lol"}], spans)[("lol", "合影")]
        self.assertEqual(spans["BV1ccccccccc#1"], [0, 1800])  # 30 minutes of danmu
        moment = judging.moments(found, spans)
        # 6 people sent it on its own in 30 minutes: 0.2 a minute; 5 of them right then
        self.assertEqual(moment["五个人一起合影了"], "前后30秒有5个人整句发它；这个视频里平时每分钟0.2个人")
        self.assertEqual(moment["赛后大家合影留念"], "前后30秒有0个人整句发它；这个视频里平时每分钟0.2个人")
        self.assertNotIn("赛后合影", moment)  # a danmu read before the bot kept its second
        # The model sees each line's moment, in both questions
        self.model.answers_for["deepseek-r1:14b"] = {"合影": {
            "kind": "meme", "meaning": "一方五个人一起被团灭", "literal": "一起照相", "why": "刷屏"}}
        self.judge()
        asked = self.model.explained["合影"]
        self.assertIn("五个人一起合影了", asked["lines"])
        self.assertEqual(asked["moments"], [moment.get(line, "") for line in asked["lines"]])
        labeled = self.model.labeled["合影"]  # its 4 longer lines are too few to test on
        self.assertEqual(labeled["moments"], [moment.get(line, "") for line in labeled["lines"]])
        # Without a line that has a moment, the question has no moments
        self.assertNotIn("moments", self.model.explained["阿一古"])
        # Where a line is: a live danmu by its recording and when it was sent; none for a comment
        self.assertEqual(judging.place("live:6-20261103-1905#2", {"kind": "live", "sent": 1.5}),
                         ("live:6-20261103-1905", 1.5))
        self.assertEqual(judging.place("BV1x", {"kind": "danmu", "at": 12.5, "part": 2}),
                         ("BV1x#2", 12.5))
        self.assertEqual(judging.place("BV1x", {"kind": "comment", "sent": 5}), (None, None))

    def test_the_blind_test_reads_answers_written_in_different_ways(self):
        self.assertEqual([judging._pick(a) for a in ["A", " b", "A：这句是这个意思", "Both",
                                                     "（B）", "选A", "neither", None, 1]],
                         ["a", "b", "a", "both", "b", "unsure", "neither", "unsure", "unsure"])
        self.assertTrue(judging.passed({"lines": 4, "fits": 3, "misses": 1}))
        self.assertFalse(judging.passed({"lines": 4, "fits": 2, "misses": 1}))
        self.assertFalse(judging.passed({"lines": 4, "fits": 1, "misses": 0}))

    def run_cli(self, *args):
        printed = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(printed):
            try:
                cli.main(list(args))
            except SystemExit as stop:
                code = stop.code
        return code, printed.getvalue()

    def test_the_command_line_judges_and_shows_the_verdicts(self):
        self.write_run()
        code, printed = self.run_cli("judge")
        self.assertEqual(code, 0)
        self.assertIn(f"meme        阿一古  {AYIGU}", printed)
        self.assertIn("1 look like memes, 1 look like memes whose meaning couldn't be tested (1 "
                      "of them with only a guess or no meaning), 1 are names, game words or "
                      "everyday words, 2 are on the watching list", printed)
        self.assertIn(f"untested    正义必胜  only the model's guess: {CHANT}", printed)
        code, printed = self.run_cli("candidates")
        self.assertIn(f"-> a meme: {AYIGU}", printed)
        self.assertIn(f"-> a meme, only the model's guess: {CHANT}", printed)
        self.assertIn("-> not a meme: a name", printed)
        self.assertIn("90% on its own", printed)
        self.assertIn("also ig正义必胜", printed)
        code, printed = self.run_cli("watching", "--json")
        self.assertEqual(sorted(v["phrase"] for v in json.loads(printed)), ["怎么翻", "神中神"])
        with mock.patch.object(judging, "_get_json", lambda path: {"models": []}):
            code, printed = self.run_cli("judge", "--again")
        self.assertEqual(code, 1)
        self.assertIn("ollama pull deepseek-r1:14b", printed)

    def test_learning_can_judge_what_it_found(self):
        self.write_run()
        found = memelearner.learn(games=["lol"], fetch=False, judge=True, quiet=True)
        self.assertTrue(found)
        self.assertIn("正义必胜", [c["phrase"] for c in found])  # sent on its own by 4 people
        self.assertTrue(all(c["judge"]["verdict"] in ("meme", "untested", "not a meme",
                                                      "watching") for c in found))

    # -- online models --------------------------------------------------------------------

    @contextlib.contextmanager
    def online(self, api, key=KEY):
        """Ask online models with the real _ask(), against a fake DeepSeek API, with key as
        the key; the FakeModel still answers for the models on this computer."""
        def ask(messages, model):
            return ASK(messages, model) if judging.online(model) else self.model(messages, model)

        with mock.patch.object(judging, "_ask", ask), \
                mock.patch.object(urllib.request, "urlopen", api), \
                mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": key}):
            yield

    def test_an_online_model_is_asked_through_its_api_with_the_key_from_the_environment(self):
        self.write_run()
        api = FakeDeepSeek(self.model)
        with self.online(api):
            verdicts = self.judge(model="deepseek/deepseek-flash")
        # The same verdicts as from Ollama, as the same answers came back
        self.assertEqual((verdicts["阿一古"]["verdict"], verdicts["阿一古"]["meaning"]),
                         ("meme", AYIGU))
        self.assertEqual(verdicts["fpx"]["verdict"], "not a meme")
        self.assertEqual(verdicts["阿一古"]["model"], "deepseek/deepseek-flash")
        # First it checks the key and the model, then it asks
        self.assertEqual(api.requests[0][0], "https://api.deepseek.com/models")
        self.assertEqual({url for url, _, _ in api.requests[1:]},
                         {"https://api.deepseek.com/chat/completions"})
        self.assertTrue(all(headers["Authorization"] == f"Bearer {KEY}"
                            for _, headers, _ in api.requests))
        chat = api.chats()[0]
        self.assertEqual(chat["model"], "deepseek-flash")  # its name at DeepSeek
        self.assertEqual(chat["response_format"], {"type": "json_object"})
        self.assertEqual(chat["thinking"], {"type": "disabled"})
        self.assertEqual(chat["messages"][0]["content"], judging.EXPLAIN)
        self.assertEqual(json.loads(chat["messages"][1]["content"]),
                         self.model.explained["阿一古"])
        answers = len(api.chats())
        self.assertEqual(dict(judging.usage["deepseek/deepseek-flash"]), {
            "calls": answers, "input": 1000 * answers, "cached": 600 * answers,
            "output": 100 * answers})
        # The key is never written down
        for path in (judging.judge_file(), surf.CANDIDATES_FILE):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn(KEY, f.read())

    def test_the_default_is_deepseek_flash_and_without_a_key_qwen3_judges_instead(self):
        self.write_run()
        self.assertEqual(judging.DEFAULT_MODEL, "deepseek/deepseek-flash")
        self.assertEqual(judging.LOCAL_MODEL, "qwen3:14b")
        with mock.patch.object(judging, "MODEL", judging.DEFAULT_MODEL), self.two_models():
            api = FakeDeepSeek(self.model)
            with self.online(api, key=""):
                code, printed = self.run_cli("judge")
            self.assertEqual(code, 0)
            self.assertEqual(api.requests, [])  # nothing is sent without a key
            self.assertIn("deepseek/deepseek-flash is an online model: put your API key in the "
                          "DEEPSEEK_API_KEY environment variable first (see the README).\nSo "
                          "qwen3:14b, the model on this computer, judges instead.\nJudging 5 "
                          "phrases with qwen3:14b ...", printed)
            self.assertIn("Judged by qwen3:14b. qwen3:14b judged instead of "
                          "deepseek/deepseek-flash, which couldn't be reached; "
                          "deepseek/deepseek-flash judges those phrases again once it can be.",
                          printed)
            self.assertNotIn("tokens", printed)  # DeepSeek wasn't asked anything
            self.assertEqual({c["judge"]["model"] for c in memelearner.candidates()},
                             {"qwen3:14b"})
            code, printed = self.run_cli("candidates")
            self.assertIn(f"-> a meme: {AYIGU}  (judged by qwen3:14b)", printed)
            # With the key, deepseek-flash judges again what qwen3:14b judged
            with self.online(api):
                verdicts = self.judge()
                code, printed = self.run_cli("judge", "--help")
        self.assertEqual({verdict["model"] for verdict in verdicts.values()},
                         {"deepseek/deepseek-flash"})
        self.assertEqual({chat["model"] for chat in api.chats()}, {"deepseek-flash"})
        self.assertIn("(defaultdeepseek/deepseek-flash;", "".join(printed.split()))  # wrapped
        self.assertIn("can'tbereached,qwen3:14bjudgesinstead", "".join(printed.split()))

    def test_when_deepseek_stops_answering_qwen3_judges_the_rest(self):
        self.write_run()
        # The model list and 阿一古's three questions are answered, then the balance runs out
        api = FakeDeepSeek(self.model, [None, None, None, None] + [402] * 10)
        with self.online(api), self.two_models():
            code, printed = self.run_cli("judge", "--model", "deepseek/deepseek-flash")
        self.assertEqual(code, 0)
        self.assertIn("deepseek/deepseek-flash: the balance has run out: top it up on the "
                      "provider's site (HTTP 402: ", printed)
        self.assertIn("So qwen3:14b, the model on this computer, judges the rest instead.",
                      printed)
        verdicts = {c["phrase"]: c["judge"] for c in memelearner.candidates()}
        self.assertEqual(verdicts["阿一古"]["model"], "deepseek/deepseek-flash")
        self.assertEqual({verdicts[phrase]["model"] for phrase in ("fpx", "怎么翻", "正义必胜", "神中神")},
                         {"qwen3:14b"})
        self.assertEqual(verdicts["fpx"]["verdict"], "not a meme")  # qwen3:14b's answer
        self.assertIn("Judged by qwen3:14b (4 phrases) and deepseek/deepseek-flash (1 phrase). "
                      "qwen3:14b judged instead of deepseek/deepseek-flash", printed)
        self.assertIn("deepseek/deepseek-flash read 3,000 tokens", printed)  # its 3 answers
        # Once DeepSeek answers again, it judges what qwen3:14b judged, and only that
        self.model.asked.clear()
        with self.online(FakeDeepSeek(self.model)), self.two_models():
            verdicts = self.judge(model="deepseek/deepseek-flash")
        self.assertEqual({verdict["model"] for verdict in verdicts.values()},
                         {"deepseek/deepseek-flash"})
        self.assertEqual({phrase for _, kind, phrase, _ in self.model.asked if kind == "explain"},
                         {"fpx", "怎么翻", "正义必胜", "神中神"})

    def test_standing_in_qwen3_keeps_deepseeks_verdicts_and_its_own(self):
        self.write_run()
        with self.online(FakeDeepSeek(self.model)), self.two_models():
            self.judge(model="deepseek/deepseek-flash")
        self.write_run(more={"吓哭了": (["吓哭了", "吓哭了吓哭了"], ["吓哭了！", "真的吓哭了"])})
        self.model.asked.clear()
        with self.online(FakeDeepSeek(self.model), key=""), self.two_models():
            verdicts = self.judge(model="deepseek/deepseek-flash")
            # Only the new phrase is judged, by qwen3:14b; deepseek-flash's verdicts stay
            self.assertEqual({(model, phrase) for model, _, phrase, _ in self.model.asked},
                             {("qwen3:14b", "吓哭了")})
            self.assertEqual(verdicts["阿一古"]["model"], "deepseek/deepseek-flash")
            self.assertEqual(verdicts["吓哭了"]["model"], "qwen3:14b")
            # Still no key: what qwen3:14b judged isn't judged again
            self.model.asked.clear()
            self.judge(model="deepseek/deepseek-flash")
            self.assertEqual(self.model.asked, [])
            # Asked to, it judges everything again
            verdicts = self.judge(model="deepseek/deepseek-flash", again=True)
        self.assertEqual({verdict["model"] for verdict in verdicts.values()}, {"qwen3:14b"})

    def test_compare_has_nobody_stand_in_for_a_model_it_cant_ask(self):
        self.write_run()
        with self.online(FakeDeepSeek(self.model), key=""), self.two_models(), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            result = judging.compare(["deepseek/deepseek-flash", "deepseek-r1:14b"], top=1)
        self.assertEqual(result["models"], ["deepseek-r1:14b"])
        self.assertIn("Leaving out deepseek/deepseek-flash: deepseek/deepseek-flash is an "
                      "online model: put your API key", printed.getvalue())
        self.assertEqual({model for model, *_ in self.model.asked}, {"deepseek-r1:14b"})

    def test_an_online_model_needs_a_key_that_works_and_a_model_its_api_has(self):
        self.write_run()
        api = FakeDeepSeek(self.model)
        with self.online(api, key=" "):  # and qwen3:14b isn't on this computer to stand in
            with self.assertRaisesRegex(memelearner.ModelUnavailable, "put your API key in "
                                        "the DEEPSEEK_API_KEY environment variable first .see "
                                        "the README.; and qwen3:14b, which judges when it "
                                        "can't be reached, can't be asked either: the model "
                                        "qwen3:14b isn't downloaded: ollama pull qwen3:14b"):
                self.judge(model="deepseek/deepseek-flash")
        self.assertEqual(api.requests, [])  # nothing is sent without a key
        for failures, said in (([401], "the API key in DEEPSEEK_API_KEY was refused"),
                               ([None, 402], "the balance has run out"),
                               ([503] * 4, "api.deepseek.com is busy .HTTP 503: .*asked 4 "
                                           "times")):
            with self.online(FakeDeepSeek(self.model, failures)):
                with self.assertRaisesRegex(memelearner.ModelUnavailable, said):
                    self.judge(model="deepseek/deepseek-flash")
        with self.online(FakeDeepSeek(self.model)):
            with self.assertRaisesRegex(memelearner.ModelUnavailable, "has no model deepseek-v9; "
                                        "it has deepseek-flash, deepseek-v4-pro"):
                self.judge(model="deepseek/deepseek-v9")
        # A DeepSeek name without the provider is an Ollama model that isn't there
        with self.assertRaisesRegex(memelearner.ModelUnavailable, "ollama pull deepseek-flash "
                                    r"\(or, for DeepSeek's online model, --model "
                                    r"deepseek/deepseek-flash\)"):
            self.judge(model="deepseek-flash")
        self.assertEqual(self.model.calls, 0)

    def test_a_busy_online_model_or_a_blank_answer_is_asked_again(self):
        self.write_run()
        # The model list: busy once; the first question: busy, then a blank answer
        api = FakeDeepSeek(self.model, [503, None, 429, "blank"])
        with self.online(api):
            verdicts = self.judge(model="deepseek/deepseek-flash")
        self.assertEqual(verdicts["阿一古"]["verdict"], "meme")
        self.assertEqual(len(api.requests), 2 + 3 + self.model.calls - 1)
        # What its content filter turns down isn't asked again: it would be turned down again
        api = FakeDeepSeek(self.model, [None, "filtered"])
        with self.online(api):
            verdicts = self.judge(model="deepseek/deepseek-flash", again=True)
        self.assertEqual((verdicts["阿一古"]["verdict"], verdicts["阿一古"]["kind"]),
                         ("watching", "unclear"))
        self.assertEqual(verdicts["fpx"]["verdict"], "not a meme")
        self.assertEqual(len(api.chats()), 1 + 1 + 3 + 1 + 1)  # 阿一古 once, then as before

    def test_an_api_that_turns_json_mode_down_is_asked_without_it(self):
        self.write_run()
        api = FakeDeepSeek(self.model, [None, 400])
        with self.online(api):
            verdicts = self.judge(model="deepseek/deepseek-flash")
        self.assertEqual(verdicts["阿一古"]["verdict"], "meme")
        chats = api.chats()
        self.assertIn("response_format", chats[0])
        self.assertTrue(all("response_format" not in chat for chat in chats[1:]))

    def test_judging_with_an_online_model_says_how_many_tokens_it_used(self):
        self.write_run()
        with self.online(FakeDeepSeek(self.model)):
            code, printed = self.run_cli("judge", "--model", "deepseek/deepseek-flash")
        self.assertEqual(code, 0)
        self.assertIn(f"meme        阿一古  {AYIGU}", printed)
        answers = self.model.calls
        self.assertIn(f"deepseek/deepseek-flash read {1000 * answers:,} tokens "
                      f"({600 * answers:,} of them cached, which cost less) and wrote "
                      f"{100 * answers:,}, in {answers} answers.", printed)

    # -- comparing models -----------------------------------------------------------------

    def two_models(self):
        return mock.patch.object(judging, "_get_json", lambda path: {"models": [
            {"name": "deepseek-r1:14b"}, {"name": "qwen3:14b"}]})

    def test_compare_asks_each_model_about_the_same_lines_and_leaves_the_verdicts_alone(self):
        self.write_run()
        self.judge()  # judge.json and the candidates' verdicts, from deepseek-r1:14b
        kept = {}
        for path in (judging.judge_file(), surf.CANDIDATES_FILE):
            with open(path, encoding="utf-8") as f:
                kept[path] = f.read()
        self.model.asked.clear()
        self.model.answers_for["qwen3:14b"] = {"阿一古": {"kind": "everyday", "why": "就是感叹"}}
        with self.two_models(), contextlib.redirect_stdout(io.StringIO()) as printed:
            result = judging.compare(["deepseek-r1:14b", "qwen3:14b", "llama9:70b",
                                      "qwen3:14b"])
        self.assertIn("Leaving out llama9:70b: the model llama9:70b isn't downloaded",
                      printed.getvalue())
        self.assertEqual(result["models"], ["deepseek-r1:14b", "qwen3:14b"])
        # One model after the other, each about every phrase, from the same lines
        self.assertEqual([model for model, _ in itertools.groupby(m for m, *_ in self.model.asked)],
                         ["deepseek-r1:14b", "qwen3:14b"])
        questions = collections.defaultdict(dict)
        for model, kind, phrase, question in self.model.asked:
            questions[model][(kind, phrase)] = question
        self.assertEqual(len([k for k in questions["qwen3:14b"] if k[0] == "explain"]), 5)
        for (kind, phrase), question in questions["qwen3:14b"].items():
            self.assertEqual(question, questions["deepseek-r1:14b"][(kind, phrase)])
        verdicts = result["verdicts"]
        self.assertEqual(verdicts["deepseek-r1:14b"]["lol:阿一古"]["verdict"], "meme")
        self.assertEqual(verdicts["qwen3:14b"]["lol:阿一古"]["verdict"], "not a meme")
        self.assertEqual(result["stats"]["qwen3:14b"]["calls"], 0)  # Ollama's count; faked here
        # judge's verdicts are as they were
        for path, text in kept.items():
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), text)
        self.assertEqual(surf._load_json(judging.comparison_file(), {})["models"],
                         ["deepseek-r1:14b", "qwen3:14b"])
        with open(judging.comparison_file("md"), encoding="utf-8") as f:
            report = f.read()
        self.assertIn("| deepseek-r1:14b | 1 | 1 | 1 | 2 |", report)
        self.assertIn("| qwen3:14b | 0 | 1 | 2 | 2 |", report)
        self.assertIn("The models call 1 of the 5 phrases different kinds of phrase", report)
        self.assertIn("### 阿一古 ≠", report)
        self.assertIn("### fpx\n", report)
        self.assertIn(f"- **deepseek-r1:14b**: meme, {AYIGU} / a streamer's catchphrase  "
                      "(blind test: 3 of 4 lines)", report)
        self.assertIn("- **qwen3:14b**: not a meme, an everyday word: 就是感叹", report)
        self.assertIn("5 people send it on its own (90% of those who use it), in 2 videos; "
                      "also ig正义必胜", report)

    def test_the_command_line_compares_the_top_phrases_and_keeps_them_when_a_model_stops(self):
        self.write_run()
        self.model.stop_after["qwen3:14b"] = 3  # 阿一古: explained, labeled and tested
        with self.two_models():
            code, printed = self.run_cli("compare", "deepseek-r1:14b", "qwen3:14b", "--top", "3")
        self.assertEqual(code, 0)
        self.assertIn("Judging 3 phrases with deepseek-r1:14b, qwen3:14b", printed)
        self.assertIn("qwen3:14b stopped answering: Ollama answered 500", printed)
        self.assertIn(f"side by side: {judging.comparison_file('md')}", printed)
        result = surf._load_json(judging.comparison_file(), {})
        self.assertEqual([c["phrase"] for c in result["candidates"]], ["阿一古", "fpx", "怎么翻"])
        self.assertEqual(len(result["verdicts"]["deepseek-r1:14b"]), 3)
        self.assertEqual(list(result["verdicts"]["qwen3:14b"]), ["lol:阿一古"])  # before it stopped
        with open(judging.comparison_file("md"), encoding="utf-8") as f:
            self.assertIn("qwen3:14b stopped answering: Ollama answered 500", f.read())
        code, printed = self.run_cli("compare", "llama9:70b")
        self.assertEqual(code, "Couldn't compare: none of the models can be asked.")
        self.assertIn("Leaving out llama9:70b", printed)

    def test_compare_can_add_models_to_the_last_comparison_of_the_same_phrases(self):
        self.write_run()
        with self.two_models():
            self.run_cli("compare", "deepseek-r1:14b")
            self.model.asked.clear()
            code, printed = self.run_cli("compare", "qwen3:14b", "--add")
        self.assertEqual({model for model, *_ in self.model.asked}, {"qwen3:14b"})
        result = surf._load_json(judging.comparison_file(), {})
        self.assertEqual(result["models"], ["deepseek-r1:14b", "qwen3:14b"])
        self.assertEqual(len(result["verdicts"]["deepseek-r1:14b"]), 5)
        self.assertIn("deepseek-r1:14b", printed.split("minutes")[1])  # in the summary too
        with open(judging.comparison_file("md"), encoding="utf-8") as f:
            self.assertIn("# The judge with 2 models, side by side", f.read())
        # Other phrases: a new comparison
        with self.two_models():
            code, printed = self.run_cli("compare", "qwen3:14b", "--add", "--top", "2")
        self.assertIn("The last comparison was of other phrases, so it isn't kept.", printed)
        self.assertEqual(surf._load_json(judging.comparison_file(), {})["models"], ["qwen3:14b"])

    def test_a_stopped_comparison_carries_on_where_it_stopped_and_windows_stays_awake(self):
        self.write_run()
        self.model.stop_after["qwen3:14b"] = 4  # 阿一古's 3 questions and fpx's
        self.model.stop_error = KeyboardInterrupt()  # the run is stopped, or the computer is
        with self.two_models():
            code, printed = self.run_cli("compare", "deepseek-r1:14b", "qwen3:14b")
        self.assertIn("Stopped. What was judged so far is in", str(code))
        self.assertEqual(self.awake, [judging.STAY_AWAKE, judging.MAY_SLEEP])
        saved = surf._load_json(judging.comparison_file(), {})
        self.assertEqual(len(saved["verdicts"]["deepseek-r1:14b"]), 5)
        self.assertEqual(list(saved["verdicts"]["qwen3:14b"]), ["lol:阿一古", "lol:fpx"])
        # Again with --add: deepseek-r1:14b has judged them all, and qwen3:14b carries on
        self.model.asked.clear()
        self.model.stop_after.clear()
        with self.two_models():
            code, printed = self.run_cli("compare", "deepseek-r1:14b", "qwen3:14b", "--add")
        self.assertEqual(code, 0)
        self.assertIn("qwen3:14b: 2 phrases judged before, 3 to go", printed)
        self.assertEqual({(model, phrase) for model, kind, phrase, _ in self.model.asked
                          if kind == "explain"},
                         {("qwen3:14b", phrase) for phrase in ("怎么翻", "正义必胜", "神中神")})
        saved = surf._load_json(judging.comparison_file(), {})
        self.assertEqual(saved["models"], ["deepseek-r1:14b", "qwen3:14b"])
        self.assertEqual(len(saved["verdicts"]["qwen3:14b"]), 5)
        self.assertNotIn("stopped", saved["stats"]["qwen3:14b"])

    def test_judging_keeps_windows_awake_until_it_is_done(self):
        self.write_run()
        self.run_cli("judge")
        self.assertEqual(self.awake, [judging.STAY_AWAKE, judging.MAY_SLEEP])

    def test_compare_works_with_online_models_too(self):
        self.write_run()
        with self.online(FakeDeepSeek(self.model)), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            result = judging.compare(["deepseek/deepseek-flash", "deepseek/deepseek-v4-pro"],
                                     top=2)
        self.assertEqual(result["models"], ["deepseek/deepseek-flash", "deepseek/deepseek-v4-pro"])
        stats = result["stats"]["deepseek/deepseek-v4-pro"]
        self.assertEqual((stats["calls"], stats["input"], stats["cached"], stats["output"]),
                         (4, 4000, 2400, 400))  # 阿一古 explained, labeled, tested; fpx explained
        self.assertIn("deepseek/deepseek-v4-pro read 4,000 tokens", printed.getvalue())



class FakeOllama:
    """Stands in for urllib.request.urlopen when a local model is asked through Ollama's
    /api/chat: the first answers are failures ("loop": Ollama stopped the model for writing the
    same token over and over, or what else Ollama says), then reply."""

    def __init__(self, failures=(), reply='{"kind": "meme"}'):
        self.failures, self.reply, self.bodies = list(failures), reply, []

    def __call__(self, request, timeout=None):
        self.bodies.append(json.loads(request.data.decode("utf-8")))
        failure = self.failures.pop(0) if self.failures else None
        if failure:
            said = {"loop": "prediction aborted, token repeat limit reached"}.get(failure, failure)
            raise urllib.error.HTTPError(request.full_url, 500, "Internal Server Error", {},
                                         io.BytesIO(json.dumps({"error": said}).encode()))
        return io.BytesIO(json.dumps({"message": {"content": self.reply},
                                      "prompt_eval_count": 900, "eval_count": 40}).encode())


class OllamaTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(judging, "usage", collections.defaultdict(collections.Counter))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_model_that_repeats_itself_is_asked_once_more_the_way_qwen_advises(self):
        ollama = FakeOllama(["loop"])
        with mock.patch.object(urllib.request, "urlopen", ollama):
            reply = judging._ask_ollama([{"role": "user", "content": "1比1"}], "qwen3.5:9b")
        self.assertEqual(reply, '{"kind": "meme"}')
        first, again = (body["options"] for body in ollama.bodies)
        self.assertEqual(first, {"temperature": judging.TEMPERATURE, "num_ctx": judging.CONTEXT})
        self.assertEqual(again, dict(judging.UNLOOP, num_ctx=judging.CONTEXT))
        self.assertEqual(judging.usage["qwen3.5:9b"]["looped"], 0)

    def test_an_answer_can_be_held_to_a_schema_without_a_penalty_for_repeating_labels(self):
        ollama, schema = FakeOllama(), {"type": "object"}
        with mock.patch.object(urllib.request, "urlopen", ollama):
            judging._ask([], "qwen3.5:9b", tokens=500, schema=schema)
        self.assertEqual(ollama.bodies[0]["format"], schema)
        self.assertEqual(ollama.bodies[0]["options"], {
            "temperature": judging.TEMPERATURE, "num_ctx": judging.LONG_CONTEXT,
            "num_predict": 500, "presence_penalty": 0})

    def test_repeating_itself_again_leaves_the_question_unanswered_not_the_run_stopped(self):
        ollama = FakeOllama(["loop", "loop"])
        with mock.patch.object(urllib.request, "urlopen", ollama):
            self.assertEqual(judging._answer("说明", {"phrase": "1比1"}, "qwen3.5:9b"), {})
        self.assertEqual(len(ollama.bodies), 2)
        self.assertEqual(judging.usage["qwen3.5:9b"]["looped"], 1)
        # Any other failure still means the model can't be asked
        with mock.patch.object(urllib.request, "urlopen",
                               FakeOllama(["loop", "model runner has unexpectedly stopped"])), \
                self.assertRaises(judging.ModelUnavailable):
            judging._ask_ollama([], "qwen3.5:9b")


class AwakeTest(unittest.TestCase):
    def test_telling_windows_to_stay_awake_works_and_does_nothing_elsewhere(self):
        # On Windows (as on GitHub's Windows runner) this really calls Windows
        judging._execution_state(judging.STAY_AWAKE)
        judging._execution_state(judging.MAY_SLEEP)
        with judging.awake():
            pass


if __name__ == "__main__":
    unittest.main()
