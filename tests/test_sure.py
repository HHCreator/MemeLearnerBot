"""Offline tests for the bot deciding the rows it is sure of (sure.py): what it learns from
your decisions, how far it may go, the spot checks, and the report's folded part of the
rows it decided. A fake model judges, as in test_review.py."""

import contextlib
import io
import json
import random
import time
import unittest
from unittest import mock

from memelearner import cli, decisions, exam, review, store, sure, surf
from tests import test_judge, test_review


def fact(**changes):
    """facts() of a phrase, as sure.facts() gives them, with changes."""
    found = sure.facts({"verdict": "meme", "kind": "meme", "meaning": "主播的口头禅"},
                       people=5, told=["video"])
    found.update(changes)
    return found


def model(high=0.99, low=0.01, made="2026-12-19 00:00:00", weights=None):
    """A model that adds a LoL meme whose meaning passed its test and turns a name down."""
    if weights is None:
        weights = [0.0] * len(sure.NAMES)
        weights[sure.NAMES.index("group 0")] = 8.0
        weights[sure.NAMES.index("group 4")] = -8.0
    return {"version": sure.VERSION, "made": made, "folders": [surf.SURF_DIR],
            "names": sure.NAMES, "learned": 40, "weights": weights, "words": {},
            "games": {"lol": {"high": high, "low": low, "add": {"n": 20, "right": 20},
                              "not": {"n": 20, "right": 20}, "asked": 0, "checked": 40}}}


def made_where(keys, spots=()):
    """A "made" for model() under which spot() picks exactly the keys in spots."""
    for n in range(10000):
        made = f"2026-12-19 00:00:{n}"
        if all(sure.spot(key, {"made": made}) == (key in spots) for key in keys):
            return made
    raise AssertionError("no such time")


def record(key, decision, said, by="you", bot=None):
    """A decision log record of a decision and what the judge said."""
    return {"version": decisions.VERSION, "done": "2026-12-19 00:00", "by": by, "key": key,
            "game": key.partition(":")[0], "phrase": key.partition(":")[2], "said": said,
            "told": [],
            "people": 5, "decision": decision, "mark": "", "note": "", "bot": bot}


MEME = {"verdict": "meme", "kind": "meme", "meaning": "a meme", "guess": False}
NAME = {"verdict": "not a meme", "kind": "name", "meaning": "", "guess": False}


