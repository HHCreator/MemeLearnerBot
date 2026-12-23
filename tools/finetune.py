"""Teach a local model how you decide what is a meme (PR #16 step 8): LoRA fine-tuning of
Qwen3.5 on the exam's lessons (py -m memelearner exam data: the exam's train part, your
decisions as the answers), then into Ollama as memejudge-4b or memejudge-9b, so the exam
scores it on its test part like any other model (py -m memelearner exam run --model ...).

    python tools/finetune.py check --work DIR [--uv UV]
    python tools/finetune.py train --size 9b --lessons TRAIN.jsonl --work DIR
                             --llama-cpp DIR --convert-python PYTHON [--epochs 2] [--bits 16]

It runs in a Python of its own with PyTorch for CUDA and Unsloth (finetune-test.bat makes
it in test-run\\finetune), not in the bot's, which stays free of them. The model comes
from Hugging Face (unsloth/Qwen3.5-4B or -9B: the same weights as Ollama's qwen3.5); the
GGUF file Ollama takes is made by llama.cpp's converter, in a Python of its own too (it
pins its own versions). Ollama's qwen3.5 of the same size gives the chat template.

A lesson is asked exactly as the judge asks (the judge's instructions with your rules, then
the question) with thinking off, as the judge asks it; the model learns only the answer.

Before the first long training it rehearses (rehearse): every step once, from teaching to a
question in Ollama, with an untrained model of the same width but 4 layers deep, so a step
that doesn't work on this PC shows in minutes, not after hours. And a run goes on from
where the last one stopped (taught.json): what was taught isn't taught again because the
GGUF file or Ollama failed; a model already in Ollama with these lessons is left alone.

Teaching runs in a Python of its own (teach), so that its memory is free again before what
was learned is put into the model. That is done from file to file (merge), one weight at a
time. Unsloth's own way does it in the Python that just taught, with the model still
loaded, and for the 9B model that was more than Windows would give on a PC with 32 GB of
memory ("The paging file is too small for this operation to complete").

Triton: Unsloth's speed-ups and Qwen3.5's linear attention are Triton kernels, and Triton
builds a small C helper the first time, with the TinyCC it brings (or with Microsoft's C
compiler, CC). check makes sure that works before anything is downloaded for training: it
pairs Triton with PyTorch as triton-windows' README has it (with --uv it installs the
Triton that goes), runs a small kernel in a Python of its own so what the C compiler says
lands in the log, and, if it fails, shows TinyCC's own words on small files and tries the
other C compilers the PC has: Microsoft's, gcc, clang (train then builds with that one too).
Python 3.13.4 from python.org's Windows installer came with the free-threaded Python's
headers by mistake (gh-135151, put right in 3.13.5), so nothing in C builds against it:
the helper is then built with a corrected copy of them (right_headers), and your Python
stays as it is.

Memory: LoRA on the model in 16 bits, as Unsloth advises for Qwen3.5 (in 4 bits it loses
more than usual). The 4B model needs about 10 GB; the 9B one about 22 GB, more than a
16 GB card has. Left to Windows, the rest would spill into shared GPU memory (system
memory, over PCIe) wherever the driver puts it, which Unsloth says crawls; so Unsloth's
Block Swap decides it instead (offload_layers="auto"): the layers that don't fit stay in
system memory and each is brought to the GPU just before it is needed. Slower than a
model that fits, much faster than the spill. --bits 8 roughly halves the memory instead.

Writes in DIR/<size>/: lora/ (what was learned: small), memejudge-<size>-q8_0.gguf (the
model with it, for Ollama), Modelfile, taught.json (how far it got, with which lessons) and
train-log.txt (all it printed).
"""

import argparse
import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASES = {"4b": "unsloth/Qwen3.5-4B", "9b": "unsloth/Qwen3.5-9B"}  # on Hugging Face
TEMPLATES = {"4b": "qwen3.5:4b", "9b": "qwen3.5:9b"}  # in Ollama: their chat template
LENGTH = 8192  # tokens a lesson may have (the exam's have about 5,000); longer ones are left out
EPOCHS = 2  # times it goes through the lessons
RANK = 16  # LoRA's size, as Unsloth's Qwen3.5 guide has it
TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
RATE = 2e-4
BATCH = 4  # lessons per step: one at a time, the steps' changes added up over BATCH of them
END = "<|im_end|>"  # where Qwen's answer ends
JUDGE_OPTIONS = {"temperature": 0.2, "num_ctx": 8192}  # as the judge asks (judging.py)
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA.startswith("http"):
    OLLAMA = "http://" + OLLAMA
FREE_GB = 60  # free space it wants on the drive before starting
MEMORY_HELP = (
    "The GPU ran out of memory. Close what else uses it (a game, or a model Ollama still "
    "holds: ollama ps, then ollama stop NAME) and run it again; or run it with --bits 8 "
    "(about half the memory).")
COMPILER = "c-compiler.txt"  # in --work: the C compiler Triton works with, when not TinyCC
HEADERS = "python-include"  # in --work: Python's C headers put right, when its own are wrong
PROGRESS = "taught.json"  # in --work/<size>: how far it got, and with which lessons
REHEARSAL = "rehearsal"  # in --work: the rehearsal's folder, gone again when all worked
REHEARSED = "rehearsed.txt"  # in --work: the tool and versions the rehearsal went well with
REHEARSAL_NAME = "memejudge-rehearsal"  # the rehearsal's model in Ollama, removed after it
REHEARSAL_LAYERS = 4  # three of Qwen3.5's four layers are linear attention, the fourth full
SMALL_FILES = ["*.json", "*.txt", "*.jinja"]  # a model's files on Hugging Face but its weights
LEARNED = "adapter_model.safetensors"  # in lora/: what was learned


# -- what it prints ---------------------------------------------------------------------------

class _Tee:
    """Writes to the console and to the log at once."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        try:
            self.stream.write(text)
        except UnicodeEncodeError:  # a console that can't show some characters
            self.stream.write(text.encode("ascii", "replace").decode("ascii"))
        self.log.write(text)
        self.log.flush()
        return len(text)

    def flush(self):
        self.stream.flush()
        self.log.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self.stream, name)


def start_log(path):
    """Everything printed from now on goes to path too (appended)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    log = open(path, "a", encoding="utf-8", errors="replace")
    log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(sys.argv[1:])}\n")
    sys.stdout = _Tee(sys.__stdout__, log)
    sys.stderr = _Tee(sys.__stderr__, log)


