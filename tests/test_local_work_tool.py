"""Offline test of the tool that has a local model do long jobs (tools/local_work.py): how it
checks answers, asks again, goes on after a stop, and says how a job went. No model is asked."""

import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock

from memelearner import judging

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("local_work",
                                              os.path.join(HERE, "tools", "local_work.py"))
local_work = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local_work)

FIELDS = {"uses": {"each": "lines", "one": ["用了", "字面"]},
          "verdict": {"one": ["梗", "日常"], "needed": True},
          "meaning": {"text": 12, "needed": True},
          "made": {"some": ["谐音", "外号", "引用"], "most": 2, "needed": True,
                   "when": {"verdict": ["梗"]}}}
GOOD = {"uses": ["用了", "字面"], "verdict": "梗", "meaning": "说人打得差", "made": ["谐音"]}
JOB = {"title": "试一试", "instructions": "判断是不是梗", "fields": FIELDS,
       "examples": [{"question": {"name": "例子", "lines": ["1", "2"]}, "answer": GOOD}],
       "runs": [{"as": "a", "model": "qwen3.5:9b"}, {"as": "b", "model": "deepseek/deepseek-flash"}],
       "items": [{"id": "白给", "question": {"name": "白给", "lines": ["1", "2"]},
                  "key": {"verdict": "梗", "meaning": "白送"}},
                 {"id": "加油", "question": {"name": "加油", "lines": ["1", "2"]},
                  "key": {"verdict": "日常", "meaning": "加油"}}]}


def said(**changes):
    return json.dumps(dict(GOOD, **changes), ensure_ascii=False)


class Answers(unittest.TestCase):
    question = {"lines": ["1", "2"]}

    def test_a_good_answer_is_kept_as_it_is(self):
        self.assertEqual(local_work.checked(GOOD, FIELDS, self.question), (GOOD, []))

    def test_what_is_wrong_is_said_in_words_the_model_can_use(self):
        found, wrong = local_work.checked(
            {"uses": ["用了"], "verdict": "网络用语", "meaning": ""}, FIELDS, self.question)
        self.assertEqual(found, {"uses": [], "verdict": "", "meaning": "", "made": []})
        self.assertIn("uses 要正好 2 个", wrong[0])
        self.assertIn("verdict 只能是其中一个：梗、日常", wrong[1])
        self.assertEqual(wrong[2], "缺 meaning")
        self.assertEqual(len(wrong), 3)  # made isn't asked for without a verdict

    def test_a_field_asked_for_with_another_answer_stays_empty(self):
        found, wrong = local_work.checked(dict(GOOD, verdict="日常"), FIELDS, self.question)
        self.assertEqual((found["made"], wrong), ([], []))

    def test_lists_are_taken_the_way_models_write_them(self):
        found, wrong = local_work.checked(
            dict(GOOD, uses="用了、字面", made=["谐音", "谐音", "乱写", "外号", "引用"]), FIELDS,
            self.question)
        self.assertEqual((found["uses"], found["made"], wrong),
                         (["用了", "字面"], ["谐音", "外号"], []))
        self.assertTrue(local_work.checked(dict(GOOD, made=["双关"]), FIELDS, self.question)[1])

    def test_a_long_text_ends_at_a_sentence(self):
        self.assertEqual(local_work._short("说人打得很差。也说自己打得很差", 12), "说人打得很差。")
        self.assertEqual(local_work._short("一二三四五六七八九十一二三", 12), "一二三四五六七八九十一二")
        self.assertEqual(local_work._short(None, 12), "")

    def test_the_rules_as_a_schema_for_ollama(self):
        schema = local_work.schema_of(FIELDS, self.question)
        self.assertEqual(schema["required"], ["uses", "verdict", "meaning", "made"])
        uses = schema["properties"]["uses"]
        self.assertEqual((uses["minItems"], uses["maxItems"], uses["items"]["enum"]),
                         (2, 2, ["用了", "字面"]))
        self.assertEqual(schema["properties"]["verdict"]["enum"], ["梗", "日常"])
        self.assertEqual(schema["properties"]["made"]["maxItems"], 2)

    def test_a_reply_that_is_no_json_counts_as_no_answer(self):
        self.assertEqual(local_work.parsed('好的：{"verdict": "梗"}'), {"verdict": "梗"})
        self.assertEqual(local_work.parsed('{"verdict": "梗"'), {})
        self.assertEqual(local_work.parsed(None), {})


