"""Offline tests of the fine-tuning tool (tools/finetune.py, PR #16 step 8): what it reads,
how it lays a lesson out for the model, and the Modelfile it writes.
No GPU, PyTorch, Unsloth or Ollama is needed: those parts run only on your PC."""

import importlib.util
import json
import os
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("finetune",
                                              os.path.join(HERE, "tools", "finetune.py"))
finetune = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(finetune)

LESSON = {"key": "lol:阿一古", "decision": "Add", "messages": [
    {"role": "system", "content": "判断它是不是梗"},
    {"role": "user", "content": json.dumps({"phrase": "阿一古"}, ensure_ascii=False)},
    {"role": "assistant", "content": json.dumps({"kind": "meme", "meaning": "口头禅"},
                                                ensure_ascii=False)}]}


class FakeTokenizer:
    """One token a character, and a chat template like Qwen's with thinking off."""

    def __init__(self):
        self.asked = []

    def apply_chat_template(self, messages, tokenize, add_generation_prompt, enable_thinking):
        self.asked.append((tokenize, add_generation_prompt, enable_thinking))
        return "".join(f"<{m['role']}>{m['content']}" for m in messages) + \
            ("<assistant><think></think>" if add_generation_prompt and not enable_thinking
             else "<assistant>")

    def __call__(self, text, add_special_tokens):
        return {"input_ids": [ord(c) for c in text]}


class FinetuneToolTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def write(self, lines):
        path = os.path.join(self.folder, "train.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in lines))
        return path

    def test_it_reads_the_lessons_and_turns_down_a_line_that_isnt_one(self):
        good = json.dumps(LESSON, ensure_ascii=False)
        self.assertEqual(finetune.read_lessons(self.write([good, "", good])), [LESSON, LESSON])
        two = dict(LESSON, messages=LESSON["messages"][:2])
        with self.assertRaisesRegex(ValueError, "line 2 .* isn't a lesson"):
            finetune.read_lessons(self.write([good, json.dumps(two)]))
        with self.assertRaisesRegex(ValueError, "line 1"):
            finetune.read_lessons(self.write(["not json"]))
        with self.assertRaisesRegex(ValueError, "no lessons: run py -m memelearner exam data"):
            finetune.read_lessons(self.write([]))

    def test_the_model_learns_only_the_answer_to_the_question_as_the_judge_asks_it(self):
        tokenizer = FakeTokenizer()
        rows, left_out = finetune.tokenized([LESSON], tokenizer)
        self.assertEqual(left_out, 0)
        asked = ("<system>判断它是不是梗<user>" + LESSON["messages"][1]["content"] +
                 "<assistant><think></think>")
        answer = LESSON["messages"][2]["content"] + finetune.END
        row = rows[0]
        self.assertEqual(row["input_ids"], [ord(c) for c in asked + answer])
        self.assertEqual(row["labels"], [-100] * len(asked) + [ord(c) for c in answer])
        self.assertEqual(row["attention_mask"], [1] * len(asked + answer))
        self.assertEqual(tokenizer.asked, [(False, True, False)])  # thinking off, as the judge
        # Too long for the length: left out
        rows, left_out = finetune.tokenized([LESSON], tokenizer, length=len(asked))
        self.assertEqual((rows, left_out), ([], 1))
        # The template from the processor, the tokens from its tokenizer
        template = FakeTokenizer()
        finetune.tokenized([LESSON], FakeTokenizer(), template=template)
        self.assertEqual(len(template.asked), 1)

    def test_the_question_ends_with_an_empty_think_as_ollama_writes_it_with_thinking_off(self):
        class Plain(FakeTokenizer):  # a template that knows nothing of thinking
            def apply_chat_template(self, messages, **options):
                return "<|im_start|>user\n" + messages[1]["content"] + "<|im_end|>\n" + \
                    finetune.ANSWER_STARTS
        self.assertTrue(finetune.prompt_of(LESSON, Plain()).endswith(
            finetune.ANSWER_STARTS + finetune.THINK_OFF))

        class Processor(FakeTokenizer):  # one that wants each message's text as a part
            def apply_chat_template(self, messages, **options):
                if isinstance(messages[0]["content"], str):
                    raise TypeError("content must be a list of parts")
                return messages[1]["content"][0]["text"] + "<assistant><think></think>"
        self.assertEqual(finetune.prompt_of(LESSON, Processor()),
                         LESSON["messages"][1]["content"] + "<assistant><think></think>")

    def test_the_modelfile_takes_the_base_models_template_but_not_its_weights(self):
        shown = "\n".join([
            '# Modelfile generated by "ollama show"',
            "# To build a new Modelfile based on this, replace FROM with:",
            "# FROM qwen3.5:9b", "",
            r"FROM G:\Ollama\models\blobs\sha256-abc",
            'TEMPLATE """{{ .System }}',
            "FROM inside the template stays",
            '{{ .Prompt }}"""',
            "RENDERER qwen3.5", "PARSER qwen3.5",
            "PARAMETER top_k 20", 'LICENSE """Apache', '# a heading in it', '"""'])
        made = finetune.modelfile(shown, "memejudge-9b-q8_0.gguf")
        self.assertTrue(made.startswith("FROM ./memejudge-9b-q8_0.gguf\n"))
        self.assertNotIn("sha256-abc", made)
        self.assertNotIn("ollama show", made)
        for kept in ("FROM inside the template stays", "RENDERER qwen3.5", "PARSER qwen3.5",
                     "PARAMETER top_k 20", "# a heading in it"):
            self.assertIn(kept, made)
        self.assertEqual(finetune.modelfile("", "x.gguf"), "FROM ./x.gguf\n")

    def test_it_says_how_long_in_words_to_read(self):
        self.assertEqual([finetune.clock(s) for s in (40, 720, 7500)],
                         ["40 s", "12 min", "2 h 05 min"])

    def test_triton_goes_with_pytorch_as_triton_windows_readme_has_it(self):
        # Hao's first run: Unsloth capped PyTorch at 2.14 and the newest Triton came along
        self.assertEqual(finetune.minor("2.14.1+cu132"), "2.14")
        self.assertEqual(finetune.minor("3.9.0.post30"), "3.9")
        self.assertIn("goes with Triton 3.8", finetune.triton_mismatch("2.14.1+cu132",
                                                                      "3.9.0.post30"))
        self.assertEqual(finetune.triton_mismatch("2.14.1+cu132", "3.8.0.post29"), "")
        self.assertEqual(finetune.triton_wanted("2.14.1+cu132"), "triton-windows>=3.8,<3.9")
        self.assertEqual(finetune.triton_wanted("2.15.0"), "triton-windows>=3.9,<3.10")
        self.assertEqual(finetune.triton_mismatch("9.1.0", "3.9.0"), "")  # one it doesn't know
        self.assertEqual(finetune.triton_wanted("9.1.0"), "")

    def test_tinycc_is_tried_on_small_files_then_on_tritons_own_as_triton_builds_it(self):
        steps = finetune.tcc_steps("T\\tcc.exe", "P\\Include", ["P\\libs"], "python313",
                                   "T\\nvidia", "W\\cc-test")
        self.assertEqual([what for what, _ in steps][:3], [
            "TinyCC's version", "a tiny program", "the tiny program, run"])
        self.assertEqual(steps[2][1], [os.path.join("W\\cc-test", "hello.exe")])
        driver = steps[-1][1]
        self.assertEqual(driver[:8], ["T\\tcc.exe", os.path.join("T\\nvidia", "driver.c"),
                                      "-O3", "-std=c11", "-shared", "-Wno-psabi", "-o",
                                      "cuda_utils.pyd"])
        for flag in ("-IP\\Include", "-LP\\libs", "-lcuda", "-lpython313",
                     "-I" + os.path.join("T\\nvidia", "include")):
            self.assertIn(flag, driver)
        self.assertIn("-lpython313", steps[3][1])
        self.assertTrue(compile(finetune.TRITON_TEST, "triton-test.py", "exec"))

    def headers(self, line):
        """A folder of Python's headers whose pyconfig.h has this line."""
        include = os.path.join(self.folder, "Include")
        os.makedirs(os.path.join(include, "cpython"), exist_ok=True)
        for name, said in (("Python.h", '#include "pyconfig.h"\n'), ("cpython/object.h", "\n"),
                           ("pyconfig.h", f"#ifndef Py_GIL_DISABLED\n{line}\n#endif\n"
                                          "#ifdef Py_GIL_DISABLED\n#endif\n")):
            with open(os.path.join(include, name), "w", encoding="utf-8") as f:
                f.write(said)
        return include

    def test_python_3134s_wrong_headers_are_put_right_in_a_copy(self):
        # Hao's second run: python.org's 3.13.4 for Windows has the free-threaded Python's
        # pyconfig.h (gh-135151), so TinyCC couldn't link Triton's helper (_Py_DecRefShared)
        wrong = "#define Py_GIL_DISABLED 1"
        include = self.headers(wrong)
        with mock.patch("sysconfig.get_config_var", return_value=0):
            copy = finetune.right_headers(self.folder, include)
            self.assertEqual(copy, os.path.join(self.folder, finetune.HEADERS))
            with open(os.path.join(copy, "pyconfig.h"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "#ifndef Py_GIL_DISABLED\n\n#endif\n"
                                           "#ifdef Py_GIL_DISABLED\n#endif\n")
            self.assertTrue(os.path.exists(os.path.join(copy, "cpython", "object.h")))
            self.assertEqual(finetune.right_headers(self.folder, copy), "")  # it is right now
            with open(os.path.join(include, "pyconfig.h"), encoding="utf-8") as f:
                self.assertIn(wrong, f.read())  # Python's own stay as they are
            # the headers every other Python has: the line is there, commented out
            right = self.headers("/* #define Py_GIL_DISABLED 1 */")
            self.assertEqual(finetune.right_headers(self.folder, right), "")
            self.assertEqual(finetune.right_headers(self.folder, self.folder), "")  # none
        with mock.patch("sysconfig.get_config_var", return_value=1):  # really free-threaded
            self.assertEqual(finetune.right_headers(self.folder, self.headers(wrong)), "")

    def test_triton_builds_with_those_headers_first_and_plain_paths(self):
        build = types.SimpleNamespace(_cc_cmd=lambda *given: given)
        fakes = {"triton": types.ModuleType("triton"),
                 "triton.runtime": types.SimpleNamespace(build=build)}
        given = ("tcc.exe", "\\\\?\\G:\\t\\driver.c", "\\\\?\\UNC\\pc\\x.pyd", ["nvidia"], ["libs"],
                 ["cuda"], [], "c")
        with mock.patch.dict("sys.modules", fakes):
            finetune.mend_build("W\\python-include")
        self.assertEqual(build._cc_cmd(*given),
                         ("tcc.exe", "G:\\t\\driver.c", "\\\\?\\UNC\\pc\\x.pyd",
                          ["W\\python-include", "nvidia"], ["libs"], ["cuda"], [], "c"))
        script = finetune.triton_test("W\\python-include")
        self.assertTrue(compile(script, "triton-test.py", "exec"))
        self.assertLess(script.index("import torch"), script.index("import finetune"))
        self.assertIn("finetune.mend_build('W\\\\python-include')", script)

    def test_it_tries_the_other_c_compilers_the_pc_has(self):
        with mock.patch.object(finetune, "msvc_compiler", return_value="V\\cl.exe"), \
                mock.patch.object(finetune.shutil, "which",
                                  side_effect=lambda name: {"gcc": "M\\gcc.exe"}.get(name)):
            self.assertEqual([path for _, path in finetune.other_compilers()],
                             ["V\\cl.exe", "M\\gcc.exe"])
        with mock.patch.object(finetune, "msvc_compiler", return_value=None), \
                mock.patch.object(finetune.shutil, "which", return_value=None):
            self.assertEqual(finetune.other_compilers(), [])


if __name__ == "__main__":
    unittest.main()