def clock(seconds):
    """A length of time to read: 40 s, 12 min, 2 h 05 min."""
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def _stream(command, cwd=None, env=None):
    """Run a command, printing what it prints as it goes; its exit code."""
    print("> " + " ".join(f'"{part}"' if " " in part else part for part in command))
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                               errors="replace")
    for line in process.stdout:
        print("  " + line.rstrip())
    return process.wait()


# -- the lessons ------------------------------------------------------------------------------

def read_lessons(path):
    """The lessons exam data wrote (one JSON line each): [{"key", "decision", "messages":
    [system, user, assistant]}]. Raises ValueError for a line that isn't one, or none."""
    found = []
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                lesson = json.loads(line)
                roles = [message["role"] for message in lesson["messages"]]
                texts = [message["content"] for message in lesson["messages"]]
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"line {number} of {path} isn't a lesson: {error}")
            if roles != ["system", "user", "assistant"] or not all(
                    isinstance(text, str) and text for text in texts):
                raise ValueError(f"line {number} of {path} isn't a lesson: its messages are "
                                 f"{roles}")
            found.append(lesson)
    if not found:
        raise ValueError(f"{path} has no lessons: run py -m memelearner exam data first")
    return found


THINK_OFF = "<think>\n\n</think>\n\n"  # what Qwen's template puts before an answer, thinking off
ANSWER_STARTS = "<|im_start|>assistant\n"


def prompt_of(lesson, template):
    """A lesson's question as the model sees it when the judge asks: the chat template
    (template: what has it, the tokenizer or the processor) with the judge's instructions
    and the question, thinking off (an empty think, as Ollama writes it when the judge sends
    think: false), up to where its answer starts."""
    messages = lesson["messages"][:2]
    options = {"tokenize": False, "add_generation_prompt": True, "enable_thinking": False}
    try:
        prompt = template.apply_chat_template(messages, **options)
    except Exception:  # a processor that wants each message's text as a part
        prompt = template.apply_chat_template(
            [{"role": m["role"], "content": [{"type": "text", "text": m["content"]}]}
             for m in messages], **options)
    if prompt.endswith(ANSWER_STARTS):  # a template that didn't write the empty think
        prompt += THINK_OFF
    return prompt


def tokenized(lessons, tokenizer, length=LENGTH, template=None):
    """The lessons as the model learns them: [{"input_ids", "attention_mask", "labels"}],
    the question's tokens then the answer's (ending with END); it learns only the answer
    (the question's labels are -100). A lesson longer than length tokens is left out.
    template: what has the chat template (default the tokenizer). Returns (rows, how many
    were left out)."""
    rows, left_out = [], 0
    for lesson in lessons:
        asked = tokenizer(prompt_of(lesson, template or tokenizer),
                          add_special_tokens=False)["input_ids"]
        answer = tokenizer(lesson["messages"][2]["content"] + END,
                           add_special_tokens=False)["input_ids"]
        if len(asked) + len(answer) > length:
            left_out += 1
            continue
        rows.append({"input_ids": asked + answer, "attention_mask": [1] * (len(asked) + len(answer)),
                     "labels": [-100] * len(asked) + answer})
    return rows, left_out


# -- into Ollama ------------------------------------------------------------------------------

def modelfile(shown, gguf):
    """A Modelfile for the GGUF file gguf (a name beside the Modelfile) from what `ollama
    show --modelfile` says of the base model: its template, renderer, parser and parameters,
    without its FROM lines (its own weights) and comments; "" from Ollama gives a FROM alone."""
    kept, inside = [], False
    for line in shown.splitlines():
        if not inside and re.match(r"\s*(#|FROM\b)", line, re.I):
            continue
        kept.append(line)
        if line.count('"""') % 2:
            inside = not inside
    body = "\n".join(kept).strip("\n")
    return f"FROM ./{gguf}\n" + (body + "\n" if body else "")