class LearningTest(unittest.TestCase):
    def test_what_a_verdict_says_becomes_numbers_in_the_order_of_the_names(self):
        x = sure.features(fact(), {})
        self.assertEqual(len(x), len(sure.NAMES))
        named = dict(zip(sure.NAMES, x))
        self.assertEqual((named["bias"], named["group 0"], named["group 4"], named["kind meme"],
                          named["explained"], named["shape"]), (1, 1, 0, 1, 1, 0))
        self.assertEqual(sure.features(fact(shape="template"), {})[-1], 1)
        self.assertEqual(fact(kind="name", verdict="not a meme")["group"], 0)  # as given
        self.assertEqual(sure.facts(NAME)["group"], 4)
        self.assertEqual(sure.facts(dict(MEME, verdict="untested", guess=True))["group"], 2)

    def test_it_learns_to_tell_your_adds_from_what_you_turned_down(self):
        examples = [(sure.features(sure.facts(MEME), {}), 1)] * 40 + \
            [(sure.features(sure.facts(NAME), {}), 0)] * 40 + \
            [(sure.features(sure.facts(MEME), {}), 0)] * 2  # you turned two memes down too
        weights = sure.train(examples)
        self.assertEqual(len(weights), len(sure.NAMES))
        meme = sure._chance(weights, sure.features(sure.facts(MEME), {}))
        name = sure._chance(weights, sure.features(sure.facts(NAME), {}))
        self.assertGreater(meme, 0.85)
        self.assertLess(name, 0.1)

    def test_it_reads_the_judges_words_for_what_you_add_and_turn_down(self):
        # the judge calls them all memes; its reasons tell which ones you add
        said = lambda why: sure.facts(dict(MEME, meaning="", why=why))
        found = [(f"lol:梗{n}", said(f"第{n}个，带调侃意味"), 1) for n in range(30)] + \
            [(f"lol:加油{n}", said(f"第{n}个，只是普通的加油"), 0) for n in range(30)]
        weights, table = sure.learn(found)
        chance = lambda why: sure._chance(weights, sure.features(said(why), table))
        self.assertGreater(chance("大家在调侃他"), 0.8)
        self.assertLess(chance("普通的口号"), 0.2)
        self.assertGreater(table["调侃"], 0)
        self.assertLess(table["普通"], 0)
        self.assertEqual(sure.leaning("", table), 0)
        self.assertEqual(sure.leaning("xyz", table), 0)
        rare = [("lol:一", said("罕见"), 1), ("lol:二", said("罕见"), 1)]
        self.assertNotIn("罕见", sure.leanings(found + rare))  # in fewer than SEEN phrases
        self.assertIn("罕见", sure.leanings(found + rare + [("lol:三", said("罕见"), 0)]))
        record_ = record("lol:阿一古", exam.ADD, dict(MEME, why="大家在调侃他"))
        self.assertEqual(sure.of_record(record_)["words"], "大家在调侃他\na meme")

    def test_words_that_say_nothing_about_your_decisions_arent_trusted(self):
        # each reason has words of its own and some others share by chance: read by a table
        # that knows the phrase they lean to your decision, by one that doesn't they don't
        rnd = random.Random(1)
        words = [chr(0x4e00 + n) for n in range(120)]
        found = [(f"lol:说法{n}", sure.facts(dict(MEME, why="".join(rnd.sample(words, 12)))),
                  rnd.randrange(2)) for n in range(200)]
        table = sure.leanings(found)
        knows = [(sure.leaning(fact["words"], table), label) for _, fact, label in found]
        self.assertGreater(sum((lean > 0) == bool(label) for lean, label in knows), 140)
        where = sure.NAMES.index("the judge's words")
        naive = sure.train([(sure.features(fact, table), label) for _, fact, label in found])
        weights, _ = sure.learn(found)
        self.assertGreater(naive[where], 3)
        self.assertLess(weights[where], 1)

    def test_it_decides_only_as_far_as_it_was_right_on_enough_phrases(self):
        adds = [(0.99 - n / 1000, 0, exam.ADD) for n in range(40)]
        adds[5] = (adds[5][0], 0, exam.NOT)  # one of 40 wrong: (39 + 1) / 42 >= TARGET
        lows = [(0.01 + n / 1000, 4, exam.NOT) for n in range(19)]  # too few to go by
        middle = [(0.5, 3, exam.ADD), (0.5, 3, exam.NOT)]
        guesses = [(0.995, 2, exam.ADD)] * 5  # sure, but a guess: never added by itself
        found = sure.thresholds(adds + lows + middle + guesses)
        self.assertEqual(found["add"], {"n": 40, "right": 39})
        self.assertAlmostEqual(found["high"], adds[-1][0])
        self.assertEqual((found["low"], found["not"]), (None, {"n": 0, "right": 0}))
        self.assertEqual(found["asked"], len(lows) + 2 + 5)
        three_wrong = [(p, g, exam.NOT if n in (3, 9, 15) else d)
                       for n, (p, g, d) in enumerate(adds)]
        self.assertIsNone(sure.thresholds(three_wrong)["high"])  # (37 + 1) / 42 < TARGET
        found = sure.thresholds(adds + [(0.01, 4, exam.NOT)] * 20)
        self.assertEqual((found["low"], found["not"]), (0.01, {"n": 20, "right": 20}))

    def test_it_asks_about_templates_copypasta_and_what_it_isnt_sure_of(self):
        def decide(fact, model=model(), game="lol"):
            return sure.decide(fact, model, game)[0]
        self.assertEqual(decide(fact()), exam.ADD)
        self.assertEqual(decide(fact(shape="template")), "")
        self.assertEqual(decide(fact(shape="copypasta")), "")
        unjudged = dict(sure.facts({}), group=5)
        self.assertEqual(decide(unjudged, model(low=0.99)), "")
        self.assertEqual(decide(sure.facts(NAME)), exam.NOT)
        self.assertEqual(decide(sure.facts(dict(MEME, verdict="watching"))), "")
        self.assertEqual(decide(fact(), model(high=None)), "")
        self.assertEqual(decide(fact(), game="dota2"), "")  # it wasn't checked in this one
        self.assertEqual(sure.decide(fact(), None, "lol"), ("", None))
        self.assertEqual(sure.decide(fact(), dict(model(), weights=None), "lol"), ("", None))

    def test_a_tenth_of_what_it_decides_goes_to_you_and_stays_so_until_it_learns_again(self):
        keys = [f"lol:梗{n}" for n in range(3000)]
        first = {key for key in keys if sure.spot(key, {"made": "a"})}
        self.assertAlmostEqual(len(first) / len(keys), sure.SPOT_SHARE, delta=0.02)
        self.assertEqual(first, {key for key in keys if sure.spot(key, {"made": "a"})})
        self.assertNotEqual(first, {key for key in keys if sure.spot(key, {"made": "b"})})

    def test_while_its_spot_checks_are_too_often_wrong_you_decide_all_as_checks(self):
        spot = lambda decision: {"decision": decision, "p": 0.99, "spot": True}
        right = [record(f"lol:a{n}", exam.ADD, MEME, bot=spot(exam.ADD)) for n in range(12)]
        wrong = [record(f"lol:b{n}", exam.NOT, MEME, bot=spot(exam.ADD)) for n in range(3)]
        self.assertFalse(sure.spot_checks(right)["paused"])
        checks = sure.spot_checks(right[:9] + wrong)
        self.assertEqual((checks["checked"], checks["right"], checks["paused"]), (12, 9, True))
        self.assertFalse(sure.spot_checks(right[:6] + wrong)["paused"])  # 9: too few yet
        theirs = [dict(r, by="bot") for r in wrong * 4]  # its own decisions aren't checks
        overruled = [dict(r, bot=dict(r["bot"], spot=False)) for r in wrong * 4]  # nor these
        self.assertEqual(sure.spot_checks(right + theirs + overruled)["checked"], 12)
        rows = [{"key": "lol:阿一古", **MEME, "people": 5, "told": [], "learned": None,
                 "asked": None, "shape": ""}]
        counted = sure.mark(rows, model(), right[:9] + wrong)  # all it would decide: checks
        self.assertEqual((counted["paused"], counted["decided"], counted["spot"]), (True, 0, 1))
        self.assertEqual((rows[0]["bot"]["decision"], rows[0]["bot"]["spot"]), (exam.ADD, True))


