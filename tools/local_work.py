"""Have a model on your own computer do the long reading and writing, so that Claude only has
to check it: explaining memes by the thousand, sorting them into kinds, and what comes next
(docs/COLLECT.md says how a job is made and how its answers are checked).

    python tools/local_work.py run FOLDER            do the jobs in FOLDER/jobs
    python tools/local_work.py run FOLDER --watch    ... and wait there for new ones
    python tools/local_work.py status FOLDER         how far each job is

A job is one JSON file that says all there is to do, so this tool, and the .bat that starts
it, stay the same from job to job:

    {"title": what the window calls it,
     "instructions": what the model is told to do,
     "examples": [{"question", "answer"}]: solved ones, shown to it first (may be left out),
     "fields": {name: rule}: what an answer has to have (checked()),
     "runs": [{"as": "a", "model": "qwen3.5:9b", "temperature": 0.2}]: who is asked, in turn,
     "items": [{"id", "question", "key": {field: the right answer}, if it is known}]}

Every item is asked in every run. Two runs of a job (two models, or one asked twice) that
say the same are sure; where they don't, Claude looks. An answer that isn't as the job wants
it (a kind it doesn't have, a line too few) is asked for again, saying what is wrong with it.

The answers go to FOLDER/answers/<job>.jsonl as they come, so closing the window loses
nothing: the next start goes on from there. When a job is done, <job>.summary.json says how
it went. Nothing is sent anywhere but to the models a job names: Ollama on this computer, or
an online one (deepseek/deepseek-flash) with the key in your own environment variable.

A tool, not part of the bot: it uses only the bot's way of asking models (judging.py).
"""

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from memelearner import judging  # noqa: E402  (the bot is beside this folder)

ONLINE = 8  # questions an online model is asked at a time; one on this computer gets one
TRIES = 3  # times a question is asked until its answer is as the job wants it
TOKENS = 1000  # the most a model may write in an answer
WAIT = 20  # seconds between two looks for new jobs
TELL = 20  # seconds between two lines on how far it is


# -- jobs and answers -------------------------------------------------------------------------

def load(path):
    """A job file, or ValueError saying what is wrong with it."""
    try:
        with open(path, encoding="utf-8") as f:
            job = json.load(f)
        for name in ("instructions", "fields", "runs", "items"):
            if not job[name]:
                raise ValueError(f"no {name}")
        if len({item["id"] for item in job["items"]}) < len(job["items"]):
            raise ValueError("two items with the same id")
        if len({run["as"] for run in job["runs"]}) < len(job["runs"]):
            raise ValueError("two runs with the same name")
    except (KeyError, TypeError) as error:
        raise ValueError(f"{type(error).__name__}: {error}")
    return job


def jobs(folder):
    """{name: path} of the jobs in FOLDER/jobs, by name."""
    where = os.path.join(folder, "jobs")
    return {name[:-5]: os.path.join(where, name) for name in sorted(os.listdir(where))
            if name.endswith(".json")}