def _ollama_json(path, body=None, timeout=600):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(OLLAMA + path, data=data,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def try_model(name, lesson, words=None):
    """Ask the new model one lesson's question the way the judge does (words: at most that
    many tokens of answer) and print the answer. Whether Ollama can run it: how good its
    answers are is for the exam to say."""
    body = {"model": name, "messages": lesson["messages"][:2], "stream": False,
            "format": "json", "think": False, "options": dict(JUDGE_OPTIONS)}
    if words:
        body["options"]["num_predict"] = words
    started = time.monotonic()
    reply = None
    while reply is None:
        try:
            reply = _ollama_json("/api/chat", body)
        except urllib.error.HTTPError as error:
            said = error.read().decode("utf-8", "replace")
            if "repeat limit" in said:  # it ran, and went round in circles, as any may do once
                print(f"{name} repeated itself on this one; the judge asks such a question again.")
                return True
            if "think" not in said or "think" not in body:
                print(f"Ollama couldn't run {name}: {said}")
                return False
            body.pop("think")  # a template that knows nothing of thinking, as judging.py does
        except (urllib.error.URLError, OSError) as error:
            print(f"Couldn't ask Ollama: {error}")
            return False
    text = (reply.get("message") or {}).get("content", "")
    print(f"{name} answered in {clock(time.monotonic() - started)}: {text[:300]}")
    print(f"(the lesson's answer: {lesson['messages'][2]['content'][:300]})")
    return True


def convert(llama_cpp, options):
    """Run llama.cpp's converter with these options (in its own Python: train starts it), so
    that the file has the weights of Qwen3.5's linear attention one by one, as Ollama has
    read them since Qwen3.5 came out. The newest llama.cpp joins them two by two
    (attn_qkv_gate, ssm_beta_alpha), and an Ollama a little older stops at that ("tensor
    'blk.0.ssm_beta.weight' not found"); the newer ones read both."""
    script = os.path.join(llama_cpp, "convert_hf_to_gguf.py")
    sys.path[0] = llama_cpp  # as when the script itself is run
    sys.path.insert(1, os.path.join(llama_cpp, "gguf-py"))
    try:
        from conversion.qwen import Qwen3_5TextModel
        Qwen3_5TextModel._SHARED_INPUT_MERGES = ()
    except ImportError:  # a llama.cpp laid out otherwise, or one that says itself what's wrong
        print("(This llama.cpp's converter isn't the one this tool knows: used as it is.)")
    sys.argv = [script, *options]
    runpy.run_path(script, run_name="__main__")


def into_ollama(size, name, folder, gguf):
    """ollama create name from the GGUF file in folder, with the template of Ollama's
    qwen3.5 of that size. Whether it worked."""
    shown = subprocess.run(["ollama", "show", TEMPLATES[size], "--modelfile"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    if shown.returncode != 0:
        print(f"Ollama doesn't have {TEMPLATES[size]} to take its chat template from "
              f"(ollama pull {TEMPLATES[size]}): {shown.stderr.strip()}")
        return False
    path = os.path.join(folder, "Modelfile")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(modelfile(shown.stdout, gguf))
    return _stream(["ollama", "create", name, "-f", path], cwd=folder) == 0


# -- Triton -----------------------------------------------------------------------------------

# PyTorch's minor versions and the Triton minor version each works with, from triton-windows'
# README ("Each PyTorch minor version is only guaranteed to work with a specific Triton minor
# version"). Unsloth leaves triton-windows unpinned, so an install takes the newest Triton,
# which can be a minor version ahead of the PyTorch Unsloth caps (2.14 with Triton 3.9).
TRITON_FOR_TORCH = {"2.10": "3.6", "2.11": "3.6", "2.12": "3.7", "2.13": "3.7", "2.14": "3.8",
                    "2.15": "3.9"}

# The test of triton-windows' README: a kernel that adds two tensors on the GPU. The first
# kernel makes Triton build its C helper (cuda_utils), which is where the compiler comes in.
TRITON_TEST = '''import torch
import triton
import triton.language as tl


@triton.jit
def add_kernel(x_ptr, y_ptr, output_ptr, n_elements, BLOCK_SIZE: tl.constexpr):
    offsets = tl.program_id(axis=0) * BLOCK_SIZE + tl.arange(0, BLOCK_SIZE)
    mask = offsets < n_elements
    x = tl.load(x_ptr + offsets, mask=mask)
    y = tl.load(y_ptr + offsets, mask=mask)
    tl.store(output_ptr + offsets, x + y, mask=mask)


a = torch.rand(3, device="cuda")
out = torch.empty_like(a)
add_kernel[(1,)](a, a, out, a.numel(), BLOCK_SIZE=1024)
torch.cuda.synchronize()
assert torch.allclose(out, a + a), (out, a + a)
print("Triton", triton.__version__, "built and ran a kernel on the GPU.")
'''


def minor(version):
    """The minor version: "2.14.1+cu132" -> "2.14", "3.9.0.post30" -> "3.9"."""
    return ".".join(re.findall(r"\d+", version)[:2])


def triton_wanted(torch_version):
    """The pip requirement for the Triton that goes with this PyTorch ("triton-windows>=3.8,
    <3.9"), or "" for a PyTorch TRITON_FOR_TORCH doesn't know."""
    wanted = TRITON_FOR_TORCH.get(minor(torch_version))
    if not wanted:
        return ""
    major, number = wanted.split(".")
    return f"triton-windows>={wanted},<{major}.{int(number) + 1}"


def triton_mismatch(torch_version, triton_version):
    """What is wrong with the pair, or "" (also for a PyTorch TRITON_FOR_TORCH doesn't know)."""
    wanted = TRITON_FOR_TORCH.get(minor(torch_version))
    if wanted and minor(triton_version) != wanted:
        return (f"PyTorch {minor(torch_version)} goes with Triton {wanted}, and this one has "
                f"Triton {triton_version}")
    return ""


def _installed(*names):
    from importlib import metadata
    for name in names:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return ""


def _show(said, limit=400):
    lines = said.rstrip().splitlines()
    for line in lines[:limit]:
        print("    " + line)
    if len(lines) > limit:
        print(f"    ... ({len(lines) - limit} more lines)")


# The line of pyconfig.h that turns on the free-threaded Python's code, not commented out: in
# the usual Python's headers it is only in python.org's Windows installer of 3.13.4, by mistake.
FREE_THREADED = re.compile(r"^[ \t]*#[ \t]*define[ \t]+Py_GIL_DISABLED\b.*$", re.MULTILINE)


def right_headers(work, include=None):
    """A folder of Python's C headers that go with this Python: "" when its own do, else a
    copy of them in work, put right (FREE_THREADED). With the wrong ones C code asks for
    functions this Python doesn't have (_Py_DecRefShared), and no compiler can link it.
    include: Python's headers (default: this Python's)."""
    import sysconfig
    include = include or sysconfig.get_paths()["include"]
    config = os.path.join(include, "pyconfig.h")
    if sysconfig.get_config_var("Py_GIL_DISABLED") or not os.path.exists(config):
        return ""  # a free-threaded Python: they are right for it
    with open(config, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if not FREE_THREADED.search(text):
        return ""
    copy = os.path.join(work, HEADERS)
    shutil.copytree(include, copy, dirs_exist_ok=True)
    with open(os.path.join(copy, "pyconfig.h"), "w", encoding="utf-8", newline="\n") as f:
        f.write(FREE_THREADED.sub("", text))
    return copy


def mend_build(headers=""):
    """Have Triton, in this Python, run its C compiler with these headers before the ones it
    finds itself (right_headers()), and with plain paths: gcc can't read the \\\\?\\ ones
    Triton gives. What it builds goes into Triton's cache, where it is found from then on."""
    from triton.runtime import build
    command_of = build._cc_cmd

    def plain(path):
        return path[4:] if path.startswith("\\\\?\\") and path[5:6] == ":" else path

    def mended(cc, src, out, include_dirs, *rest):
        found = ([headers] if headers else []) + list(include_dirs)
        return command_of(cc, plain(src), plain(out), found, *rest)
    build._cc_cmd = mended


def triton_test(headers=""):
    """TRITON_TEST with Triton's build mended (mend_build()), after torch is loaded: on
    Windows PyTorch's DLLs are best loaded before others."""
    tools = os.path.dirname(os.path.abspath(__file__))
    return (f"import sys\n\nimport torch\n\nsys.path.insert(0, {tools!r})\nimport finetune\n\n"
            f"finetune.mend_build({headers!r})\n\n{TRITON_TEST}")


def triton_works(work, env=None, headers=""):
    """Run TRITON_TEST in a Python of its own, so what Triton's C compiler prints is caught
    too (Triton runs it without catching its output). env: variables to add, as CC; headers:
    right_headers()'s. (worked, all it printed)."""
    path = os.path.join(work, "triton-test.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(triton_test(headers))
    env = dict(os.environ, PYTHONIOENCODING="utf-8", **(env or {}))
    try:
        done = subprocess.run([sys.executable, path], cwd=work, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return False, "It didn't finish in 15 minutes."
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def other_compilers():
    """The C compilers Triton can be given (CC) when TinyCC fails, that this PC has: [(whose,
    path)]. Microsoft's is the one triton-windows supports; gcc and clang may work."""
    found = [("Microsoft's, from Visual Studio", msvc_compiler())]
    found += [(name, shutil.which(name)) for name in ("gcc", "clang")]
    return [(whose, path) for whose, path in found if path]


def tcc_steps(tcc, include, libs, python_lib, nvidia, folder):
    """What shows where TinyCC goes wrong, step by step, each in folder with plain paths:
    its version, a tiny program (built, then run), Python's headers in a DLL, and Triton's
    driver.c the way Triton builds it (the flags of triton/runtime/build.py). include:
    Python's headers; libs: folders with python3XX.lib; python_lib: "python313"; nvidia:
    Triton's backends/nvidia folder. [(what, command)]."""
    found = [f"-L{folder_}" for folder_ in libs]
    return [
        ("TinyCC's version", [tcc, "-v"]),
        ("a tiny program", [tcc, "hello.c", "-o", "hello.exe"]),
        ("the tiny program, run", [os.path.join(folder, "hello.exe")]),
        ("Python's headers, in a DLL", [tcc, "py.c", "-std=c11", "-shared", "-o", "py.pyd",
                                        f"-I{include}", *found, f"-l{python_lib}"]),
        ("Triton's driver.c, as Triton builds it",
         [tcc, os.path.join(nvidia, "driver.c"), "-O3", "-std=c11", "-shared", "-Wno-psabi",
          "-o", "cuda_utils.pyd", "-fPIC", f"-I{os.path.join(nvidia, 'include')}",
          f"-I{include}", f"-L{os.path.join(nvidia, 'lib')}",
          f"-L{os.path.join(nvidia, 'lib', 'x64')}", *found, "-lcuda", f"-l{python_lib}"]),
    ]


HELLO_C = '#include <stdio.h>\nint main(void) { puts("hello from TinyCC"); return 0; }\n'
PY_C = ("#define PY_SSIZE_T_CLEAN\n#include <Python.h>\n"
        "int ok(void) { return Py_IsInitialized(); }\n")


def compiler_report(work, headers=""):
    """Run TinyCC (the C compiler Triton brings) on small files in work/cc-test and print
    all it says, to see which part fails: TinyCC itself, Python's headers (headers:
    right_headers()'s, used instead of its own), or Triton's file."""
    import sysconfig
    from importlib.util import find_spec
    spec = find_spec("triton")
    if spec is None or not spec.origin:
        print("  Triton isn't installed in this Python.")
        return
    base = os.path.dirname(spec.origin)
    tcc = os.path.join(base, "runtime", "tcc", "tcc.exe")
    include = headers or sysconfig.get_paths()["include"]
    version = sysconfig.get_python_version().replace(".", "")
    homes = dict.fromkeys([sys.exec_prefix, sys.base_exec_prefix, os.path.dirname(sys.executable)])
    libs = [os.path.join(home, "libs") for home in homes
            if os.path.exists(os.path.join(home, "libs", f"python{version}.lib"))]
    print(f"  Python's headers: {include} (Python.h "
          f"{'is there' if os.path.exists(os.path.join(include, 'Python.h')) else 'is MISSING'})")
    print(f"  Python's libraries: {', '.join(libs) or f'no python{version}.lib found'}")
    if not os.path.exists(tcc):
        print(f"  TinyCC isn't at {tcc}.")
        return
    folder = os.path.join(work, "cc-test")
    os.makedirs(folder, exist_ok=True)
    for name, text in (("hello.c", HELLO_C), ("py.c", PY_C)):
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    print(f"  TinyCC on small files, in {folder}:")
    for what, command in tcc_steps(tcc, include, libs, f"python{version}",
                                   os.path.join(base, "backends", "nvidia"), folder):
        try:
            done = subprocess.run(command, cwd=folder, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            print(f"  - {what}: couldn't run it: {error}")
            continue
        said = (done.stdout + done.stderr).strip()
        print(f"  - {what}: exit code {done.returncode}" + ("" if said else ", nothing said"))
        if said:
            _show(said, 60)


def msvc_compiler():
    """Microsoft's C compiler (cl.exe) when Visual Studio or its Build Tools have one, found
    the way Triton finds it; else None."""
    try:
        from triton.windows_utils import find_msvc_winsdk
        found = find_msvc_winsdk()[0]
    except Exception:  # an older Triton, or none: no way to look
        return None
    return found if found and os.path.exists(found) else None


def triton_pairing(args):
    """Is the Triton the one that goes with this PyTorch (TRITON_FOR_TORCH)? If not, with
    --uv, install that one. "ok" (it is, or there's nothing to go by), "installed" (check
    again, in a fresh Python: this one may hold the other Triton) or "failed"."""
    import torch
    triton_version = _installed("triton-windows", "triton")
    if not triton_version:
        print("Triton isn't installed: Unsloth needs it.")
        return "failed"
    trouble = triton_mismatch(torch.__version__, triton_version)
    if not trouble:
        return "ok"
    wanted = triton_wanted(torch.__version__)
    if not args.uv:
        print(f"Warning: {trouble} (triton-windows' README); {wanted} would go with it.")
        return "ok"
    print(f"{trouble} (triton-windows' README): installing {wanted} ...")
    if _stream([args.uv, "pip", "install", "--python", sys.executable, wanted]) != 0:
        print(f"uv couldn't install {wanted} (above).")
        return "failed"
    return "installed"


def triton_ready(args):
    """Whether Triton builds and runs a kernel here (see the module's notes). When TinyCC
    fails, shows what it says and tries the PC's other C compilers (other_compilers); the one
    that works, if not TinyCC, is kept in COMPILER for train."""
    import tempfile
    chosen = os.path.join(args.work, COMPILER)
    if os.path.exists(chosen):
        os.remove(chosen)  # decided again below
    print(f"Triton {_installed('triton-windows', 'triton')}; temporary files go to "
          f"{tempfile.gettempdir()}")
    headers = right_headers(args.work)
    if headers:
        print(f"This Python's C headers are the free-threaded Python's, by mistake (python.org's "
              f"installer of 3.13.4: gh-135151): building with a corrected copy, {headers}")
    print("Can Triton build and run a kernel on the GPU? Unsloth's speed-ups and Qwen3.5's "
          "attention need it ...")
    worked, said = triton_works(args.work, headers=headers)
    _show(said)
    if worked:
        return True
    print("It can't. What TinyCC, the C compiler Triton brings, says on small files:")
    compiler_report(args.work, headers)
    others = other_compilers()
    if not others:
        print("This PC has no other C compiler (Visual Studio's, gcc or clang) to try.")
    for whose, compiler in others:
        print(f"Trying another C compiler ({whose}): {compiler}")
        worked, said = triton_works(args.work, {"CC": compiler}, headers)
        _show(said)
        if worked:
            with open(chosen, "w", encoding="utf-8") as f:
                f.write(compiler)
            os.environ["CC"] = compiler  # for Unsloth below, as train will do
            print("That works: training will build with it too.")
            return True
    print("Triton can't build its GPU helper (what the compiler said is above), and training "
          "needs it, so it stops here, before downloading anything for training.")
    return False


# -- check ------------------------------------------------------------------------------------

def check(args):
    """Whether this Python can train: PyTorch sees the GPU and works on it in bf16, Triton
    builds and runs a kernel, Unsloth loads, and there is room on the drive. Its exit code."""
    start_log(os.path.join(args.work, "check-log.txt"))
    print(f"Python {sys.version.split()[0]}")
    free = shutil.disk_usage(args.work).free / 2**30
    print(f"Free on the drive of {args.work}: {free:.0f} GB")
    import torch
    print(f"PyTorch {torch.__version__}, built for CUDA {torch.version.cuda}")
    if not torch.cuda.is_available():
        print("PyTorch can't see the GPU: is the NVIDIA driver up to date? nvidia-smi says "
              "which one you have; an RTX 50 card needs one for CUDA 12.8 or newer.")
        return 1
    card = torch.cuda.get_device_properties(0)
    print(f"GPU: {card.name}, {card.total_memory / 2**30:.1f} GB, compute capability "
          f"{card.major}.{card.minor}, bf16: {torch.cuda.is_bf16_supported()}")
    x = torch.randn(1024, 1024, device="cuda", dtype=torch.bfloat16)
    print(f"A sum on the GPU: {(x @ x).float().abs().mean().item():.3f} (any number is fine)")
    pairing = triton_pairing(args)
    if pairing == "failed":
        return 1
    if pairing == "installed":
        print("Checking again with that Triton, in a fresh Python ...")
        sys.stdout.flush()
        return subprocess.call([sys.executable, os.path.abspath(__file__), "check",
                                "--work", args.work])
    if not triton_ready(args):
        return 1
    try:
        import unsloth  # noqa: F401  (before transformers: it patches it)
        import transformers
        print(f"Unsloth {getattr(unsloth, '__version__', '?')}, transformers "
              f"{transformers.__version__}")
    except Exception as error:  # what it is decides what to change
        print(f"Unsloth doesn't load: {type(error).__name__}: {error}")
        return 1
    if free < FREE_GB:
        print(f"Only {free:.0f} GB free: it needs about {FREE_GB} GB or more (models, the "
              "GGUF files and Ollama's copies of them).")
        return 1
    print("All good.")
    return 0


# -- train ------------------------------------------------------------------------------------

def base_files(base, weights=False):
    """The folder with a model's small files (its config and tokenizer), from Hugging Face the
    first time; base may be a folder already. weights: with its weights, as this PC has them
    since the model was taught on them."""
    if os.path.isdir(base):
        return base
    from huggingface_hub import snapshot_download
    if weights:
        return snapshot_download(base, allow_patterns=[*SMALL_FILES, "*.safetensors"],
                                 local_files_only=True)
    return snapshot_download(base, allow_patterns=SMALL_FILES)


def small_copy(base, folder):
    """A model like base in folder, for the rehearsal: as wide, but REHEARSAL_LAYERS deep and
    with random weights, and with base's tokenizer files."""
    import torch
    import transformers
    source = base_files(base)
    config = transformers.AutoConfig.from_pretrained(source)
    text = getattr(config, "text_config", config)
    text.num_hidden_layers = min(REHEARSAL_LAYERS, text.num_hidden_layers)
    if getattr(text, "layer_types", None):
        text.layer_types = text.layer_types[:text.num_hidden_layers]
    if getattr(config, "vision_config", None):
        config.vision_config.depth = 1  # not taught: only there
    torch.manual_seed(3407)
    model = transformers.AutoModelForImageTextToText.from_config(config, dtype=torch.bfloat16)
    model.save_pretrained(folder)
    for name in os.listdir(source):
        path = os.path.join(source, name)
        if os.path.isfile(path) and name.endswith((".json", ".txt", ".jinja")) \
                and name not in ("config.json", "model.safetensors.index.json"):
            shutil.copyfile(path, os.path.join(folder, name))
    with open(os.path.join(source, "config.json"), encoding="utf-8") as f:
        own = json.load(f)  # as base writes it: what the converter will read of the real one
    texts = own.get("text_config", own)
    texts["num_hidden_layers"] = text.num_hidden_layers
    if texts.get("layer_types"):
        texts["layer_types"] = texts["layer_types"][:text.num_hidden_layers]
    if own.get("vision_config"):
        own["vision_config"]["depth"] = 1
    with open(os.path.join(folder, "config.json"), "w", encoding="utf-8") as f:
        json.dump(own, f, indent=2)
    print(f"A small {base}: {text.num_hidden_layers} layers, "
          f"{sum(p.numel() for p in model.parameters()) / 1e9:.1f} billion random weights")


def _load(args, base):
    from unsloth import FastLanguageModel
    import torch
    print(f"Loading {base} in {args.bits} bits (downloaded the first time) ...")
    options = {"load_in_4bit": args.bits == 4, "load_in_16bit": args.bits == 16}
    if args.bits == 8:
        options["load_in_8bit"] = True  # Block Swap doesn't take 8 bits: all on the GPU
    else:
        options["offload_layers"] = "auto"  # what doesn't fit: Block Swap, not Windows' spill
    try:
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=base, max_seq_length=args.length, full_finetuning=False, **options)
    except torch.cuda.OutOfMemoryError:
        print(MEMORY_HELP)
        raise
    print(f"Loaded: {torch.cuda.memory_allocated() / 2**30:.1f} GB on the GPU "
          f"({torch.cuda.get_device_properties(0).total_memory / 2**30:.1f} GB of its own)")
    model = FastLanguageModel.get_peft_model(
        model, r=RANK, lora_alpha=RANK, lora_dropout=0, bias="none", target_modules=TARGETS,
        use_gradient_checkpointing="unsloth", random_state=3407, max_seq_length=args.length)
    text = getattr(tokenizer, "tokenizer", tokenizer)  # a processor's own text tokenizer
    template = text if getattr(text, "chat_template", None) else tokenizer
    return model, tokenizer, text, template


def _trainer(model, text, rows, folder, args):
    import datasets
    import torch
    import transformers

    class Progress(transformers.TrainerCallback):
        def on_train_begin(self, train_args, state, control, **kwargs):
            self.started = time.monotonic()
            print(f"Training: {state.max_steps} steps of {BATCH} lessons ...")

        def on_log(self, train_args, state, control, logs=None, **kwargs):
            if not logs or "loss" not in logs:
                return
            spent = time.monotonic() - self.started
            left = spent / max(state.global_step, 1) * (state.max_steps - state.global_step)
            print(f"  step {state.global_step}/{state.max_steps}: loss {logs['loss']:.3f}, "
                  f"{clock(spent)} so far, about {clock(left)} to go, "
                  f"{torch.cuda.max_memory_reserved() / 2**30:.1f} GB used at most")

    try:
        import bitsandbytes  # noqa: F401
        optim = "adamw_8bit"
    except Exception:
        optim = "adamw_torch"
    settings = transformers.TrainingArguments(
        output_dir=os.path.join(folder, "steps"), per_device_train_batch_size=1,
        gradient_accumulation_steps=BATCH, num_train_epochs=args.epochs, learning_rate=RATE,
        warmup_steps=5, lr_scheduler_type="linear", weight_decay=0.01, optim=optim,
        bf16=torch.cuda.is_bf16_supported(), fp16=not torch.cuda.is_bf16_supported(),
        logging_steps=1, save_strategy="no", report_to="none", seed=3407,
        dataloader_num_workers=0, remove_unused_columns=False, disable_tqdm=True)
    return transformers.Trainer(
        model=model, args=settings, train_dataset=datasets.Dataset.from_list(rows),
        data_collator=transformers.DataCollatorForSeq2Seq(text, padding=True,
                                                          label_pad_token_id=-100),
        callbacks=[Progress()])


def teach(args):
    """Teach the base model the lessons on the GPU; what it learned goes to lora/. Its exit
    code: train runs it in a Python of its own, whose memory is free again when it is done."""
    started = time.monotonic()
    folder, base = os.path.join(args.work, args.size), args.base or BASES[args.size]
    lessons = read_lessons(args.lessons)
    headers = right_headers(args.work)
    import torch
    if headers or os.environ.get("CC"):
        mend_build(headers)  # as check did; what it built should be in Triton's cache already
    model, tokenizer, text, template = _load(args, base)
    rows, left_out = tokenized(lessons, text, args.length, template)
    if not rows:
        print(f"Every lesson is longer than {args.length} tokens: give a larger --length.")
        return 1
    sizes = sorted(len(row["input_ids"]) for row in rows)
    print(f"Lessons of {sizes[0]} to {sizes[-1]} tokens (half under {sizes[len(sizes) // 2]})"
          + (f"; {left_out} longer than {args.length} left out" if left_out else ""))
    print("How the first question ends (thinking off: an empty <think> before the answer): "
          + repr(prompt_of(lessons[0], template)[-80:]))
    trainer = _trainer(model, text, rows, folder, args)
    try:
        trainer.train()
    except torch.cuda.OutOfMemoryError:
        print(MEMORY_HELP)
        raise
    print(f"Taught in {clock(time.monotonic() - started)}; "
          f"{torch.cuda.max_memory_reserved() / 2**30:.1f} GB used at most")
    lora = os.path.join(folder, "lora")
    model.save_pretrained(lora)
    tokenizer.save_pretrained(lora)
    print(f"What it learned: {lora}")
    return 0


def _parts(path):
    """What a safetensors file holds: {name: (its kind of number, its shape, where its bytes
    start in the file, where they end)}."""
    with open(path, "rb") as f:
        size = int.from_bytes(f.read(8), "little")
        head = json.loads(f.read(size))
    head.pop("__metadata__", None)
    return {name: (part["dtype"], part["shape"],
                   *(8 + size + at for at in part["data_offsets"])) for name, part in head.items()}


def _read(f, part):
    """One of _parts() of an open file: (kind of number, shape, bytes). Read, not mapped into
    memory: Windows counts a mapped file in full against what it can give."""
    data = bytearray(part[3] - part[2])
    f.seek(part[2])
    f.readinto(data)
    return part[0], part[1], data


def added(weight, up, down, strength):
    """The bytes, in 32 bits, of a weight with what was learned for it: weight + strength *
    up @ down, each as _read() gives it."""
    import torch
    kinds = {"BF16": torch.bfloat16, "F16": torch.float16, "F32": torch.float32}
    weight, up, down = (torch.frombuffer(data, dtype=kinds[kind]).reshape(shape).float()
                        for kind, shape, data in (weight, up, down))
    new = weight + strength * (up @ down)
    if not torch.isfinite(new).all():
        raise ValueError("what was learned makes a weight infinite: teach it again")
    return new.contiguous().view(torch.uint8).numpy().tobytes()


def _put_in(path, out, learned, pairs, strength):
    """Write the safetensors file path to out with what was learned added to its weights:
    pairs has, for a weight, the parts "A" and "B" of the file learned. The names of the
    weights it changed."""
    parts = _parts(path)
    changed = [name for name in parts if name in pairs]
    head, at = {}, 0
    order = changed + [name for name in parts if name not in pairs]  # 32 bits first: aligned
    for name in order:
        kind, shape, start, end = parts[name]
        if name in pairs:
            learns = [pairs[name]["B"][1][0], pairs[name]["A"][1][1]]
            if learns != shape:
                raise ValueError(f"{name} is {shape} in {path}, but {learns} was learned for it")
            kind, end = "F32", start + 4 * shape[0] * shape[1]
        head[name] = {"dtype": kind, "shape": shape, "data_offsets": [at, at + end - start]}
        at += end - start
    text = json.dumps(head).encode("utf-8")
    text += b" " * (-len(text) % 8)
    with open(path, "rb") as old, open(learned, "rb") as changes, open(out, "wb") as new:
        new.write(len(text).to_bytes(8, "little") + text)
        for name in order:
            if name in pairs:
                new.write(added(_read(old, parts[name]), _read(changes, pairs[name]["B"]),
                                _read(changes, pairs[name]["A"]), strength))
                continue
            old.seek(parts[name][2])
            while old.tell() < parts[name][3]:  # a bit at a time: one weight can be 2 GB
                new.write(old.read(min(parts[name][3] - old.tell(), 1 << 26)))
    return changed


def merge(base, lora, merged):
    """Put what was learned (lora/) into the base model, in the folder merged: the base's own
    config and tokenizer files (transformers 5 would write them its own way, which the older
    one that llama.cpp's converter pins can't read), and its weights with what was learned
    added, one at a time: little memory, no GPU. How many it changed. Those are written in
    32 bits: what was learned for a number is often less than half a step of the 16 bits it
    has, so rounding to those would take it back; the GGUF file has 8 bits anyway. Raises
    ValueError when lora/ and the base don't go together."""
    with open(os.path.join(lora, "adapter_config.json"), encoding="utf-8") as f:
        config = json.load(f)
    learned, pairs, changed = os.path.join(lora, LEARNED), {}, []
    for name, part in _parts(learned).items():
        found = re.fullmatch(r"base_model\.model\.(.+)\.lora_([AB])\.weight", name)
        if not found:
            raise ValueError(f"{learned} has a part this tool doesn't know: {name}")
        pairs.setdefault(found[1] + ".weight", {})[found[2]] = part
    source = base_files(base, weights=True)
    shutil.rmtree(merged, ignore_errors=True)  # an earlier run's, with other lessons
    os.makedirs(merged)
    for name in sorted(os.listdir(source)):
        path, out = os.path.join(source, name), os.path.join(merged, name)
        if name.endswith((".json", ".txt", ".jinja")):
            shutil.copyfile(path, out)
        elif name.endswith(".safetensors"):
            changed += _put_in(path, out, learned, pairs, config["lora_alpha"] / config["r"])
    if set(changed) != set(pairs):
        raise ValueError(f"{base} has only {len(changed)} of the {len(pairs)} weights that "
                         "learned something")
    return len(changed)


def lessons_key(args, base):
    """What a taught model depends on: the lessons, the base model and the settings."""
    with open(args.lessons, "rb") as f:
        lessons = hashlib.sha256(f.read()).hexdigest()
    return [lessons, base, args.epochs, args.bits, args.length, RANK, RATE, BATCH]


def got_to(folder, made, key):
    """Keep how far this run got: made is "taught", "merged", "gguf" or "ollama"."""
    with open(os.path.join(folder, PROGRESS), "w", encoding="utf-8") as f:
        json.dump({"made": made, "key": key}, f)


def reached(folder, key, name, merged, gguf):
    """How far an earlier run got with the same lessons and settings: "ollama" (all done),
    "gguf", "merged", "taught" (lora/ is there), or "" (teach it)."""
    try:
        with open(os.path.join(folder, PROGRESS), encoding="utf-8") as f:
            kept = json.load(f)
        made = kept["made"] if kept["key"] == key else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    if made == "ollama" and subprocess.run(["ollama", "show", name],
                                           capture_output=True).returncode == 0:
        return "ollama"
    if made in ("ollama", "gguf") and os.path.isfile(gguf):
        return "gguf"
    if made == "merged" and os.path.isdir(merged):
        return "merged"
    return "taught" if made and os.path.isfile(os.path.join(folder, "lora", LEARNED)) else ""


def _part(action, args, **other):
    """Run another part of this tool with train's options (but for the other ones), in a
    Python of its own, printing what it prints; its exit code."""
    given = dict(vars(args), **other)
    command = [sys.executable, os.path.abspath(__file__), action]
    for option in ("size", "lessons", "work", "llama_cpp", "convert_python", "epochs", "bits",
                   "length", "name", "base"):
        if given.get(option) is not None:
            command += [f"--{option.replace('_', '-')}", str(given[option])]
    return _stream(command, env=dict(
        os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
        TQDM_MININTERVAL="20"))  # here each step of a progress bar is a line


def rehearsal_key():
    """What a rehearsal is good for: this tool as it is, and the versions it runs with."""
    with open(os.path.abspath(__file__), "rb") as f:
        tool = hashlib.sha256(f.read()).hexdigest()
    names = ("torch", "unsloth", "unsloth-zoo", "transformers", "triton-windows")
    return " ".join([tool, *(f"{name}={_installed(name)}" for name in names)])


def rehearse(args, lessons):
    """Whether every step works on this PC, tried with a small copy of the model and the
    longest few lessons, each step in a Python of its own as train does it. Once for a
    version of this tool and of what it runs with (REHEARSED)."""
    done, key = os.path.join(args.work, REHEARSED), rehearsal_key()
    if os.path.exists(done):
        with open(done, encoding="utf-8") as f:
            if f.read() == key:
                return True
    print("First a rehearsal: every step once, with a small untrained model of the same width "
          "(a few minutes), so what doesn't work here shows now and not after hours ...")
    folder, started = os.path.join(args.work, REHEARSAL), time.monotonic()
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)
    few = sorted(lessons, key=lambda one: sum(len(m["content"]) for m in one["messages"]))
    with open(os.path.join(folder, "lessons.jsonl"), "w", encoding="utf-8") as f:
        for lesson in few[-2 * BATCH:]:  # two steps
            f.write(json.dumps(lesson, ensure_ascii=False) + "\n")
    # its name and forward slashes as on Hugging Face, for whatever looks at a model's name
    small = "/".join([folder.replace(os.sep, "/"), os.path.basename(BASES[args.size])])
    rehearsed = {"base": small, "name": REHEARSAL_NAME, "lessons": f.name, "work": folder,
                 "epochs": 1}
    worked = _part("small", args, **rehearsed) == 0 and _part("train", args, **rehearsed) == 0
    subprocess.run(["ollama", "rm", REHEARSAL_NAME], capture_output=True)
    if not worked:
        print(f"The rehearsal didn't get through (above, after "
              f"{clock(time.monotonic() - started)}), so the long training didn't start.")
        return False
    shutil.rmtree(folder, ignore_errors=True)
    with open(done, "w", encoding="utf-8") as f:
        f.write(key)
    print(f"The rehearsal went well ({clock(time.monotonic() - started)}): now the real one.")
    return True


def train(args):
    """Teach the model the lessons, then make the GGUF file and the Ollama model, from where
    an earlier run with the same lessons stopped. Its exit code."""
    folder, base = os.path.join(args.work, args.size), args.base or BASES[args.size]
    start_log(os.path.join(folder, "train-log.txt"))
    started = time.monotonic()
    chosen = os.path.join(args.work, COMPILER)
    if not os.environ.get("CC") and os.path.exists(chosen):
        with open(chosen, encoding="utf-8") as f:
            os.environ["CC"] = f.read().strip()  # before Triton builds anything
        print(f"Triton builds with {os.environ['CC']} (check found TinyCC doesn't work here)")
    lessons = read_lessons(args.lessons)
    name = args.name or f"memejudge-{args.size}"
    merged, gguf = os.path.join(folder, "merged"), os.path.join(folder, f"{name}-q8_0.gguf")
    key = lessons_key(args, base)
    made = reached(folder, key, name, merged, gguf)
    if made == "ollama":
        print(f"{name} is in Ollama already, taught these {len(lessons)} lessons "
              f"(to teach it again, delete {os.path.join(folder, PROGRESS)}).")
        return 0
    if made:
        print(f"An earlier run taught {name} these {len(lessons)} lessons: going on from there.")
    else:
        if not args.base and not rehearse(args, lessons):
            return 1
        print(f"{len(lessons)} lessons from {args.lessons}; teaching {base} for "
              f"{args.epochs} epochs, into Ollama as {name}")
        if _part("teach", args) != 0:
            return 1
        got_to(folder, "taught", key)
    if made in ("", "taught"):
        print("Putting what it learned into the model ...")
        begun = time.monotonic()
        changed = merge(base, os.path.join(folder, "lora"), merged)
        print(f"{changed} of its weights changed, in {clock(time.monotonic() - begun)}: {merged}")
        got_to(folder, "merged", key)
    if made != "gguf":
        print("Making the GGUF file for Ollama (8 bits) ...")
        # --no-mtp: without the layer that guesses tokens ahead, which wasn't taught
        if _stream([args.convert_python, os.path.abspath(__file__), "convert", args.llama_cpp,
                    merged, "--outfile", gguf, "--outtype", "q8_0", "--no-mtp"]) != 0:
            print(f"llama.cpp's converter failed (above); the merged model is kept in {merged}")
            return 1
        got_to(folder, "gguf", key)
        shutil.rmtree(merged, ignore_errors=True)  # made again from lora/ and the base if wanted
    print(f"Into Ollama as {name} ...")
    if not into_ollama(args.size, name, folder, os.path.basename(gguf)):
        print(f"ollama create failed (above). An Ollama older than the GGUF's model may not "
              f"load it: update Ollama, then run this again. The file: {gguf}")
        return 1
    if not try_model(name, lessons[0], words=16 if args.base else None):
        print(f"{name} is in Ollama but doesn't run there (above).")
        return 1
    got_to(folder, "ollama", key)
    print(f"Done in {clock(time.monotonic() - started)}: {name} is in Ollama.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    checking = sub.add_parser("check", help="whether this Python can train on the GPU")
    checking.add_argument("--work", required=True, help="the folder it works in")
    checking.add_argument("--uv", help="uv, to install the Triton that goes with PyTorch")
    options = argparse.ArgumentParser(add_help=False)  # train's, and of the parts it runs
    options.add_argument("--size", choices=sorted(BASES), required=True)
    options.add_argument("--lessons", required=True, help="train.jsonl from exam data")
    options.add_argument("--work", required=True, help="the folder it works in")
    options.add_argument("--llama-cpp", required=True, help="llama.cpp's folder (its converter)")
    options.add_argument("--convert-python", required=True,
                         help="the Python llama.cpp's converter runs in")
    options.add_argument("--name", help="the Ollama model (default memejudge-<size>)")
    options.add_argument("--base", help="a folder with the model to teach (the rehearsal's "
                                        "small one), not the one from Hugging Face")
    options.add_argument("--epochs", type=float, default=EPOCHS)
    options.add_argument("--bits", type=int, choices=(16, 8, 4), default=16,
                         help="the base model's bits while learning (default 16)")
    options.add_argument("--length", type=int, default=LENGTH,
                         help="the most tokens a lesson may have")
    sub.add_parser("train", parents=[options], help="teach a model the lessons, into Ollama")
    sub.add_parser("teach", parents=[options], help="train's first part: only the teaching")
    sub.add_parser("small", parents=[options], help="the rehearsal's small model, into --base")
    converting = sub.add_parser("convert", help="llama.cpp's converter, as train runs it")
    converting.add_argument("llama_cpp", help="llama.cpp's folder")
    converting.add_argument("options", nargs=argparse.REMAINDER, help="the converter's own")
    args = parser.parse_args(argv)
    if args.action == "small":
        small_copy(BASES[args.size], args.base)
        return 0
    if args.action == "convert":
        convert(args.llama_cpp, args.options)
        return 0
    os.makedirs(args.work, exist_ok=True)
    return {"check": check, "teach": teach, "train": train}[args.action](args)


if __name__ == "__main__":
    sys.exit(main())