class BuildTest(unittest.TestCase):
    def setUp(self):
        test_judge.JudgeTest.setUp(self)  # a folder of its own

    def test_it_learns_from_your_decisions_and_is_checked_on_them(self):
        log = []
        for n in range(150):  # memes added, names turned down, and three names added
            meme = n % 2 == 0
            decision = exam.ADD if meme or n % 50 == 1 else exam.NOT
            log.append(record(f"lol:说法{n}", decision, MEME if meme else NAME))
        log.append(record("lol:说法0", exam.NOT, MEME, by="bot"))  # its own: not learned from
        empty = {"memes": {}, "rejected": {}}
        found = sure.examples(data=empty, log=log)
        self.assertEqual(len(found), 150)
        self.assertEqual(dict((key, label) for key, _, label in found)["lol:说法0"], 1)
        built = sure.build(data=empty, log=log)
        self.assertEqual((built["learned"], list(built["games"])), (150, ["lol"]))
        lol = built["games"]["lol"]
        self.assertEqual(lol["checked"], 150)
        self.assertEqual(lol["checked"], lol["add"]["n"] + lol["not"]["n"] + lol["asked"])
        self.assertEqual(lol["add"], {"n": 75, "right": 75})
        for part in ("add", "not"):
            if lol[part]["n"]:
                self.assertGreaterEqual((lol[part]["right"] + 1) / (lol[part]["n"] + 2),
                                        sure.TARGET)
        self.assertEqual(sure.load(), built)
        lines = "\n".join(sure.described(built))
        self.assertIn("Learned from 150 of your decisions", lines)
        self.assertIn("lol, 150 decisions:\n  Add by itself", lines)

    def test_each_game_is_checked_apart(self):
        # in LoL you turn names down; in Valorant half of them are memes to you, and in Dota
        # you have decided only a few: it asks about names there, and about all of Dota
        log = []
        for n in range(60):
            log.append(record(f"lol:梗{n}", exam.ADD, MEME))
            log.append(record(f"lol:名字{n}", exam.NOT, NAME))
        for n in range(30):
            log.append(record(f"valorant:瓦梗{n}", exam.ADD, MEME))
            log.append(record(f"valorant:瓦名{n}", exam.NOT if n % 2 else exam.ADD, NAME))
        log += [record(f"dota2:刀梗{n}", exam.ADD, MEME) for n in range(5)]
        built = sure.build(data={"memes": {}, "rejected": {}}, log=log)
        self.assertEqual({game: limits["checked"] for game, limits in built["games"].items()},
                         {"lol": 120, "valorant": 60, "dota2": 5})
        meme, name = sure.facts(MEME, people=5), sure.facts(NAME, people=5)
        self.assertEqual({(game, what): sure.decide(said, built, game)[0]
                          for game in ("lol", "valorant", "dota2", "cs2")
                          for what, said in (("meme", meme), ("name", name))},
                         {("lol", "meme"): exam.ADD, ("lol", "name"): exam.NOT,
                          ("valorant", "meme"): exam.ADD, ("valorant", "name"): "",
                          ("dota2", "meme"): "", ("dota2", "name"): "",
                          ("cs2", "meme"): "", ("cs2", "name"): ""})

    def test_a_decision_is_checked_by_what_the_others_teach(self):
        found = [(f"lol:名字{n}", sure.facts(NAME), 0) for n in range(40)] + \
            [(f"lol:梗{n}", sure.facts(MEME), 1) for n in range(40)]
        odd = sure.facts({"verdict": "watching", "kind": "unclear", "meaning": ""})
        found += [("lol:这是哪条", odd, 1), ("valorant:这是哪条", odd, 1)]  # in two games
        scored = sure.checked(found)
        self.assertEqual({game: len(seen) for game, seen in scored.items()},
                         {"lol": 81, "valorant": 1})
        weights, table = sure.learn(found)
        seen_it = sure._chance(weights, sure.features(odd, table))
        (chance, fact, decision), = scored["valorant"]
        self.assertEqual((fact, decision), (odd, exam.ADD))
        self.assertLess(chance, seen_it - 0.1)  # neither of the two taught it the other

    def test_it_learns_again_from_the_folders_it_had_even_from_an_older_file(self):
        surf._save_json(sure.sure_file(), {"version": 1, "weights": None,
                                           "folders": [surf.SURF_DIR, "/no/such/folder"]})
        self.assertIsNone(sure.load())
        with mock.patch.object(sure, "build") as build:
            sure.again()
        build.assert_called_once_with([surf.SURF_DIR])

    def test_with_too_few_decisions_it_decides_nothing_and_says_so(self):
        built = sure.build(data={"memes": {}, "rejected": {}},
                           log=[record("lol:阿一古", exam.ADD, MEME)])
        self.assertIsNone(built["weights"])
        self.assertIn("decides nothing by itself yet", sure.described(built)[0])
        self.assertEqual(built["games"], {})
        self.assertEqual(sure.decide(fact(), built, "lol"), ("", None))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["sure"])
        self.assertIn("Too few decisions to learn from", printed.getvalue())
        self.assertIn("sure.json", printed.getvalue())