class Jobs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.log = folder.name, []
        os.mkdir(os.path.join(self.folder, "jobs"))
        self.write(JOB)
        self.asked = []
        self.reply = lambda messages, model: said()
        for name, fake in (("_ask", self.ask), ("check_model", self.check)):
            patch = mock.patch.object(judging, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.missing = set()

    def write(self, job, name="试"):
        with open(os.path.join(self.folder, "jobs", name + ".json"), "w", encoding="utf-8") as f:
            json.dump(job, f)

    def ask(self, messages, model, temperature=None, tokens=None, schema=None):
        self.asked.append((model, messages))
        return self.reply(messages, model)

    def check(self, model):
        if model in self.missing:
            raise judging.ModelUnavailable(f"没有 {model}")

    def run_jobs(self):
        self.asked.clear()
        return local_work.run(self.folder, log=self.log.append)

    def test_every_item_is_asked_in_every_run_with_the_solved_ones_first(self):
        self.assertTrue(self.run_jobs())
        self.assertEqual([model for model, _ in self.asked].count("qwen3.5:9b"), 2)
        self.assertEqual(len(self.asked), 4)
        roles = [message["role"] for message in self.asked[0][1]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertEqual(json.loads(self.asked[0][1][3]["content"])["name"], "白给")
        self.assertNotIn("白送", json.dumps(self.asked, ensure_ascii=False))  # nor the key
        done = local_work.answers(self.folder, "试")
        self.assertEqual(done["a", "白给"]["answer"], GOOD)

    def test_an_answer_in_the_wrong_form_is_asked_for_again(self):
        self.reply = lambda messages, model: said() if len(messages) > 4 else said(uses=["用了"])
        self.assertTrue(self.run_jobs())
        self.assertEqual(len(self.asked), 8)
        self.assertIn("uses 要正好 2 个", self.asked[1][1][5]["content"])
        self.assertEqual(local_work.answers(self.folder, "试")["a", "白给"]["tries"], 2)
        self.reply = lambda messages, model: "不知道"
        self.write(dict(JOB, instructions="别的"))
        self.assertTrue(self.run_jobs())  # it gives up after TRIES and says what was wrong
        self.assertEqual(len(self.asked), 4 * local_work.TRIES)
        self.assertTrue(local_work.answers(self.folder, "试")["b", "加油"]["wrong"])

    def test_it_goes_on_from_where_it_stopped(self):
        def stops(messages, model):
            if len(self.asked) == 2:
                raise judging.ModelUnavailable("Ollama 关了")
            return said()
        self.reply, self.missing = stops, {"deepseek/deepseek-flash"}
        self.assertFalse(self.run_jobs())
        self.assertIn("Ollama 关了", " ".join(self.log))
        path = os.path.join(self.folder, "answers", "试.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"id": "加油", "run": "a", "ans')  # the window was closed here
        self.reply, self.missing = lambda messages, model: said(), set()
        self.assertTrue(self.run_jobs())
        self.assertEqual([model for model, _ in self.asked],
                         ["qwen3.5:9b"] + 2 * ["deepseek/deepseek-flash"])
        self.assertEqual(len(local_work.answers(self.folder, "试")), 4)
        self.assertTrue(self.run_jobs())
        self.assertEqual(self.asked, [])  # nothing left
        self.write(dict(JOB, instructions="换个问法"))
        self.assertTrue(self.run_jobs())
        self.assertEqual(len(self.asked), 4)  # asked another way, the old answers don't count

    def test_how_a_job_went(self):
        self.reply = lambda messages, model: said(
            verdict="日常") if model == "qwen3.5:9b" and "加油" in messages[-1]["content"] else said()
        self.run_jobs()
        with open(os.path.join(self.folder, "answers", "试.summary.json"), encoding="utf-8") as f:
            found = json.load(f)
        self.assertEqual([run["like_key"]["verdict"] for run in found["runs"]], [[2, 2], [1, 2]])
        self.assertEqual(found["alike"]["a+b"], {"verdict": [1, 2]})
        self.assertEqual(found["left"], {"a": 0, "b": 0})
        self.assertIn("qwen3.5:9b：verdict 和标准答案一样 2/2（100%）", " ".join(self.log))

    def test_a_job_that_cant_be_read_doesnt_stop_the_others(self):
        self.write({"title": "没写完"}, "a")
        self.assertFalse(self.run_jobs())
        self.assertEqual(len(self.asked), 4)
        self.assertIn("a：这个任务文件读不了", self.log[0])

    def test_watching_it_takes_new_jobs_as_they_come(self):
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 2:
                self.write(dict(JOB, title="第二个"), "第二个")
            if len(waits) == 4:
                raise KeyboardInterrupt
        with mock.patch.object(local_work.time, "sleep", sleep), \
                self.assertRaises(KeyboardInterrupt):
            local_work.run(self.folder, watch=True, log=self.log.append)
        self.assertEqual(len(self.asked), 8)
        self.assertEqual(self.log.count("任务都做完了。"), 2)  # said once after each job


if __name__ == "__main__":
    unittest.main()
