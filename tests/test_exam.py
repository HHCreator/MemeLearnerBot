"""Offline tests for the exam (exam.py): what the judge said against what you decided, and
the exam's questions asked again. A fake model judges, as in test_judge.py."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from memelearner import cli, decisions, exam, judging, review, store, surf
from tests import test_judge


class ExamTest(unittest.TestCase):
    write_run = test_judge.JudgeTest.write_run
    judge = test_judge.JudgeTest.judge

    def setUp(self):
        test_judge.JudgeTest.setUp(self)  # a fake model judges, in a folder of its own
        # 阿一古 a meme, fpx a name, 怎么翻 a meme that failed its test, 正义必胜 an untested
        # guess, 神中神 unclear; ig正义必胜 one the model can't tell either
        self.write_run(more={"ig正义必胜": (["ig正义必胜 冲啊"], ["ig正义必胜"])})
        self.judge()

    def decide(self):
        """Your decisions: four as the model would have them, 正义必胜 not."""
        store.accept("阿一古", test_judge.AYIGU, "a streamer's catchphrase", note="主播的口头禅")
        store.accept("怎么翻", "嘲笑落后太多、翻不了盘")
        store.reject("fpx", "FPX 战队的名字")
        store.reject("正义必胜", "只是给队伍打气的口号")
        store.reject("神中神", "an everyday phrase")

    def test_the_past_puts_what_the_judge_said_beside_what_you_decided(self):
        self.decide()
        pairs = {pair["phrase"]: pair for pair in exam.past()}
        self.assertEqual(sorted(pairs), sorted(["阿一古", "fpx", "怎么翻", "正义必胜", "神中神"]))
        ayigu = pairs["阿一古"]
        self.assertEqual((ayigu["decision"], ayigu["group"], ayigu["kind"], ayigu["meaning"]),
                         (exam.ADD, 0, "meme", test_judge.AYIGU))
        self.assertEqual((ayigu["kept"], ayigu["notes"]), (test_judge.AYIGU, ["主播的口头禅"]))
        self.assertEqual((pairs["fpx"]["decision"], pairs["fpx"]["group"], pairs["fpx"]["reason"]),
                         (exam.NOT, 4, "FPX 战队的名字"))
        self.assertEqual(pairs["怎么翻"]["group"], 2)  # a meme whose meaning failed its test
        found = exam.agreement(exam.past())
        self.assertEqual((found["pairs"], found["add"], found["not"], found["follows"]),
                         (5, 2, 3, 4))
        self.assertEqual([miss["phrase"] for miss in found["misses"]], ["正义必胜"])
        self.assertEqual(found["groups"], {0: {exam.ADD: 1, exam.NOT: 0},
                                           2: {exam.ADD: 1, exam.NOT: 1},
                                           3: {exam.ADD: 0, exam.NOT: 1},
                                           4: {exam.ADD: 0, exam.NOT: 1}})
        self.assertEqual(found["kinds"]["meme"], {exam.ADD: 2, exam.NOT: 1})

    def test_past_writes_a_page_to_read_and_the_pairs(self):
        self.decide()
        found = exam.review_past()
        self.assertEqual(found["follows"], 4)
        with open(os.path.join(exam.exam_dir(), "past.md"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("一共 5 个说法：你 Add 了 2 个，Not a meme 3 个", page)
        self.assertIn("有 4 个和你一样（80%）", page)
        self.assertIn("## 和你不一样的 1 个", page)
        self.assertIn(f"| 正义必胜 | meme：{test_judge.CHANT} | Not a meme | 只是给队伍打气的口号 |",
                      page)
        with open(os.path.join(exam.exam_dir(), "past.json"), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["pairs"]), 5)

    def test_a_phrase_on_a_pattern_you_turned_down_counts_as_turned_down(self):
        data = {"memes": {}, "rejected": {"XX加油": {"reason": "给队伍加油", "phrases": ["ig加油"]}}}
        self.assertEqual(exam.decision_of("ig加油", data), (exam.NOT, "XX加油"))
        self.assertEqual(exam.decision_of("没见过的说法", data), (None, None))
        store.accept("超威同意了", "Chovy 同意了", variants=["chovy同意了"])
        self.assertEqual(exam.decision_of("chovy同意了", store.load()), (exam.ADD, "超威同意了"))

    def test_the_decision_log_says_what_you_chose_and_what_the_model_said_then(self):
        rows = review.rows()
        review.choose(rows, "lol:正义必胜", "mark", "Wrong")
        review.choose(rows, "lol:正义必胜", "decision", "Not a meme")
        review.choose(rows, "lol:正义必胜", "note", "给 ig 打气的口号，不是梗")
        with contextlib.redirect_stdout(io.StringIO()):
            review.finish(rows)
        pair = next(pair for pair in exam.past() if pair["phrase"] == "正义必胜")
        self.assertEqual((pair["from"], pair["decision"], pair["note"], pair["kind"]),
                         ("log", exam.NOT, "给 ig 打气的口号，不是梗", "meme"))

    def test_verdicts_come_from_other_cache_folders_too_the_newest_first(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        surf._save_json(os.path.join(other.name, "surf", "judge.json"), {"version": 5, "judged": {
            "lol:落鸟坡": {"verdict": "meme", "kind": "meme", "meaning": "一个地名梗",
                        "judged": "2026-11-09 10:00", "model": "deepseek/deepseek-flash"},
            "lol:阿一古": {"verdict": "not a meme", "kind": "everyday",
                        "judged": "2000-01-01 00:00"}}})  # older than this folder's
        store.accept("落鸟坡", "一个地名梗")
        store.accept("阿一古", test_judge.AYIGU)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["exam", "--from", other.name])
        pairs = {pair["phrase"]: pair for pair in exam.past(
            [surf.SURF_DIR, os.path.join(other.name, "surf")])}
        self.assertEqual(pairs["落鸟坡"]["from"], os.path.join(other.name, "surf"))
        self.assertEqual(pairs["阿一古"]["kind"], "meme")  # this folder's is newer
        self.assertIn("2 phrases you decided had a verdict", out.getvalue())

    def test_the_exam_asks_again_without_the_answer_in_the_question(self):
        self.decide()
        store.forget("正义必胜")
        store.accept("正义必胜", test_judge.CHANT, variants=["ig正义必胜"])
        # Asked the usual way, ig正义必胜 would be shown the learned 正义必胜 it is
        self.assertIn("正义必胜", [m["phrase"] for m in judging.learned_like(
            "ig正义必胜", store.load())["learned"]])
        before = {name: open(os.path.join(surf.SURF_DIR, name), "rb").read()
                  for name in ("judge.json", "candidates.json")}
        memes_before = open(store.MEMES_FILE, "rb").read()
        made = exam.build()
        items = {item["phrase"]: item for item in made["items"]}
        self.assertEqual(sorted(items), sorted(["阿一古", "fpx", "怎么翻", "正义必胜", "神中神",
                                                "ig正义必胜"]))
        chant = items["ig正义必胜"]
        self.assertEqual((chant["decision"], chant["meme"], chant["kept"]),
                         (exam.ADD, "正义必胜", test_judge.CHANT))
        self.assertNotIn("正义必胜", [m["phrase"] for m in chant["question"]["learned"]])
        self.assertIn("ig正义必胜 冲啊", chant["question"]["lines"])
        self.assertEqual(items["fpx"]["reason"], "FPX 战队的名字")
        self.assertTrue(all(item["part"] in ("test", "train") for item in made["items"]))
        self.assertEqual(exam.load()["items"], made["items"])
        # Nothing but the exam's own files was written
        for name, raw in before.items():
            self.assertEqual(open(os.path.join(surf.SURF_DIR, name), "rb").read(), raw)
        self.assertEqual(open(store.MEMES_FILE, "rb").read(), memes_before)

    def test_a_phrase_in_the_decision_log_is_asked_as_it_was_before_you_decided(self):
        rows = review.rows()
        review.choose(rows, "lol:阿一古", "decision", "Add")
        with contextlib.redirect_stdout(io.StringIO()):
            review.finish(rows)
        logged = decisions.load()[0]["asked"]
        item = next(item for item in exam.build()["items"] if item["phrase"] == "阿一古")
        self.assertEqual((item["from"], item["question"]), ("log", logged))

    def test_a_run_asks_the_model_and_scores_its_answers(self):
        self.decide()
        exam.build()
        with contextlib.redirect_stdout(io.StringIO()):
            result = exam.run("deepseek-r1:14b")
        answers = {answer["phrase"]: answer for answer in result["answers"]}
        self.assertEqual((answers["阿一古"]["kind"], answers["阿一古"]["same"]), ("meme", True))
        self.assertEqual(answers["阿一古"]["meaning"], test_judge.AYIGU)
        self.assertEqual((answers["正义必胜"]["kind"], answers["正义必胜"]["same"]), ("meme", False))
        self.assertEqual((answers["神中神"]["kind"], answers["神中神"]["same"]), ("unclear", True))
        self.assertEqual(result["score"]["all"], {"answers": 5, "same": 4})
        self.assertEqual(result["score"]["test"]["answers"] + result["score"]["train"]["answers"], 5)
        for path in result["files"]:
            self.assertTrue(os.path.isfile(path))
        with open(result["files"][1], encoding="utf-8") as f:
            page = f.read()
        self.assertIn("全部：5 个说法，4 个和你的决定一样（80%）", page)
        self.assertGreaterEqual(result["seconds"], 0)
        self.assertIn(f"| 阿一古 | {test_judge.AYIGU} | {test_judge.AYIGU} |", page)
        # Only part of it
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(len(exam.run("deepseek-r1:14b", limit=2)["answers"]), 2)
            tested = exam.run("deepseek-r1:14b", part="test")["answers"]
        self.assertTrue(all(answer["part"] == "test" for answer in tested))

    def test_a_run_that_stops_partway_keeps_and_scores_the_answers_so_far(self):
        self.decide()
        exam.build()
        asked = sum(model == "deepseek-r1:14b" for model, *_ in self.model.asked)  # judging
        self.model.stop_after["deepseek-r1:14b"] = asked + 2
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = exam.run("deepseek-r1:14b")
        self.assertEqual((len(result["answers"]), result["asked"]), (2, 5))
        self.assertIn("out of memory", result["stopped"])
        self.assertEqual(result["score"]["all"]["answers"], 2)
        with open(result["files"][1], encoding="utf-8") as f:
            self.assertIn("只问了 2 个（一共 5 个）就停了", f.read())
        self.assertIn("Scoring the answers so far", out.getvalue())

    def test_a_question_the_model_keeps_repeating_itself_on_counts_as_unclear(self):
        self.decide()
        exam.build()
        model = self.model

        def looping(messages, name):  # judging._ask_ollama when asking again loops too
            if json.loads(messages[1]["content"])["phrase"] == "阿一古":
                judging.usage[name].update(looped=1)
                return ""
            return model(messages, name)

        out = io.StringIO()
        with mock.patch.object(judging, "_ask", looping), contextlib.redirect_stdout(out):
            result = exam.run("deepseek-r1:14b")
        answers = {answer["phrase"]: answer for answer in result["answers"]}
        self.assertEqual((answers["阿一古"]["kind"], answers["阿一古"]["same"]), ("unclear", False))
        self.assertEqual((result["looped"], result["stopped"], len(answers)), (1, None, 5))
        self.assertIn("kept repeating itself on 1 question", out.getvalue())
        with open(result["files"][1], encoding="utf-8") as f:
            self.assertIn("有 1 个问题模型一直重复同一个词", f.read())

    def test_an_online_model_is_asked_several_questions_at_once(self):
        self.decide()
        exam.build()
        with mock.patch.object(judging, "check_model", lambda model: None), \
                mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test"}), \
                contextlib.redirect_stdout(io.StringIO()):
            result = exam.run("deepseek/deepseek-flash")
        self.assertEqual([answer["key"] for answer in result["answers"]],
                         [item["key"] for item in exam.load()["items"]])  # in the exam's order
        self.assertEqual(result["score"]["all"], {"answers": 5, "same": 4})
        self.assertIsNone(result["stopped"])
        self.assertTrue(os.path.basename(result["files"][0]).startswith("run-deepseek-flash-"))

    def test_a_run_needs_an_exam_and_a_model_it_can_ask(self):
        with self.assertRaises(ValueError):
            exam.run("deepseek-r1:14b")
        self.decide()
        exam.build()
        with mock.patch.object(judging, "_get_json", lambda path: {"models": []}):
            with self.assertRaises(judging.ModelUnavailable):
                exam.run("deepseek-r1:14b")
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(judging, "_get_json", lambda path: {"models": []}):
            cli.main(["exam", "run", "--model", "deepseek-r1:14b"])

    def test_the_runs_compare_on_the_test_phrases_they_all_answered(self):
        def written(name, model, mode, rules, made, same, seconds=2.0):
            answers = [{"key": key, "phrase": key[4:], "part": part, "same": ok}
                       for key, part, ok in same]
            exam._write(name, {"model": model, "made": made, "part": "all", "stopped": None,
                               "skill": {"mode": mode, "rules": rules, "mark": "m" * bool(rules)},
                               "seconds": seconds, "answers": answers})
        flash = [("lol:a", "test", True), ("lol:b", "test", True), ("lol:c", "test", False),
                 ("lol:d", "train", True)]
        written("run-deepseek-flash-20261219-0100.json", "deepseek/deepseek-flash", "none", 0,
                "2026-12-19 01:00", [(k, p, False) for k, p, _ in flash])  # an older one
        written("run-deepseek-flash-20261219-0200.json", "deepseek/deepseek-flash", "none", 0,
                "2026-12-19 02:00", flash)
        written("run-deepseek-flash-skill-all-20261219-0300.json", "deepseek/deepseek-flash",
                "all", 16, "2026-12-19 03:00", [(k, p, True) for k, p, _ in flash])
        written("run-qwen3-14b-20261219-0400.json", "qwen3:14b", "none", 0, "2026-12-19 04:00",
                [("lol:a", "test", True), ("lol:b", "test", False)], seconds=11.5)  # --part test
        found = exam.review_compare()
        self.assertEqual(found["common"], 2)  # a and b: qwen3 answered only those
        self.assertEqual([(run["model"], run["rules"], run["common"]["same"], run["test"]["same"],
                           run["test"]["answers"]) for run in found["runs"]],
                         [("deepseek/deepseek-flash", "all", 2, 3, 3),
                          ("deepseek/deepseek-flash", "none", 2, 2, 3),
                          ("qwen3:14b", "none", 1, 1, 2)])
        with open(found["file"], encoding="utf-8") as f:
            page = f.read()
        self.assertIn("| qwen3:14b | 不带规则 | 2 | 1（50%） | 1 / 2（50%） | 11.5 |", page)
        self.assertIn("带上所有规则（包括还没检查的草稿）（16 条）", page)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["exam", "compare"])
        self.assertIn("qwen3:14b, no rules: 1 of 2 say what you decided (50%)", out.getvalue())

    def test_the_command_builds_and_runs_the_exam(self):
        self.decide()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["exam", "build"])
            cli.main(["exam", "run", "--model", "deepseek-r1:14b"])
        printed = out.getvalue()
        self.assertIn("The exam has 5 questions", printed)
        self.assertIn("all: 4 of 5 answers say what you decided (80%)", printed)

    def built(self, test=("神中神",)):
        """The exam, with the phrases of test in its test part and the others in the train
        part (part_of() would put them by a hash)."""
        made = exam.build()
        for item in made["items"]:
            item["part"] = "test" if item["phrase"] in test else "train"
        exam._write("exam.json", made)
        return made

    def test_the_lessons_teach_your_decisions_in_the_judges_words(self):
        self.decide()
        made = self.built()
        with mock.patch.object(judging, "MODEL", "deepseek-r1:14b"), \
                contextlib.redirect_stdout(io.StringIO()):
            exam.run("deepseek-r1:14b")  # what the judge's model says now
            found, used = exam.lessons("none")
        self.assertTrue(used.startswith("run-deepseek-r1-14b-"))
        lessons = {lesson["key"]: lesson for lesson in found}
        self.assertEqual(sorted(lessons), ["lol:fpx", "lol:怎么翻", "lol:正义必胜", "lol:阿一古"])
        questions = {item["key"]: item["question"] for item in made["items"]}
        for key, lesson in lessons.items():  # as the judge asks: its instructions, the question
            self.assertEqual([m["role"] for m in lesson["messages"]],
                             ["system", "user", "assistant"])
            self.assertEqual(lesson["messages"][0]["content"], judging.EXPLAIN)
            self.assertEqual(lesson["messages"][1]["content"],
                             json.dumps(questions[key], ensure_ascii=False))
        answer = lambda key: json.loads(lessons[key]["messages"][2]["content"])
        self.assertEqual(list(answer("lol:阿一古")), ["kind", "meaning", "english", "literal",
                                                    "source", "source_how", "when", "why"])
        # A meme you added: your meaning; the judge's reason, as it said a meme too
        self.assertEqual({k: answer("lol:阿一古")[k] for k in ("kind", "meaning", "english", "why")},
                         {"kind": "meme", "meaning": test_judge.AYIGU,
                          "english": "a streamer's catchphrase", "why": "句子里都这么用"})
        # The judge said a meme, you turned it down: not a meme, with your reason
        self.assertEqual({k: answer("lol:正义必胜")[k] for k in ("kind", "meaning", "why")},
                         {"kind": "everyday", "meaning": "", "why": "只是给队伍打气的口号"})
        # It said a name, as you decided: its kind, and your reason over its own
        self.assertEqual({k: answer("lol:fpx")[k] for k in ("kind", "why")},
                         {"kind": "name", "why": "FPX 战队的名字"})
        # With the rules the judge goes by when it has some
        with mock.patch.object(exam.skill, "rules", return_value=[
                {"rule": "给战队加油的口号不是梗", "memes": [], "not_memes": ["正义必胜"]}]):
            found, used = exam.lessons("checked")
        self.assertIn("给战队加油的口号不是梗", found[0]["messages"][0]["content"])

    def test_a_lesson_gives_a_plain_reason_and_only_a_source_it_was_shown(self):
        data = {"memes": {"我们是路边": {"meaning": "输了以后的自嘲", "source": {"phrase": "我们是冠军",
                                                                         "how": "learned"}},
                          "千言万语": {"meaning": "感谢一个人", "variants": ["千言万语感谢现役"],
                                     "source": {"phrase": "千言万语感谢现役", "how": "learned"}}},
                "rejected": {}}
        shown = {"learned": [{"phrase": "我们是冠军", "meaning": "夺冠时刷"}], "lines": []}
        meme = {"decision": exam.ADD, "meme": "我们是路边", "question": shown}
        self.assertEqual({k: exam.answer_of(meme, data)[k] for k in ("source", "source_how", "why")},
                         {"source": "我们是冠军", "source_how": "learned", "why": exam.WHY[exam.ADD]})
        meme["question"] = {"learned": [], "lines": ["我们是冠军！"]}
        self.assertEqual(exam.answer_of(meme, data)["source_how"], "guess")
        meme["question"] = {"learned": [], "lines": ["我们是路边"]}  # it isn't shown: none
        self.assertEqual(exam.answer_of(meme, data)["source"], "")
        same = {"decision": exam.ADD, "meme": "千言万语",  # its own other way of writing it
                "question": {"learned": [], "lines": ["千言万语感谢现役"]}}
        self.assertEqual(exam.answer_of(same, data)["source"], "")
        # Turned down by the report, with no reason of yours, and the judge said a meme
        plain = {"decision": exam.NOT, "meme": "好活", "question": {},
                 "reason": "not a meme (report 2026-11-15)"}
        self.assertEqual({k: exam.answer_of(plain, data, {"kind": "meme", "why": "刷屏"})[k]
                          for k in ("kind", "why")}, {"kind": "everyday", "why": exam.WHY[exam.NOT]})
        self.assertEqual(exam.answer_of(plain, data, {"kind": "unclear", "why": "看不出"})["kind"],
                         "unclear")  # the judge couldn't tell, and that's not a meme either

    def test_the_command_writes_the_lessons(self):
        self.decide()
        self.built()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["exam", "data", "--skill", "none"])
        self.assertIn("4 lessons from the exam's train part (Add 2, Not a meme 2), asked with no "
                      "rules; the reasons your own or a plain one", out.getvalue())
        with open(os.path.join(exam.exam_dir(), exam.LESSONS), encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0]["messages"][0]["role"], "system")
        with mock.patch.object(exam, "load", return_value={"items": []}), \
                self.assertRaises(SystemExit) as stopped:
            cli.main(["exam", "data"])
        self.assertIn("no exam yet", str(stopped.exception))


if __name__ == "__main__":
    unittest.main()