class StoreTest(unittest.TestCase):
    def setUp(self):
        test_judge.JudgeTest.setUp(self)

    def test_what_the_bot_learns_by_itself_is_marked_and_never_taken_for_yours(self):
        store.accept("超威同意了", "Chovy 同意了", variants=["chovy同意了"])
        store.accept("超威同意了", variants=["ruler同意了"], by="bot")  # a variant it added
        store.accept("阿一古", "主播的口头禅", variants=["阿一古古"], by="bot")  # a meme it added
        store.reject("fpx", "not a meme (decided by the bot)", by="bot")
        store.reject("神中神", "an everyday phrase")
        data = store.load()
        chovy, ayigu = data["memes"]["超威同意了"], data["memes"]["阿一古"]
        self.assertEqual((chovy.get("by"), chovy["bot_variants"]), (None, ["ruler同意了"]))
        self.assertEqual((ayigu["by"], ayigu.get("bot_variants")), ("bot", None))
        self.assertEqual(data["rejected"]["fpx"]["by"], "bot")
        self.assertNotIn("by", data["rejected"]["神中神"])
        decided = {phrase: exam.decision_of(phrase, data)[0] for phrase in
                   ["超威同意了", "chovy同意了", "ruler同意了", "阿一古", "阿一古古", "fpx", "神中神"]}
        self.assertEqual(decided, {"超威同意了": exam.ADD, "chovy同意了": exam.ADD,
                                   "ruler同意了": None, "阿一古": None, "阿一古古": None,
                                   "fpx": None, "神中神": exam.NOT})
        self.assertEqual(list(chovy).index("bot_variants"), list(chovy).index("variants") + 1)
        # you deciding a phrase takes its mark off, and only its own
        store.accept("超威同意了", note="also 大超同意了")
        self.assertEqual(store.load()["memes"]["超威同意了"]["bot_variants"], ["ruler同意了"])
        store.accept("ruler同意了")
        self.assertNotIn("bot_variants", store.load()["memes"]["超威同意了"])
        store.accept("阿一古", variants=["阿一古啊"], by="bot")
        store.accept("阿一古古", note="你说了算")  # it and its meme are yours now, 阿一古啊 not
        ayigu = store.load()["memes"]["阿一古"]
        self.assertEqual((ayigu.get("by"), ayigu.get("bot_variants")), (None, ["阿一古啊"]))

    def test_a_variant_moving_or_a_meme_joining_keeps_whose_decision_it_was(self):
        store.accept("超威同意了", "Chovy 同意了")
        store.accept("大超同意了", "Chovy 同意了", by="bot")
        store.accept("超威同意了", variants=["大超同意了"])  # learned before: it stays the bot's
        self.assertEqual(store.load()["memes"]["超威同意了"]["bot_variants"], ["大超同意了"])
        store.reject("大超同意了", "not this meme")
        self.assertNotIn("bot_variants", store.load()["memes"]["超威同意了"])