def answers(folder, name):
    """{(run, item's id): the answer's record} of a job so far, the last one of each. A line
    cut off when the window was closed is left out."""
    path, found = os.path.join(folder, "answers", name + ".jsonl"), {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    record = json.loads(line)
                    found[record["run"], record["id"]] = record
                except (ValueError, KeyError, TypeError):
                    continue
    return found


def mark_of(job, run, item):
    """What a question is asked with, as a fingerprint: an answer counts only as long as the
    job still asks it the same way."""
    asked = [job["instructions"], job.get("examples"), job["fields"], run["model"],
             run.get("temperature"), item["question"]]
    return hashlib.sha256(json.dumps(asked, ensure_ascii=False, sort_keys=True).encode(
        "utf-8")).hexdigest()[:12]


def left(job, run, done):
    """The items a run of a job still has to ask."""
    return [item for item in job["items"] if
            done.get((run["as"], item["id"]), {}).get("mark") != mark_of(job, run, item)]


# -- an answer --------------------------------------------------------------------------------

def _list(value):
    """What a model wrote for a list: its items as text, also when it wrote them in a row."""
    items = value if isinstance(value, list) else re.split("[,，、/]", str(value or ""))
    return [str(item).strip() for item in items if str(item).strip()]


def _short(value, most):
    """A text of an answer on one line, cut after its last sentence that fits in most
    characters."""
    text = " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""
    if len(text) <= most:
        return text
    end = max(text.rfind(mark, 0, most) for mark in "。；！？;") + 1
    return text[:end if end > most // 2 else most]


def checked(answer, fields, question):
    """(an answer as the job wants it, [what is wrong with it]). The rules of fields:

        {"text": 60}                           a text of up to 60 characters
        {"one": ["梗", "术语"]}                 one of these
        {"some": ["夸", "骂"], "most": 2}       some of these, two at most
        {"each": "lines", "one": ["用", "不是"]} one of these for each of the question's lines

    and in any of them "needed": true when it can't be empty, and "when": {"verdict": ["梗"]}
    when it is only asked for with such an answer in an earlier field (else it stays empty)."""
    found, wrong = {}, []
    for name, rule in fields.items():
        empty = "" if "text" in rule or ("one" in rule and "each" not in rule) else []
        value, found[name] = answer.get(name), empty
        if any(found.get(other) not in values for other, values in
               (rule.get("when") or {}).items()):
            continue
        if "each" in rule:
            labels, lines = _list(value), question.get(rule["each"]) or []
            if len(labels) != len(lines) or any(label not in rule["one"] for label in labels):
                wrong.append(f"{name} 要正好 {len(lines)} 个，一句一个，只能是："
                             f"{'、'.join(rule['one'])}")
            else:
                found[name] = labels
            continue
        if "some" in rule:
            found[name] = [item for item in dict.fromkeys(_list(value))
                           if item in rule["some"]][:rule.get("most")]
            if not found[name] and _list(value):
                wrong.append(f"{name} 只能从这些里选：{'、'.join(rule['some'])}")
                continue
        elif "one" in rule:
            said = _short(value, 100)
            if said not in rule["one"]:
                wrong.append(f"{name} 只能是其中一个：{'、'.join(rule['one'])}")
                continue
            found[name] = said
        else:
            found[name] = _short(value, rule["text"])
        if rule.get("needed") and not found[name]:
            wrong.append(f"缺 {name}")
    return found, wrong


def schema_of(fields, question):
    """The rules of fields as a JSON schema for a question, which Ollama holds a model to."""
    found = {}
    for name, rule in fields.items():
        if "each" in rule:
            count = len(question.get(rule["each"]) or [])
            found[name] = {"type": "array", "items": {"type": "string", "enum": list(rule["one"])},
                           "minItems": count, "maxItems": count}
        elif "some" in rule:
            found[name] = {"type": "array", "items": {"type": "string", "enum": list(rule["some"])},
                           "maxItems": rule.get("most", len(rule["some"]))}
        elif "one" in rule:
            found[name] = {"type": "string", "enum": list(rule["one"])}
        else:
            found[name] = {"type": "string"}
    return {"type": "object", "properties": found, "required": list(found)}


def parsed(reply):
    """The JSON object in a model's reply; {} when there is none."""
    match = re.search(r"\{.*\}", reply or "", re.S)
    try:
        answer = json.loads(match[0]) if match else {}
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def ask(job, run, item):
    """Ask one question until its answer is as the job wants it, TRIES times at most. Returns
    its record for the answers' file. Raises judging.ModelUnavailable."""
    def say(what):
        return json.dumps(what, ensure_ascii=False)
    messages = [{"role": "system", "content": job["instructions"]}]
    for example in job.get("examples") or []:
        messages += [{"role": "user", "content": say(example["question"])},
                     {"role": "assistant", "content": say(example["answer"])}]
    messages.append({"role": "user", "content": say(item["question"])})
    start, extra = time.monotonic(), []
    schema = schema_of(job["fields"], item["question"])
    for tries in range(1, TRIES + 1):
        reply = judging._ask(messages + extra, run["model"], run.get(
            "temperature", judging.TEMPERATURE), TOKENS, schema)
        found, wrong = checked(parsed(reply), job["fields"], item["question"])
        if not wrong:
            break
        extra = [{"role": "assistant", "content": reply or "{}"},
                 {"role": "user", "content": f"这个回答不合要求：{'；'.join(wrong)}。"
                                             "请重新输出一个完整的 JSON。"}]
    return {"id": item["id"], "run": run["as"], "model": run["model"],
            "mark": mark_of(job, run, item), "answer": found, "wrong": wrong, "tries": tries,
            "seconds": round(time.monotonic() - start, 1)}


# -- doing the jobs ---------------------------------------------------------------------------

def _clock(seconds):
    """A length of time, for people."""
    minutes = round(seconds / 60)
    return f"{minutes // 60} 小时 {minutes % 60} 分钟" if minutes >= 60 else \
        f"{minutes} 分钟" if minutes else "不到 1 分钟"


def do(job, run, todo, path, log=print):
    """Ask a run's questions that are left, and write each answer down as it comes. Raises
    judging.ModelUnavailable when the model stops answering, after writing down the answers
    it had given."""
    at_once = ONLINE if judging.online(run["model"]) else 1
    pool = concurrent.futures.ThreadPoolExecutor(at_once)
    asking = [pool.submit(ask, job, run, item) for item in todo]
    start = told = time.monotonic()
    number, problem = 0, None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            if f.tell():
                f.write("\n")  # after a line that was cut off
            for future in concurrent.futures.as_completed(asking):
                try:
                    record = future.result()
                except concurrent.futures.CancelledError:
                    continue
                except judging.ModelUnavailable as error:
                    problem = problem or error
                    for other in asking:
                        other.cancel()  # the ones not asked yet
                    continue
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
                number, now = number + 1, time.monotonic()
                if now - told >= TELL or number == len(todo):
                    each = (now - start) / number
                    log(f"    {number}/{len(todo)}，平均 {each:.1f} 秒一个" + (
                        f"，还要约 {_clock(each * (len(todo) - number))}"
                        if number < len(todo) else ""))
                    told = now
    finally:
        for future in asking:
            future.cancel()
        pool.shutdown()
    if problem:
        raise problem


def summary(job, done):
    """How a job went: for each run how many were answered, how many answers stayed wrong in
    their form, how many seconds one took, and how many are like the key; and for two runs
    how often they say the same in each field that has one answer."""
    ones = [name for name, rule in job["fields"].items() if "one" in rule and "each" not in rule]
    runs, items = [], {item["id"]: item for item in job["items"]}
    said = {run["as"]: {id: record for (name, id), record in done.items()
                        if name == run["as"] and id in items} for run in job["runs"]}
    for run in job["runs"]:
        records = said[run["as"]]
        found = {"as": run["as"], "model": run["model"], "answers": len(records),
                 "wrong": sum(bool(record["wrong"]) for record in records.values()),
                 "seconds": round(sum(record["seconds"] for record in records.values()) /
                                  len(records), 1) if records else None, "like_key": {}}
        for name in ones:
            known = [(record["answer"].get(name), items[id]["key"][name])
                     for id, record in records.items() if name in (items[id].get("key") or {})]
            if known:
                found["like_key"][name] = [sum(one == key for one, key in known), len(known)]
        runs.append(found)
    pairs = {}
    names = list(said)
    for at, one in enumerate(names):
        for other in names[at + 1:]:
            both = said[one].keys() & said[other].keys()
            pairs[f"{one}+{other}"] = {name: [sum(
                said[one][id]["answer"].get(name) == said[other][id]["answer"].get(name)
                for id in both), len(both)] for name in ones} if both else {}
    return {"title": job.get("title", ""), "items": len(items), "runs": runs, "alike": pairs}


def work(folder, log=print, said=None):
    """Go through the jobs once, each run of each job. Returns whether all are done. said:
    what was logged as a problem before, not said again."""
    said = set() if said is None else said
    finished = True
    for name, path in jobs(folder).items():
        try:
            job = load(path)
        except (OSError, ValueError) as error:  # still being written, or wrong
            finished = False
            if str(error) not in said:
                log(f"{name}：这个任务文件读不了（{error}）")
                said.add(str(error))
            continue
        where = os.path.join(folder, "answers", name + ".jsonl")
        done, news = answers(folder, name), False
        waiting = [(run, left(job, run, done)) for run in job["runs"]]
        if any(todo for _, todo in waiting):
            log(f"【{job.get('title') or name}】{len(job['items'])} 个，"
                f"还要问 {sum(len(todo) for _, todo in waiting)} 次")
        for run, todo in waiting:
            if not todo:
                continue
            try:
                judging.check_model(run["model"])
                log(f"  {run['model']}：{len(todo)} 个")
                news = True
                with judging.awake():
                    do(job, run, todo, where, log)
            except judging.ModelUnavailable as error:
                finished = False
                if str(error) not in said:
                    log(f"  {run['model']} 现在问不了：{error}")
                    said.add(str(error))
        if news:
            _finish(folder, name, job, log)
    return finished


def _finish(folder, name, job, log):
    """Write a job's summary and say how it went."""
    done = answers(folder, name)
    found = summary(job, done)
    found.update(at=time.strftime("%Y-%m-%d %H:%M"), usage={
        model: dict(spent) for model, spent in judging.usage.items()},
        left={run["as"]: len(left(job, run, done)) for run in job["runs"]})
    path = os.path.join(folder, "answers", name + ".summary.json")
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(found, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)
    for run in found["runs"]:
        if run["like_key"]:
            log(f"  {run['model']}：" + "，".join(
                f"{field} 和标准答案一样 {same}/{all_}（{same / all_:.0%}）"
                for field, (same, all_) in run["like_key"].items()))


def status(folder, log=print):
    for name, path in jobs(folder).items():
        job, done = load(path), answers(folder, name)
        log(f"{name}（{job.get('title', '')}）：" + "，".join(
            f"{run['model']} {len(job['items']) - len(left(job, run, done))}/{len(job['items'])}"
            for run in job["runs"]))


def run(folder, watch=False, log=print):
    """Do all the jobs; with watch, look for new ones every WAIT seconds until it is stopped."""
    os.makedirs(os.path.join(folder, "jobs"), exist_ok=True)
    said, idle = set(), None
    while True:
        before = len(said)
        finished = work(folder, log, said)
        if not watch:
            return finished
        state = (finished, tuple(jobs(folder)))
        if state != idle or len(said) > before:
            log("任务都做完了。" if finished else "还有做不了的（见上面），弄好了会自动接着做。")
            log("窗口留着：Claude 放进来新任务，它会自己接着做。不用了就关掉，下次双击从停下的地方继续。")
            idle = state
        time.sleep(WAIT)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Have a model on this computer do long jobs.")
    parser.add_argument("command", choices=("run", "status"))
    parser.add_argument("folder", help="the folder with jobs/, where answers/ goes too")
    parser.add_argument("--watch", action="store_true", help="run: wait for new jobs")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    if args.command == "status":
        status(args.folder)
        return 0
    try:
        return 0 if run(args.folder, args.watch) else 1
    except KeyboardInterrupt:
        print("停下了。下次从停下的地方继续。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
