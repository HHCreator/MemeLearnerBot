"""The decision log: every row of a report that you decided or marked, with what the model
was asked about it and what it answered, one JSON line each.

    memelearner/data/decisions.jsonl     next to memes.json, and kept with it

memes.json keeps what you decided (the memes you added, the phrases you turned down), but
not what the model said when you decided, nor your Mark on it: 完成 adds them up into the
model's score and forgets them. This log keeps them, so the bot can be tested on your
decisions (how often would the model's answer have been yours) and learn from them: the
rules it reads before it judges, the memes like a phrase it is shown, and which rows it may
decide by itself.

A record (record()):

    {"version": VERSION, "done": when you clicked 完成, "by": "you", or "bot" for a row the
     bot decided by itself (sure.py; then "decision" is its own),
     "key": "game:phrase", "game", "phrase", "pattern", "shape": "template", "copypasta" or
     "" (a phrase), "people": how many sent it on its own, "variants": its other ways of
     writing it, "apart": the ones you said aren't this meme, "learned": the learned meme it
     is a new variant of, or "",
     "model": the model that judged it ("" when none did),
     "said": what the model answered ({"verdict", "kind", "meaning", "english", "guess",
             "why", "when", "source", "plain_share", "wordlike", "test"}, as in judging.judge(),
             and "skill": the mark of the rules it went by, skill.py),
     "told": where its meaning comes from (review._told(): "video", "page", "explanation",
             "learned", "tested" or "guess"),
     "asked": what the model was asked (the question judging.judge_one() sent it), or None
              for an answer from before the judge kept it,
     "examples": the lines the report showed with it,
     "mark", "decision", "note": what you chose ("" for what you didn't),
     "kept": for an Add, the meme as learned: {"phrase", "meaning", "english"},
     "bot": what the bot decided or would have decided by itself ({"decision", "p": its
            chance of an Add, "spot": True for a spot check, where you decided without
            seeing it}), or None where it didn't decide}

Only appended to, never rewritten: a line that isn't whole JSON (a write cut off) is skipped
when the log is read. The lines are danmu and comments as people sent them, never who sent
them.
"""

import json
import os

from . import store

VERSION = 1  # a record's format
NAME = "decisions.jsonl"
SAID = ("verdict", "kind", "meaning", "english", "guess", "why", "when", "source",
        "plain_share", "wordlike", "test", "skill")  # what a record keeps of the answer


def path():
    """Where the log is: next to memes.json (store.MEMES_FILE)."""
    return os.path.join(os.path.dirname(store.MEMES_FILE), NAME)


def load():
    """Every record in the log, oldest first; [] when there is none yet."""
    try:
        with open(path(), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return []
    records = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue  # a line cut off by a write that didn't finish
        if isinstance(record, dict) and record.get("key"):
            records.append(record)
    return records


def append(records):
    """Add records at the end of the log, one JSON line each (UTF-8, LF line ends on every
    computer, like memes.json). Returns how many were added. Raises OSError when the file
    can't be written."""
    records = list(records)
    if not records:
        return 0
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    text = "".join(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
                   for record in records)
    with open(path(), "a", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return len(records)


def record(row, choice, when, by="you", kept=None):
    """One record for a row of the report (review.rows()) and what was chosen for it
    (review.chosen(): {"mark", "decision", "note", "apart"}). kept: {"phrase", "meaning",
    "english"} of the meme an Add was learned as."""
    learned = row.get("learned") or {}
    return {
        "version": VERSION, "done": when, "by": by,
        "key": row["key"], "game": row.get("game", ""), "phrase": row["phrase"],
        "pattern": row.get("pattern") or row["phrase"], "shape": row.get("shape") or "",
        "people": row.get("people") or 0,
        "variants": [variant["phrase"] for variant in row.get("variants") or []],
        "apart": list(choice.get("apart") or []), "learned": learned.get("phrase") or "",
        "model": row.get("model") or "",
        "said": {part: row.get(part) for part in SAID},
        "told": [told.get("how") for told in row.get("told") or []],
        "asked": row.get("asked"),
        "examples": list(row.get("examples") or []),
        "mark": choice.get("mark") or "", "decision": choice.get("decision") or "",
        "note": choice.get("note") or "",
        "kept": kept, "bot": row.get("bot")}


def chose(choice):
    """Whether you chose anything for a row: a Mark or a Decision."""
    return bool(choice.get("mark") or choice.get("decision"))
