"""Offline tests of the fine-tuning tool (tools/finetune.py, PR #16 step 8): what it reads,
how it lays a lesson out for the model, and the Modelfile it writes.
No GPU, PyTorch, Unsloth or Ollama is needed: those parts run only on your PC."""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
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

    def test_the_merged_model_gets_the_base_models_own_tokenizer_files(self):
        # transformers 5 writes a tokenizer class that llama.cpp's converter doesn't know
        base, merged = os.path.join(self.folder, "base"), os.path.join(self.folder, "merged")
        for folder, name, said in ((base, "tokenizer_config.json", "Qwen2Tokenizer"),
                                   (base, "vocab.json", "{}"), (base, "config.json", "base's"),
                                   (merged, "tokenizer_config.json", "Qwen3_5Tokenizer"),
                                   (merged, "config.json", "merged's")):
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(said)
        self.assertEqual(finetune.own_tokenizer(base, merged),
                         ["tokenizer_config.json", "vocab.json"])
        for name, said in (("tokenizer_config.json", "Qwen2Tokenizer"),
                           ("config.json", "merged's")):
            with open(os.path.join(merged, name), encoding="utf-8") as f:
                self.assertEqual(f.read(), said)

    def test_the_gguf_file_has_the_weights_as_an_older_ollama_reads_them(self):
        # Hao's fourth run: the newest llama.cpp joins them two by two, and his Ollama said
        # "tensor 'blk.0.ssm_beta.weight' not found"
        llama = os.path.join(self.folder, "llama.cpp")
        os.makedirs(os.path.join(llama, "conversion"))
        for name, said in (("conversion/__init__.py", ""),
                           ("conversion/qwen.py", "class Qwen3_5TextModel:\n"
                                                  "    _SHARED_INPUT_MERGES = ('joined',)\n"),
                           ("convert_hf_to_gguf.py",
                            "import sys\nfrom conversion.qwen import Qwen3_5TextModel as model\n"
                            "if __name__ == '__main__':\n"
                            "    print(model._SHARED_INPUT_MERGES, sys.argv[1:], __file__)\n"
                            "    sys.exit(3)\n")):
            with open(os.path.join(llama, name), "w", encoding="utf-8") as f:
                f.write(said)
        ran = subprocess.run([sys.executable, finetune.__file__, "convert", llama, "merged",
                              "--outfile", "x.gguf", "--no-mtp"], capture_output=True, text=True)
        script = os.path.join(llama, "convert_hf_to_gguf.py")
        self.assertEqual(ran.stdout.strip(), "() ['merged', '--outfile', 'x.gguf', '--no-mtp'] "
                                             + script, ran.stderr)
        self.assertEqual(ran.returncode, 3)  # what the converter says of itself comes through

    def run_train(self, lessons, works, base=None):
        """train() with everything that needs a GPU, llama.cpp or Ollama played by stand-ins:
        works says which of "teach", "gguf", "ollama" and "rehearse" go well. Returns its
        exit code, what it did, and what it printed."""
        did = []

        def teach(args, base, lessons, folder, merged):
            did.append("teach")
            os.makedirs(merged, exist_ok=True)
            return works.get("teach", True)

        def convert(command, cwd=None, env=None):
            did.append("gguf")
            if works.get("gguf", True):
                with open(command[command.index("--outfile") + 1], "w", encoding="utf-8"):
                    pass
            return 0 if works.get("gguf", True) else 1

        def into_ollama(size, name, folder, gguf):
            did.append("ollama")
            return works.get("ollama", True)

        def rehearse(args, lessons):
            did.append("rehearse")
            return works.get("rehearse", True)

        printed = io.StringIO()
        command = ["train", "--size", "4b", "--lessons", lessons, "--work", self.folder,
                   "--llama-cpp", "llama.cpp", "--convert-python", "python"]
        shown = types.SimpleNamespace(returncode=0)  # ollama show: the model is there
        with mock.patch.multiple(finetune, start_log=lambda path: os.makedirs(
                os.path.dirname(path), exist_ok=True), teach=teach, _stream=convert,
                into_ollama=into_ollama, rehearse=rehearse,
                try_model=lambda name, lesson, words=None: True), \
                mock.patch.object(finetune.subprocess, "run", return_value=shown), \
                contextlib.redirect_stdout(printed):
            code = finetune.main(command + (["--base", base] if base else []))
        return code, did, printed.getvalue()

    def test_a_run_goes_on_from_where_the_last_one_stopped(self):
        lessons = self.write([json.dumps(LESSON, ensure_ascii=False)])
        merged = os.path.join(self.folder, "4b", "merged")
        # a rehearsal that doesn't get through stops it before anything is taught
        self.assertEqual(self.run_train(lessons, {"rehearse": False})[:2], (1, ["rehearse"]))
        # the converter fails: the hours of teaching aren't lost
        self.assertEqual(self.run_train(lessons, {"gguf": False})[:2],
                         (1, ["rehearse", "teach", "gguf"]))
        self.assertTrue(os.path.isdir(merged))
        self.assertEqual(self.run_train(lessons, {"ollama": False})[:2], (1, ["gguf", "ollama"]))
        self.assertFalse(os.path.exists(merged))
        self.assertEqual(self.run_train(lessons, {})[:2], (0, ["ollama"]))
        code, did, said = self.run_train(lessons, {})
        self.assertEqual((code, did), (0, []))
        self.assertIn("memejudge-4b is in Ollama already", said)
        # other lessons are taught afresh; the rehearsal's small model isn't rehearsed
        lessons = self.write([json.dumps(LESSON, ensure_ascii=False)] * 2)
        self.assertEqual(self.run_train(lessons, {})[:2],
                         (0, ["rehearse", "teach", "gguf", "ollama"]))
        self.assertEqual(self.run_train(lessons, {}, base=self.folder)[:2],
                         (0, ["teach", "gguf", "ollama"]))

    def test_the_rehearsal_is_every_step_with_a_small_model_once_for_a_version(self):
        args = types.SimpleNamespace(work=self.folder, size="9b", llama_cpp="llama.cpp",
                                     convert_python="python", bits=16, length=8192)
        lessons = [dict(LESSON, key=str(n), messages=LESSON["messages"][:2] + [
            {"role": "assistant", "content": "x" * n}]) for n in range(1, 30)]
        ran, codes = [], []

        def stream(command, cwd=None, env=None):
            ran.append(command[2:])
            if "--lessons" in command:
                taught = finetune.read_lessons(command[command.index("--lessons") + 1])
                ran.append([lesson["key"] for lesson in taught])
            return codes.pop(0)

        def rehearse():
            ran.clear()
            with mock.patch.multiple(finetune, _stream=stream, _installed=lambda name: "1"), \
                    mock.patch.object(finetune.subprocess, "run") as removed, \
                    contextlib.redirect_stdout(io.StringIO()):
                return finetune.rehearse(args, lessons), removed.call_args_list

        folder = os.path.join(self.folder, finetune.REHEARSAL)
        codes[:] = [0, 1]
        worked, removed = rehearse()
        self.assertFalse(worked)
        self.assertTrue(os.path.isdir(folder))  # kept, to see what went wrong
        small = folder.replace(os.sep, "/") + "/Qwen3.5-9B"
        self.assertEqual(ran[0], ["small", "--size", "9b", "--out", small])
        self.assertEqual(ran[1][:7], ["train", "--size", "9b", "--base", small, "--name",
                                      finetune.REHEARSAL_NAME])
        self.assertEqual(ran[2], [str(n) for n in range(22, 30)])  # the longest: two steps
        self.assertEqual(removed[0].args[0], ["ollama", "rm", finetune.REHEARSAL_NAME])
        codes[:] = [0, 0]
        self.assertTrue(rehearse()[0])
        self.assertFalse(os.path.exists(folder))
        self.assertTrue(rehearse()[0])
        self.assertEqual(ran, [])  # it went well already with this tool and these versions
        with mock.patch.object(finetune, "rehearsal_key", return_value="a newer Unsloth"):
            codes[:] = [1]
            self.assertFalse(rehearse()[0])

    def test_the_first_question_only_asks_whether_ollama_can_run_the_model(self):
        def answers(said, status=None):
            def ask(path, body):
                asked.append(body["options"])
                if status:
                    raise urllib.error.HTTPError(path, status, "", {}, io.BytesIO(said))
                return {"message": {"content": said}}
            asked = []
            with mock.patch.object(finetune, "_ollama_json", side_effect=ask), \
                    contextlib.redirect_stdout(io.StringIO()):
                return finetune.try_model("memejudge-4b", LESSON, words=16), asked

        self.assertEqual(answers('{"kind": "meme"}'), (True, [dict(
            finetune.JUDGE_OPTIONS, num_predict=16)]))
        self.assertTrue(answers("{}")[0])  # a poor answer is for the exam to mark
        self.assertTrue(answers(b"prediction aborted, token repeat limit reached", 500)[0])
        self.assertFalse(answers(b"unable to load model", 500)[0])


if __name__ == "__main__":
    unittest.main()
