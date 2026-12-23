"""Offline tests of the fine-tuning tool (tools/finetune.py, PR #16 step 8): what it reads,
how it lays a lesson out for the model, and the Modelfile it writes.
No GPU, PyTorch, Unsloth or Ollama is needed: those parts run only on your PC."""

import contextlib
import importlib.util
import io
import json
import os
import struct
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

    def files(self, folder, texts, **weights):
        """A folder with these text files, and a safetensors file for each of weights: {weight:
        (shape, numbers)}, in 32 bits."""
        folder = os.path.join(self.folder, folder)
        os.makedirs(folder, exist_ok=True)
        for name, said in texts.items():
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(said)
        for name, held in weights.items():
            head, data = {"__metadata__": {"format": "pt"}}, b""
            for weight, (shape, numbers) in held.items():
                new = struct.pack(f"<{len(numbers)}f", *numbers)
                head[weight] = {"dtype": "F32", "shape": shape,
                                "data_offsets": [len(data), len(data) + len(new)]}
                data += new
            text = json.dumps(head).encode("utf-8")
            with open(os.path.join(folder, name + ".safetensors"), "wb") as f:
                f.write(len(text).to_bytes(8, "little") + text + data)
        return folder

    def test_what_was_learned_is_put_into_the_base_models_files(self):
        base = self.files("base", {"config.json": "base's", "tokenizer_config.json": "{}",
                                   "README.md": "about it"},
                          one={"a.weight": ([2, 3], [1, 2, 3, 4, 5, 6]), "b.weight": ([2], [7, 8])},
                          two={"c.weight": ([1, 2], [9, 10])})
        settings = {"adapter_config.json": json.dumps({"r": 2, "lora_alpha": 4})}
        learned = {"base_model.model.a.lora_A.weight": ([1, 3], [1, 0, 2]),
                   "base_model.model.a.lora_B.weight": ([2, 1], [1, 10])}
        merged = os.path.join(self.folder, "merged")

        def added(weight, up, down, strength):  # finetune.added() without PyTorch
            weight, up, down = ((shape, struct.unpack(f"<{len(data) // 4}f", data))
                                for _, shape, data in (weight, up, down))
            rows, columns, rank = *weight[0], down[0][0]
            return struct.pack(f"<{rows * columns}f", *(
                weight[1][row * columns + column] + strength * sum(
                    up[1][row * rank + n] * down[1][n * columns + column] for n in range(rank))
                for row in range(rows) for column in range(columns)))

        with mock.patch.object(finetune, "added", side_effect=added):
            lora = self.files("lora", settings, adapter_model=learned)
            self.files("merged", {"config.json": "an earlier run's", "old.json": ""})
            self.assertEqual(finetune.merge(base, lora, merged), 1)
            self.assertEqual(sorted(os.listdir(merged)), [
                "config.json", "one.safetensors", "tokenizer_config.json", "two.safetensors"])
            with open(os.path.join(merged, "config.json"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "base's")  # as llama.cpp's converter can read it
            found = {}
            for name in ("one", "two"):
                path = os.path.join(merged, name + ".safetensors")
                with open(path, "rb") as f:
                    for weight, part in finetune._parts(path).items():
                        kind, shape, data = finetune._read(f, part)
                        found[weight] = (shape, *struct.unpack(f"<{len(data) // 4}f", data))
            self.assertEqual(found, {"a.weight": ([2, 3], 3, 2, 7, 24, 5, 46),
                                     "b.weight": ([2], 7, 8), "c.weight": ([1, 2], 9, 10)})
            # what was learned for another model isn't put in
            for other, wrong in (({"base_model.model.z.lora_A.weight": ([1, 2], [1, 1]),
                                   "base_model.model.z.lora_B.weight": ([1, 1], [1])}, "only 1"),
                                 ({"base_model.model.c.lora_A.weight": ([1, 3], [1, 1, 1]),
                                   "base_model.model.c.lora_B.weight": ([1, 1], [1])}, "c.weight"),
                                 ({"head.modules_to_save.weight": ([1], [1])}, "doesn't know")):
                lora = self.files("lora", settings, adapter_model=dict(learned, **other))
                with self.assertRaisesRegex(ValueError, wrong):
                    finetune.merge(base, lora, merged)

    @unittest.skipUnless(importlib.util.find_spec("torch"), "needs PyTorch")
    def test_what_was_learned_isnt_rounded_away(self):
        import torch
        weight, up, down = (torch.tensor(numbers, dtype=kind) for numbers, kind in (
            ([[1.0, 2.0]], torch.bfloat16), ([[2.0 ** -10]], torch.float32),
            ([[1.0, -1.0]], torch.float32)))  # less than half a step of bf16 at 1
        given = [(kind, list(one.shape), bytearray(one.view(torch.uint8).numpy().tobytes()))
                 for kind, one in (("BF16", weight), ("F32", up), ("F32", down))]
        new = struct.unpack("<2f", finetune.added(*given, 0.5))
        self.assertEqual(new, (1 + 2.0 ** -11, 2 - 2.0 ** -11))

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
        works says which of "rehearse", "teach", "merge", "convert" and "ollama" go well.
        Returns its exit code (or the error it stopped at), what it did, and what it printed."""
        did = []

        def step(name):
            did.append(name)
            return works.get(name, True)

        def teach(args):
            lora = os.path.join(args.work, args.size, "lora")
            os.makedirs(lora, exist_ok=True)
            with open(os.path.join(lora, finetune.LEARNED), "w", encoding="utf-8"):
                pass
            return 0 if step("teach") else 1

        def merge(base, lora, merged):
            os.makedirs(merged, exist_ok=True)
            if not step("merge"):
                raise OSError("The paging file is too small")
            return 128

        def stream(command, cwd=None, env=None):
            if command[2] == "teach":
                return finetune.main(command[2:])  # the options as the tool itself reads them
            if step("convert"):
                with open(command[command.index("--outfile") + 1], "w", encoding="utf-8"):
                    return 0
            return 1

        printed = io.StringIO()
        command = ["train", "--size", "4b", "--lessons", lessons, "--work", self.folder,
                   "--llama-cpp", "llama.cpp", "--convert-python", "python"]
        shown = types.SimpleNamespace(returncode=0)  # ollama show: the model is there
        with mock.patch.multiple(finetune, start_log=lambda path: os.makedirs(
                os.path.dirname(path), exist_ok=True), teach=teach, merge=merge, _stream=stream,
                into_ollama=lambda *given: step("ollama"),
                rehearse=lambda *given: step("rehearse"),
                try_model=lambda name, lesson, words=None: True), \
                mock.patch.object(finetune.subprocess, "run", return_value=shown), \
                contextlib.redirect_stdout(printed):
            try:
                code = finetune.main(command + (["--base", base] if base else []))
            except OSError as error:
                code = str(error)
        return code, did, printed.getvalue()

    def test_a_run_goes_on_from_where_the_last_one_stopped(self):
        lessons = self.write([json.dumps(LESSON, ensure_ascii=False)])
        merged = os.path.join(self.folder, "4b", "merged")
        # a rehearsal that doesn't get through stops it before anything is taught
        self.assertEqual(self.run_train(lessons, {"rehearse": False})[:2], (1, ["rehearse"]))
        self.assertEqual(self.run_train(lessons, {"teach": False})[:2],
                         (1, ["rehearse", "teach"]))
        # Hao's fifth run: the 9B was taught, then Windows had no memory left to merge it
        self.assertEqual(self.run_train(lessons, {"merge": False})[:2],
                         ("The paging file is too small", ["rehearse", "teach", "merge"]))
        # the converter fails: the hours of teaching aren't lost
        code, did, said = self.run_train(lessons, {"convert": False})
        self.assertEqual((code, did), (1, ["merge", "convert"]))
        self.assertIn("An earlier run taught memejudge-4b these 1 lessons", said)
        self.assertTrue(os.path.isdir(merged))
        self.assertEqual(self.run_train(lessons, {"ollama": False})[:2],
                         (1, ["convert", "ollama"]))
        self.assertFalse(os.path.exists(merged))
        self.assertEqual(self.run_train(lessons, {})[:2], (0, ["ollama"]))
        code, did, said = self.run_train(lessons, {})
        self.assertEqual((code, did), (0, []))
        self.assertIn("memejudge-4b is in Ollama already", said)
        # other lessons are taught afresh; the rehearsal's small model isn't rehearsed
        lessons = self.write([json.dumps(LESSON, ensure_ascii=False)] * 2)
        self.assertEqual(self.run_train(lessons, {})[:2],
                         (0, ["rehearse", "teach", "merge", "convert", "ollama"]))
        self.assertEqual(self.run_train(lessons, {}, base=self.folder)[:2],
                         (0, ["teach", "merge", "convert", "ollama"]))

    def test_the_rehearsal_is_every_step_with_a_small_model_once_for_a_version(self):
        args = types.SimpleNamespace(work=self.folder, size="9b", llama_cpp="llama.cpp",
                                     convert_python="python", bits=16, length=8192)
        lessons = [dict(LESSON, key=str(n), messages=LESSON["messages"][:2] + [
            {"role": "assistant", "content": "x" * n}]) for n in range(1, 30)]
        ran, codes = [], []

        def stream(command, cwd=None, env=None):
            ran.append(command[2:])
            if command[2] == "train":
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
        self.assertEqual([command[0] for command in ran[:2]], ["small", "train"])
        for command in ran[:2]:
            given = dict(zip(command[1::2], command[2::2]))
            self.assertEqual([given[f"--{name}"] for name in ("size", "base", "name", "work",
                                                              "epochs")],
                             ["9b", small, finetune.REHEARSAL_NAME, folder, "1"])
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
