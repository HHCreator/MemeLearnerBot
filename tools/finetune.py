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
model with it, for Ollama), Modelfile, and train-log.txt (all it printed).
"""

import argparse
import gc
import json
import os
import re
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


def _stream(command, cwd=None):
    """Run a command, printing what it prints as it goes; its exit code."""
    print("> " + " ".join(f'"{part}"' if " " in part else part for part in command))
    process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE,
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


def try_model(name, lesson):
    """Ask the new model one lesson's question the way the judge does; print the answer.
    Whether it answered with JSON that has a kind."""
    body = {"model": name, "messages": lesson["messages"][:2], "stream": False,
            "format": "json", "think": False, "options": JUDGE_OPTIONS}
    started = time.monotonic()
    reply = None
    while reply is None:
        try:
            reply = _ollama_json("/api/chat", body)
        except urllib.error.HTTPError as error:
            said = error.read().decode("utf-8", "replace")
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
    try:
        return "kind" in json.loads(text)
    except ValueError:
        return False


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

def _load(args):
    from unsloth import FastLanguageModel
    import torch
    print(f"Loading {BASES[args.size]} in {args.bits} bits (downloaded the first time) ...")
    options = {"load_in_4bit": args.bits == 4, "load_in_16bit": args.bits == 16}
    if args.bits == 8:
        options["load_in_8bit"] = True  # Block Swap doesn't take 8 bits: all on the GPU
    else:
        options["offload_layers"] = "auto"  # what doesn't fit: Block Swap, not Windows' spill
    try:
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=BASES[args.size], max_seq_length=args.length, full_finetuning=False,
            **options)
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


def train(args):
    """Teach the model the lessons, then make the GGUF file and the Ollama model. Its exit
    code."""
    folder = os.path.join(args.work, args.size)
    start_log(os.path.join(folder, "train-log.txt"))
    started = time.monotonic()
    lessons = read_lessons(args.lessons)
    name = args.name or f"memejudge-{args.size}"
    print(f"{len(lessons)} lessons from {args.lessons}; teaching {BASES[args.size]} for "
          f"{args.epochs} epochs, into Ollama as {name}")
    chosen, headers = os.path.join(args.work, COMPILER), right_headers(args.work)
    if not os.environ.get("CC") and os.path.exists(chosen):
        with open(chosen, encoding="utf-8") as f:
            os.environ["CC"] = f.read().strip()  # before Triton builds anything
        print(f"Triton builds with {os.environ['CC']} (check found TinyCC doesn't work here)")
    import torch
    if headers or os.environ.get("CC"):
        mend_build(headers)  # as check did; what it built should be in Triton's cache already
    model, tokenizer, text, template = _load(args)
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
    lora, merged = os.path.join(folder, "lora"), os.path.join(folder, "merged")
    model.save_pretrained(lora)
    tokenizer.save_pretrained(lora)
    print(f"What it learned: {lora}")
    print("Putting it into the model (16 bits) ...")
    model.save_pretrained_merged(merged, tokenizer, save_method="merged_16bit")
    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()
    gguf = f"{name}-q8_0.gguf"
    print("Making the GGUF file for Ollama (8 bits) ...")
    if _stream([args.convert_python, os.path.join(args.llama_cpp, "convert_hf_to_gguf.py"),
                merged, "--outfile", os.path.join(folder, gguf), "--outtype", "q8_0"]) != 0:
        print(f"llama.cpp's converter failed (above); the merged model is kept in {merged}")
        return 1
    shutil.rmtree(merged, ignore_errors=True)  # made again from lora/ and the base if wanted
    print(f"Into Ollama as {name} ...")
    if not into_ollama(args.size, name, folder, gguf):
        print(f"ollama create failed (above). An Ollama older than the GGUF's model may not "
              f"load it: update Ollama, then run this again. The file: {os.path.join(folder, gguf)}")
        return 1
    if not try_model(name, lessons[0]):
        print(f"{name} is in Ollama but didn't answer with the judge's JSON (above).")
        return 1
    print(f"Done in {clock(time.monotonic() - started)}: {name} is in Ollama.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    checking = sub.add_parser("check", help="whether this Python can train on the GPU")
    checking.add_argument("--work", required=True, help="the folder it works in")
    checking.add_argument("--uv", help="uv, to install the Triton that goes with PyTorch")
    teaching = sub.add_parser("train", help="teach a model the lessons, into Ollama")
    teaching.add_argument("--size", choices=sorted(BASES), required=True)
    teaching.add_argument("--lessons", required=True, help="train.jsonl from exam data")
    teaching.add_argument("--work", required=True, help="the folder it works in")
    teaching.add_argument("--llama-cpp", required=True, help="llama.cpp's folder (its converter)")
    teaching.add_argument("--convert-python", required=True,
                          help="the Python llama.cpp's converter runs in")
    teaching.add_argument("--name", help="the Ollama model (default memejudge-<size>)")
    teaching.add_argument("--epochs", type=float, default=EPOCHS)
    teaching.add_argument("--bits", type=int, choices=(16, 8, 4), default=16,
                          help="the base model's bits while learning (default 16)")
    teaching.add_argument("--length", type=int, default=LENGTH,
                          help="the most tokens a lesson may have")
    args = parser.parse_args(argv)
    os.makedirs(args.work, exist_ok=True)
    return check(args) if args.action == "check" else train(args)


if __name__ == "__main__":
    sys.exit(main())
