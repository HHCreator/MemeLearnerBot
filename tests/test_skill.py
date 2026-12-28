"""Offline tests for the skill (skill.py): the rules the judge goes by, drafted from your
decisions and checked on a page. A fake model judges and drafts, as in test_judge.py.

Which phrases are in the exam's train or test part is fixed by a hash (exam.part_of()):
setUp checks the ones these tests count on."""

import contextlib
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from memelearner import cli, decisions, exam, judging, review, skill, store, surf
from tests import test_judge

TRAIN = ["阿一古", "读书", "稳健", "耶律", "ig加油", "blg加油", "t1加油", "tes加油", "早安",
         "太帅了"]
TEST = ["神中神", "怎么翻", "加油ig", "gen加油"]  # 神中神 and 怎么翻 as memes of LoL


def rule(words, state="draft", memes=(), not_memes=(), **more):
    return dict({"rule": words, "memes": list(memes), "not_memes": list(not_memes),
                 "why": "", "by": "claude", "state": state, "checked": ""}, **more)


class SkillTest(unittest.TestCase):
    write_run = test_judge.JudgeTest.write_run
    judge = test_judge.JudgeTest.judge

    def setUp(self):
        test_judge.JudgeTest.setUp(self)  # a fake model, in a folder of its own
        for phrase in TRAIN:
            self.assertEqual(exam.part_of(f"lol:{phrase}"), "train", phrase)
        self.assertEqual([exam.part_of(f"lol:{phrase}") for phrase in TEST], ["test"] * 4)

    def decide(self):
        """Memes and phrases turned down, of both parts."""
        store.accept("阿一古", test_judge.AYIGU, note="主播的口头禅")
        store.accept("读书", "出杀人书", note="指代的是游戏中出杀人书的行为")
        store.accept("稳健", "嘲讽打得太保守")
        store.accept("耶律", "野驴，oner 的黑称")
        store.accept("神中神", "夸人厉害到极点")  # the exam's test part
        for phrase in ("ig加油", "blg加油", "t1加油", "早安", "太帅了", "加油ig"):
            store.reject(phrase, "not a meme (report)")

    def write_skill(self, *rules_):
        skill.save({"rules": [dict(r, id=f"r{n}") for n, r in enumerate(rules_, 1)]})

    # -- the rules and the judge ------------------------------------------------------------

    def test_without_rules_the_judge_is_told_what_it_was_told_before(self):
        self.assertEqual(judging.instructions(), (judging.EXPLAIN, ""))
        self.assertEqual(skill.rules("all"), [])
        self.assertEqual(skill.instructions("all"), judging.EXPLAIN)

    def test_the_rules_you_checked_go_before_what_the_judge_answers_with(self):
        self.write_skill(rule("加油的话不是梗", "ok", not_memes=["ig加油"]),
                         rule("草稿规则", "draft"), rule("删掉的规则", "dropped"),
                         rule("你改过的规则", "changed", memes=["阿一古"], was="原来的话"))
        told, mark = judging.instructions()
        self.assertTrue(told.startswith(judging.EXPLAIN.rpartition(judging.ANSWER_FORMAT)[0]))
        self.assertTrue(told.endswith(judging.EXPLAIN.rpartition(judging.ANSWER_FORMAT)[2]))
        self.assertIn(skill.INTRO + "\n1. 加油的话不是梗（不是梗：ig加油）\n2. 你改过的规则（是梗：阿一古）"
                      + judging.ANSWER_FORMAT, told)
        self.assertNotIn("草稿规则", told)
        self.assertNotIn("删掉的规则", told)
        self.assertEqual(mark, skill.mark(skill.rules("checked")))
        self.assertEqual(len(mark), 8)
        self.assertIn("草稿规则", skill.instructions("all"))  # what the exam asks with too
        self.assertNotIn("删掉的规则", skill.instructions("all"))
        page = open(skill.markdown_path(), encoding="utf-8").read()
        self.assertIn("## 在用的规则（2 条）", page)
        self.assertIn("原来是：原来的话", page)
        self.assertIn("## 你删掉的（1 条）", page)

    def test_the_judge_tells_the_model_the_rules_and_its_verdict_says_which(self):
        self.write_skill(rule("给队伍打气的口号不是梗", "ok"))
        told = []
        fake = self.model

        def ask(messages, model, **more):
            told.append(messages[0]["content"])
            return fake(messages, model)

        self.write_run()
        with mock.patch.object(judging, "_ask", ask):
            self.judge()
        explaining = [text for text in told if text.startswith(test_judge.EXPLAINING)]
        self.assertTrue(explaining)
        self.assertTrue(all("1. 给队伍打气的口号不是梗" in text for text in explaining))
        mark = skill.mark(skill.rules("checked"))
        verdicts = judging.history()["judged"]
        self.assertTrue(all(verdict["skill"] == mark for verdict in verdicts.values()))
        # ... and the decision log keeps it
        rows = review.rows()
        review.choose(rows, "lol:阿一古", "decision", "Add")
        with contextlib.redirect_stdout(io.StringIO()):
            review.finish(rows)
        self.assertEqual(decisions.load()[0]["said"]["skill"], mark)

    def test_a_skill_file_that_isnt_one_is_left_out_and_never_written_over(self):
        with open(skill.path(), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(judging.instructions(), (judging.EXPLAIN, ""))
        with self.assertRaises(ValueError):
            skill.load()
        with self.assertRaises(SystemExit):
            cli.main(["skill", "show"])
        with open(skill.path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), "{not json")

    # -- what rules may say -----------------------------------------------------------------

    def test_a_rule_keeps_only_examples_you_decided_so_in_the_train_part(self):
        self.decide()
        added, turned_down = skill.trainable()
        self.assertEqual(set(added), {"阿一古", "读书", "稳健", "耶律"})  # not 神中神
        self.assertEqual(set(turned_down), {"ig加油", "blg加油", "t1加油", "早安", "太帅了"})
        kept = skill.fit({"rule": "加油的话不是梗", "memes": ["阿一古", "神中神", "编的梗", "ig加油"],
                          "not_memes": ["ig加油", "加油ig", "IG加油", "读书"], "why": "你拒过"},
                         by="model")
        self.assertEqual((kept["memes"], kept["not_memes"]), (["阿一古"], ["ig加油"]))
        self.assertEqual((kept["by"], kept["state"], kept["why"]), ("model", "draft", "你拒过"))
        # Its words may not quote a phrase of the test part: the exam's answer would be in it
        self.assertIsNone(skill.fit({"rule": "夸人到极点的话（「神中神」）是梗"}))
        self.assertIsNone(skill.fit({"rule": "   "}))
        self.assertIsNotNone(skill.fit({"rule": "没人判过的「随便什么」也行"}))

    def test_a_rule_may_name_a_pattern_turned_down_that_the_train_part_shows(self):
        self.decide()
        store.reject("tes加油", "not a meme (report)")
        data = store.load()
        data["rejected"]["XX加油"] = {"reason": "the whole pattern", "date": "",
                                      "phrases": ["ig加油", "blg加油", "t1加油", "tes加油", "gen加油"]}
        store.save(data)
        self.assertIsNotNone(skill.fit({"rule": "「XX加油」不是梗"}))  # 4 in the train part
        data["rejected"]["XX加油"]["phrases"] = ["ig加油", "gen加油"]
        for phrase in ("blg加油", "t1加油", "tes加油"):
            del data["rejected"][phrase]
        store.save(data)
        self.assertIsNone(skill.fit({"rule": "「XX加油」不是梗"}))  # only ig加油 shows it
        self.assertIsNone(skill.fit({"rule": "「gen加油」不是梗"}))  # a phrase of the test part

    def test_rules_added_are_drafts_each_once(self):
        self.decide()
        self.write_skill(rule("删掉的规则", "dropped"))
        added = skill.add([{"rule": "加油的话不是梗", "not_memes": ["ig加油"]},
                           {"rule": "加油的话，不是梗。"},  # the same words
                           {"rule": "删掉的规则"}, "not a rule"], "claude")
        self.assertEqual([(r["id"], r["rule"], r["state"]) for r in added],
                         [("r2", "加油的话不是梗", "draft")])
        self.assertEqual([r["rule"] for r in skill.load()["rules"]], ["删掉的规则", "加油的话不是梗"])

    # -- drafting -------------------------------------------------------------------------------

    def test_a_model_drafts_rules_from_your_decisions_in_the_train_part(self):
        self.decide()
        self.write_skill(rule("删掉的规则", "dropped"))
        # The judge got these wrong: 早安 in the log, 稳健 in the exam's look at the past
        decisions.append([{"version": 1, "by": "you", "key": "lol:早安", "phrase": "早安",
                           "said": {"verdict": "meme", "kind": "meme", "meaning": "打招呼的梗"},
                           "decision": "Not a meme", "note": "只是打招呼"},
                          {"version": 1, "by": "you", "key": "lol:神中神", "phrase": "神中神",
                           "said": {"verdict": "not a meme", "kind": "everyday"},
                           "decision": "Add", "note": "测试部分的"}])
        surf._save_json(os.path.join(exam.exam_dir(), "past.json"), {"pairs": [
            {"phrase": "稳健", "decision": "Add", "kind": "everyday", "verdict": "not a meme",
             "meaning": "", "notes": [], "kept": "嘲讽打得太保守"},
            {"phrase": "阿一古", "decision": "Add", "kind": "meme", "verdict": "meme",
             "meaning": test_judge.AYIGU}]})  # the same as you: no mistake
        asked = []

        def ask(messages, model, **more):
            asked.append((messages, model, more))
            return json.dumps({"rules": [
                {"rule": "打招呼的话不是梗", "memes": [], "not_memes": ["早安", "神中神"],
                 "why": "你拒了早安"},
                {"rule": "删掉的规则"},
                {"rule": "嘲讽人的反话是梗", "memes": ["稳健", "怎么翻"], "not_memes": [],
                 "why": "稳健"}]}, ensure_ascii=False)

        with mock.patch.object(judging, "_ask", ask):
            added = skill.draft("deepseek-r1:14b")
        self.assertEqual([(r["rule"], r["memes"], r["not_memes"], r["by"]) for r in added],
                         [("打招呼的话不是梗", [], ["早安"], "deepseek-r1:14b"),
                          ("嘲讽人的反话是梗", ["稳健"], [], "deepseek-r1:14b")])
        messages, model, more = asked[0]
        self.assertEqual((messages[0]["content"], more), (skill.DISTILL, {"tokens": skill.DRAFT_TOKENS}))
        shown = json.loads(messages[1]["content"])
        self.assertEqual(sorted(m["phrase"] for m in shown["added"]), ["稳健", "耶律", "读书", "阿一古"])
        self.assertNotIn("神中神", messages[1]["content"])
        self.assertNotIn("加油ig", messages[1]["content"])
        self.assertEqual(next(m for m in shown["added"] if m["phrase"] == "读书")["notes"],
                         "指代的是游戏中出杀人书的行为")
        self.assertEqual(sorted((m["phrase"], m["decided"]) for m in shown["mistakes"]),
                         [("早安", "Not a meme"), ("稳健", "Add")])
        self.assertEqual(next(m for m in shown["mistakes"] if m["phrase"] == "早安")["said"],
                         "meme：打招呼的梗")
        self.assertEqual(shown["rules"], [{"rule": "删掉的规则", "state": "dropped"}])
        self.assertEqual(shown["most"], skill.DRAFTED)

    def test_the_draft_command_says_what_was_drafted(self):
        self.decide()
        answer = json.dumps({"rules": [{"rule": "打招呼的话不是梗", "not_memes": ["早安"]}]},
                            ensure_ascii=False)
        with mock.patch.object(judging, "_ask", lambda messages, model, **more: answer), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["skill", "draft", "--model", "deepseek-r1:14b"])
        self.assertIn("deepseek-r1:14b drafted 1 new rule(s):\n- 打招呼的话不是梗", printed.getvalue())
        with mock.patch.object(judging, "_get_json", lambda path: {"models": []}), \
                self.assertRaises(SystemExit):
            cli.main(["skill", "draft", "--model", "deepseek-r1:14b"])
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["skill", "show"])
        self.assertIn("The judge goes by no rules yet.\n\n1 draft(s) not checked yet",
                      printed.getvalue())

    # -- the page -------------------------------------------------------------------------------

    def test_finishing_the_page_keeps_changes_and_drops_what_you_chose(self):
        self.write_skill(rule("规则一"), rule("规则二"), rule("规则三"), rule("规则四"),
                         rule("规则五", "ok", checked="2026-12-01"), rule("删过的", "dropped"))
        rows = skill.rows()
        self.assertEqual([r["rule"] for r in rows], ["规则一", "规则二", "规则三", "规则四", "规则五"])
        skill.choose(rows, "r1", "ok")
        skill.choose(rows, "r2", "change", "  规则二，\n照我的说法  ")
        skill.choose(rows, "r3", "drop")
        skill.choose(rows, "r4", "change", "")  # 改 with no words: left as it was
        skill.write_new("我自己的规则\n\n规则一\n")  # the same words as 规则一: not added again
        with self.assertRaises(ValueError):
            skill.choose(rows, "r6", "ok")  # dropped: not on the page
        with self.assertRaises(ValueError):
            skill.choose(rows, "r1", "maybe")
        self.assertEqual(skill.chosen(rows)["r2"], {"choice": "change", "text": "规则二， 照我的说法"})
        result = skill.apply(rows)
        self.assertEqual((result["ok"], result["changed"], result["dropped"], result["added"],
                          result["left"]),
                         (["规则一"], ["规则二， 照我的说法"], ["规则三"], ["我自己的规则"], 1))
        rules_ = {r["id"]: r for r in skill.load()["rules"]}
        self.assertEqual((rules_["r1"]["state"], rules_["r2"]["state"], rules_["r3"]["state"],
                          rules_["r4"]["state"], rules_["r5"]["checked"]),
                         ("ok", "changed", "dropped", "draft", "2026-12-01"))
        self.assertEqual((rules_["r2"]["rule"], rules_["r2"]["was"]), ("规则二， 照我的说法", "规则二"))
        self.assertEqual((rules_["r7"]["rule"], rules_["r7"]["by"], rules_["r7"]["state"]),
                         ("我自己的规则", "you", "ok"))
        self.assertEqual(skill.chosen(skill.rows()), {})  # taken out of the page's state
        self.assertIn("1 draft(s) you didn't check", skill.summary(result))
        told = judging.instructions()[0]
        self.assertIn("1. 规则一\n2. 规则二， 照我的说法\n3. 规则五\n4. 我自己的规则", told)

    def test_the_page_is_only_served_through_its_link_and_done_writes_the_rules(self):
        self.write_skill(rule("给队伍打气的口号不是梗", not_memes=["ig加油"]),
                         rule("</script><script>alert(1)</script>"))
        page = skill.SkillPage(skill.rows())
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
        with contextlib.redirect_stdout(io.StringIO()):
            thread.start()
            status, html = ask(page.url)
            self.assertEqual(status, 200)
            self.assertIn('"rule": "给队伍打气的口号不是梗"', html)
            self.assertNotIn("</script><script>alert(1)", html)
            self.assertEqual(ask(base + "/?t=wrong")[0], 403)
            self.assertEqual(ask(base + "/save", {"id": "r1", "choice": "ok"}, "wrong")[0], 403)
            self.assertEqual(ask(base + "/save", {"id": "r9", "choice": "ok"})[0], 400)
            self.assertEqual(ask(base + "/save", {"id": "r1", "choice": "ok"})[0], 200)
            self.assertEqual(ask(base + "/save", {"new": "我加的规则"})[0], 200)
            status, html = ask(page.url)
            self.assertIn('"picked": {"r1": {"choice": "ok", "text": ""}}', html)
            self.assertIn('"new": "我加的规则"', html)
            status, answer = ask(base + "/done", {})
            thread.join(10)
        self.assertEqual(status, 200)
        self.assertFalse(thread.is_alive())
        self.assertEqual(json.loads(answer)["ok"], ["给队伍打气的口号不是梗"])
        self.assertEqual(ran["result"]["added"], ["我加的规则"])
        self.assertEqual([r["state"] for r in skill.load()["rules"]], ["ok", "draft", "ok"])

    # -- the exam with the rules ----------------------------------------------------------------

    def test_the_exam_asks_without_the_rules_then_with_all_of_them(self):
        self.write_run()
        self.judge()
        store.accept("阿一古", test_judge.AYIGU)
        store.reject("fpx", "FPX 战队的名字")
        self.write_skill(rule("名字不是梗", "ok"), rule("草稿：口头禅是梗"))
        exam.build()
        told = []
        fake = self.model

        def ask(messages, model, **more):
            told.append(messages[0]["content"])
            return fake(messages, model)

        with mock.patch.object(judging, "_ask", ask), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["exam", "run", "--model", "deepseek-r1:14b"])
        self.assertEqual(told[:2], [judging.EXPLAIN] * 2)  # without, then with them
        self.assertEqual(told[2:], [skill.instructions("all")] * 2)
        self.assertIn("1. 名字不是梗\n2. 草稿：口头禅是梗", told[2])
        out = printed.getvalue()
        self.assertIn("不带规则:", out)
        self.assertIn("带上所有规则（包括还没检查的草稿）（2 条）:", out)
        runs = sorted(name for name in os.listdir(exam.exam_dir()) if name.startswith("run-"))
        self.assertEqual(len(runs), 4)
        self.assertEqual(sum("-skill-all-" in name for name in runs), 2)
        withskill = json.load(open(os.path.join(exam.exam_dir(), next(
            name for name in runs if "-skill-all-" in name and name.endswith(".json"))),
            encoding="utf-8"))
        self.assertEqual(withskill["skill"], {"mode": "all", "rules": 2,
                                              "mark": skill.mark(skill.rules("all"))})
        told.clear()
        with mock.patch.object(judging, "_ask", ask), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(["exam", "run", "--model", "deepseek-r1:14b", "--skill", "checked"])
        self.assertEqual(told, [skill.instructions("checked")] * 2)
        # With no rules checked, there is nothing to ask with
        self.write_skill(rule("草稿：口头禅是梗"))
        told.clear()
        with mock.patch.object(judging, "_ask", ask), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            cli.main(["exam", "run", "--model", "deepseek-r1:14b", "--skill", "checked"])
        self.assertEqual(told, [])
        self.assertIn("No rules to ask with: check them on the rules page first", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