class ReportTest(unittest.TestCase):
    write_run = test_judge.JudgeTest.write_run
    judge = test_judge.JudgeTest.judge
    setUp = test_review.ReviewTest.setUp  # 阿一古 passed its test, fpx a name

    def keep(self, made):
        surf._save_json(sure.sure_file(), model(made=made))

    def test_the_bots_rows_are_folded_apart_and_done_learns_them_as_its_own(self):
        self.keep(made_where(["lol:阿一古", "lol:fpx"]))
        rows = review.rows()
        bots = {row["key"]: row.get("bot") for row in rows}
        self.assertEqual(bots["lol:阿一古"]["decision"], exam.ADD)
        self.assertEqual(bots["lol:fpx"]["decision"], exam.NOT)
        self.assertEqual({key for key, bot in bots.items() if bot}, {"lol:阿一古", "lol:fpx"})
        html = review.page(rows, review.chosen(rows), "token123")
        start = html.index('<script type="application/json" id="data">') + 42
        data = json.loads(html[start:html.index("</script>", start)])
        self.assertEqual((data["sure"]["decided"], data["sure"]["spot"]), (2, 0))
        shown = {row["key"]: row["bot"] for row in data["rows"]}
        self.assertEqual(shown["lol:阿一古"]["decision"], exam.ADD)
        self.assertIsNone(shown["lol:正义必胜"])
        review.choose(rows, "lol:正义必胜", "decision", "Not a meme")
        result = review.finish(rows)
        self.assertEqual([(a["phrase"], a.get("by")) for a in result["added"]], [("阿一古", "bot")])
        self.assertEqual({r["phrase"]: r.get("by") for r in result["rejected"]},
                         {"fpx": "bot", "正义必胜": None})
        data = store.load()
        self.assertEqual(data["memes"]["阿一古"]["by"], "bot")
        self.assertEqual(data["memes"]["阿一古"]["meaning"], test_judge.AYIGU)
        today = time.strftime("%Y-%m-%d")
        self.assertEqual(data["rejected"]["fpx"],
                         {"reason": sure.BOT_REASON.format(today), "date": today, "by": "bot"})
        logged = {r["key"]: r for r in decisions.load()}
        self.assertEqual((logged["lol:阿一古"]["by"], logged["lol:阿一古"]["decision"]),
                         ("bot", exam.ADD))
        self.assertEqual(logged["lol:fpx"]["bot"]["spot"], False)
        self.assertEqual((logged["lol:正义必胜"]["by"], logged["lol:正义必胜"]["bot"]),
                         ("you", None))
        self.assertEqual([pair["phrase"] for pair in exam.past()], ["正义必胜"])  # yours only
        self.assertNotIn("lol:阿一古", [key for key, _, _ in sure.examples()])
        self.assertIn("model", result["sure"])  # it learned again: from too few, nothing
        self.assertIsNone(result["sure"]["model"]["weights"])
        printed = "\n".join(review.summary(result))
        self.assertIn("decided by the bot", printed)
        self.assertIn("decides nothing by itself yet", printed)

    def test_your_decision_wins_and_a_spot_check_is_yours_without_seeing_the_bots(self):
        self.keep(made_where(["lol:阿一古", "lol:fpx"], spots=["lol:阿一古"]))
        rows = review.rows()
        html = review.page(rows, review.chosen(rows), "token123")
        start = html.index('<script type="application/json" id="data">') + 42
        data = json.loads(html[start:html.index("</script>", start)])
        self.assertEqual((data["sure"]["decided"], data["sure"]["spot"]), (1, 1))
        self.assertIsNone({row["key"]: row["bot"] for row in data["rows"]}["lol:阿一古"])
        review.choose(rows, "lol:阿一古", "decision", "Add")  # the spot check: as it would
        review.choose(rows, "lol:fpx", "decision", "Not sure yet")  # you overrule it
        result = review.finish(rows)
        self.assertEqual([(a["phrase"], a.get("by")) for a in result["added"]], [("阿一古", None)])
        self.assertNotIn("by", store.load()["memes"]["阿一古"])
        self.assertIn({"phrase": "fpx", "decision": "Not sure yet"}, result["left"])
        logged = {r["key"]: r for r in decisions.load()}
        self.assertEqual((logged["lol:阿一古"]["by"], logged["lol:阿一古"]["bot"]["spot"]),
                         ("you", True))
        self.assertEqual((logged["lol:fpx"]["by"], logged["lol:fpx"]["bot"]["decision"]),
                         ("you", exam.NOT))
        checks = sure.spot_checks()
        self.assertEqual((checks["checked"], checks["right"]), (1, 1))
        self.assertEqual(exam.decision_of("阿一古", store.load())[0], exam.ADD)


if __name__ == "__main__":
    unittest.main()
