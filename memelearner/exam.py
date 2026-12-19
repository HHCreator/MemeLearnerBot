"""The exam: how often the model's answer would have been your decision, so the bot knows
which rows it may decide by itself, and whether a change (the skill, another model) helps.

    py -m memelearner exam                 what the judge said when you decided, against
                                           what you decided: no model is asked
    py -m memelearner exam --from DIR      ... with the verdicts in other cache folders too
                                           (their surf folders: a test copy, an older one)
    py -m memelearner exam build           the exam's questions: each phrase you decided,
                                           asked the way the judge asks now
    py -m memelearner exam run             ask a model the exam's questions, and score it
                                           (--model, --limit, --part test or train): as the
                                           judge asks, and with the rules of the skill too
                                           (drafts and all) when there are any (--skill)
    py -m memelearner exam compare         the runs side by side, on the exam's test part
    py -m memelearner exam data            the exam's train part as lessons for a model of
                                           your own (tools/finetune.py teaches it them)

Your decisions are memes.json's (a learned meme or one of its variants: Add; a phrase
turned down, or one on a pattern turned down: Not a meme) and the decision log's
(decisions.py), which also says what the model answered when you decided. What the judge
said comes from judge.json, candidates.json and auto/pool.json in the cache folders: the
newest verdict of each phrase.

The past (past()): each phrase you decided that the judge had judged, with its verdict and
your decision, by where the report put it (review._group(): memes whose meaning passed its
blind test, memes a line, video or page explains, the other memes, unclear, and names,
game words and everyday words). It "follows" you when the simplest rule would have decided
as you did: Add what the model calls a meme, turn down the rest.

The exam (build(), run()): those answers came from older prompts and fewer lines, so
build() asks again: for each decided phrase it makes the judge's question
(judging.question_of()) from what this cache folder read, with the learned memes and the
turned-down phrases like it as memes.json has them without it; else the answer would be in
the question (阿一古 shown as a learned meme to a model asked about 阿一古). A phrase in the
decision log goes in as it was asked then, before you decided. A fixed TEST_SHARE of the
phrases (by a hash of their key) are the "test" part: what the bot learns from your
decisions (the skill) comes only from the others, and is scored on these.

Lessons (lessons()): the train part's questions with the answer the judge should have
given, your decision in the judge's words, for fine-tuning a local model on how you decide
(tools/finetune.py); the test part stays out of them, so the exam can score that model too.

Everything goes to surf/exam/ in the cache folder: past.json and past.md, exam.json,
run-<model>-<when>.json and .md for each run, compare.md (compare(): the newest run of
each model and rules, on the test part, and on the phrases all of them answered) and
train.jsonl (the lessons). Nothing else is written: not memes.json, not judge.json, nor
what the bot read.
"""

import collections
import concurrent.futures
import copy
import hashlib
import json
import os
import re
import time

from . import decisions, explainers, judging, review, skill, store, surf, variants

VERSION = 1  # exam.json's format
TEST_SHARE = 0.3  # the share of the phrases in the exam's test part
ADD, NOT = "Add", "Not a meme"
GROUPS = {0: "盲测通过的梗", 1: "有句子、视频或网页解释的梗", 2: "别的梗（意思是猜的、没有意思，或者没通过盲测）",
          3: "看不出是什么", 4: "名字、游戏术语、普通的话"}  # review._group()'s, as the report says them
SHOWN_MISSES = 60  # phrases listed in past.md where the rule isn't your decision
SHOWN_ANSWERS = 40  # meanings listed in a run's .md beside the one learned
PARALLEL = 4  # questions asked at once of an online model; an Ollama model gets one at a time


def exam_dir():
    return os.path.join(surf.SURF_DIR, "exam")


def exam_file():
    return os.path.join(exam_dir(), "exam.json")


def _write(name, content):
    """Write a file in exam_dir(): JSON for a dict or a list, else text. Returns its path."""
    path = os.path.join(exam_dir(), name)
    os.makedirs(exam_dir(), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        if isinstance(content, (dict, list)):
            json.dump(content, f, ensure_ascii=False, indent=1)
        else:
            f.write(content)
    os.replace(path + ".tmp", path)
    return path


# -- your decisions ---------------------------------------------------------------------------

def _on_pattern(phrase, rejected):
    """The pattern turned down whole (XX加油) that phrase is on, or None."""
    shape = surf._bare(variants.pattern(phrase))
    for key, entry in rejected.items():
        if store.is_pattern(key) and (phrase in (entry.get("phrases") or []) or
                                      surf._bare(key) == shape):
            return key
    return None


def decision_of(phrase, data):
    """Your decision on a phrase by memes.json (data: its content): (ADD, the learned meme it
    is), (NOT, the phrase or the pattern turned down that it is on), or (None, None); also
    for one the bot decided by itself (store.bot_phrases(), store.by_bot(): not yours)."""
    phrase = store.normal(phrase)
    owner = store.owners(data["memes"])
    if phrase in owner:
        meme = owner[phrase]
        return (None, None) if phrase in store.bot_phrases(meme, data["memes"][meme]) else \
            (ADD, meme)
    if phrase in data["rejected"]:
        return (None, None) if store.by_bot(data["rejected"][phrase]) else (NOT, phrase)
    pattern = _on_pattern(phrase, data["rejected"])
    return (NOT, pattern) if pattern else (None, None)


def _without(data, phrase):
    """memes.json's content without what you decided about phrase: the learned meme it is,
    with all its ways of writing it, or the phrase and the pattern turned down it is on."""
    decision, meme = decision_of(phrase, data)
    if decision is None:
        return data
    data = copy.deepcopy(data)
    if decision == ADD:
        data["memes"].pop(meme, None)
    else:
        data["rejected"].pop(meme, None)
        data["rejected"].pop(store.normal(phrase), None)
    return data


def part_of(key):
    """"test" or "train": the exam's part a phrase is in, the same every time."""
    digest = int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)
    return "test" if digest % 1000 < TEST_SHARE * 1000 else "train"


def _about(decision, meme, data):
    """What memes.json says about a decision: {"kept": the learned meme's meaning, "notes":
    your notes on it} for an Add, {"reason": why you turned it down} for Not a meme."""
    if decision == ADD:
        entry = data["memes"].get(meme) or {}
        return {"kept": entry.get("meaning", ""), "notes": list(entry.get("notes") or [])}
    return {"reason": (data["rejected"].get(meme) or {}).get("reason", "")}


# -- what the judge said ----------------------------------------------------------------------

def verdicts(folders=None):
    """{"game:phrase": {"verdict", "candidate", "folder"}}: the newest verdict of each phrase
    in the cache folders (their surf folders; default: this one), from judge.json (any
    version), candidates.json and auto/pool.json, and the candidate the finder listed it as
    (None when only judge.json has it)."""
    found = {}
    for folder in folders or [surf.SURF_DIR]:
        listed = []
        for name in ("candidates.json", os.path.join("auto", "pool.json")):
            candidates = surf._load_json(os.path.join(folder, name), {}).get("candidates") or []
            listed += list(candidates.values()) if isinstance(candidates, dict) else candidates
        judged = surf._load_json(os.path.join(folder, "judge.json"), {}).get("judged") or {}
        seen = [(key, verdict, None) for key, verdict in judged.items()]
        seen += [(f"{c['game']}:{c['phrase']}", c.get("judge"), c) for c in listed
                 if isinstance(c, dict) and c.get("phrase") and c.get("game")]
        for key, verdict, candidate in seen:
            if not isinstance(verdict, dict) or not verdict.get("verdict"):
                if candidate is not None and key in found and found[key]["candidate"] is None:
                    found[key]["candidate"] = candidate  # listed, judged elsewhere
                continue
            old = found.get(key)
            if old is None or (verdict.get("judged") or "") > (old["verdict"].get("judged") or ""):
                found[key] = {"verdict": verdict, "folder": folder,
                              "candidate": candidate or (old or {}).get("candidate")}
            elif candidate is not None and old["candidate"] is None:
                old["candidate"] = candidate
    return found


def _pair(key, decision, meme, said, where, data, note=None):
    """One phrase you decided and what the judge said: see past()."""
    game, _, phrase = key.partition(":")
    pair = {"key": key, "game": game, "phrase": phrase, "decision": decision, "meme": meme,
            "group": review._group(said), "verdict": said.get("verdict", ""),
            "kind": said.get("kind", ""), "meaning": said.get("meaning", ""),
            "guess": bool(said.get("guess")), "why": said.get("why", ""),
            "model": said.get("model", ""), "judged": said.get("judged", ""), "from": where}
    pair.update(_about(decision, meme, data))
    if note:
        pair["note"] = note
    return pair


def past(folders=None, data=None, log=None):
    """Each phrase you decided (Add or Not a meme) that the judge had judged: [{"key",
    "game", "phrase", "decision", "meme": the learned meme it is, or how it was turned down,
    "group": where the report put it (review._group()), "verdict", "kind", "meaning",
    "guess", "why", "model", "judged": what the judge said, "from": the cache folder it was
    found in, or "log" (decisions.py), "kept", "notes" (an Add) or "reason" (Not a meme): what
    memes.json says, and "note": what you wrote with it in the report, for one in the log}],
    sorted by key. data: memes.json's content; log: the decision log's records (default:
    read them)."""
    data = store.load() if data is None else data
    log = decisions.load() if log is None else log
    pairs = {}
    for key, found in verdicts(folders).items():
        decision, meme = decision_of(key.partition(":")[2], data)
        if decision is not None:
            pairs[key] = _pair(key, decision, meme, found["verdict"], found["folder"], data)
    for record in log:  # what you chose then, and what the model said when you chose it
        said = dict(record.get("said") or {}, model=record.get("model", ""),
                    judged=record.get("done", ""))
        if record.get("by", "you") == "you" and record.get("decision") in (ADD, NOT) and \
                said.get("verdict"):
            meme = decision_of(record["phrase"], data)[1] or record["phrase"]
            pairs[record["key"]] = _pair(record["key"], record["decision"], meme, said, "log",
                                         data, record.get("note") or None)
    return [pairs[key] for key in sorted(pairs)]


def agreement(pairs):
    """How the judge's answers stand to your decisions: {"pairs", "add", "not": how many
    phrases, added and turned down, "groups": {group: {ADD: n, NOT: n}}, "kinds": {kind:
    {ADD: n, NOT: n}}, "follows": how many the rule (Add a meme, turn down the rest) decides
    as you did, "misses": the pairs it doesn't}."""
    groups = {group: {ADD: 0, NOT: 0} for group in list(GROUPS) + [5]}
    kinds = collections.defaultdict(lambda: {ADD: 0, NOT: 0})
    misses = []
    for pair in pairs:
        groups[pair["group"]][pair["decision"]] += 1
        kinds[pair["kind"] or "unclear"][pair["decision"]] += 1
        if (ADD if pair["group"] <= 2 else NOT) != pair["decision"]:  # 0 to 2: memes
            misses.append(pair)
    return {"pairs": len(pairs), "add": sum(p["decision"] == ADD for p in pairs),
            "not": sum(p["decision"] == NOT for p in pairs),
            "groups": {group: counts for group, counts in groups.items() if sum(counts.values())},
            "kinds": dict(kinds), "follows": len(pairs) - len(misses), "misses": misses}


def _share(part, whole):
    return f"{100 * part / whole:.0f}%" if whole else "-"


def _cell(text):
    """Text for a cell of a Markdown table: on one line, no | in it."""
    return " ".join(str(text or "").split()).replace("|", "/")


def past_markdown(found, pairs_from):
    """past()'s agreement() as a page to read (Chinese, like the reports)."""
    lines = ["# 考试：你做决定时 judge 是怎么说的", "",
             f"一共 {found['pairs']} 个说法：你 Add 了 {found['add']} 个，Not a meme {found['not']} 个"
             f"（judge 的结论来自：{pairs_from}）。",
             f"如果照 judge 的结论自己决定（说是梗就 Add，不是就 Not a meme），有 {found['follows']} 个"
             f"和你一样（{_share(found['follows'], found['pairs'])}）。", "",
             "| judge 的结论（报告里的分组） | 你 Add | 你 Not a meme | 照结论决定，和你一样 |",
             "| --- | --- | --- | --- |"]
    for group, counts in found["groups"].items():
        same = counts[ADD] if group <= 2 else counts[NOT]  # groups 0 to 2: the model's memes
        lines.append(f"| {GROUPS.get(group, '没判过')} | {counts[ADD]} | {counts[NOT]} | "
                     f"{_share(same, counts[ADD] + counts[NOT])} |")
    lines += ["", "| 模型说它是 | 你 Add | 你 Not a meme |", "| --- | --- | --- |"]
    for kind, counts in sorted(found["kinds"].items(), key=lambda item: -sum(item[1].values())):
        lines.append(f"| {kind} | {counts[ADD]} | {counts[NOT]} |")
    misses = found["misses"]
    if misses:
        lines += ["", f"## 和你不一样的 {len(misses)} 个"
                  + (f"（列出前 {SHOWN_MISSES} 个）" if len(misses) > SHOWN_MISSES else ""), "",
                  "| 说法 | judge 说 | 你的决定 | 你写的（补充或理由） |", "| --- | --- | --- | --- |"]
        for pair in misses[:SHOWN_MISSES]:
            said = pair["kind"] + (f"：{pair['meaning']}" if pair["meaning"] else "") + \
                (f"（{pair['why']}）" if pair["why"] and not pair["meaning"] else "")
            wrote = pair.get("note") or "；".join(pair.get("notes") or []) or pair.get("reason", "")
            lines.append(f"| {_cell(pair['phrase'])} | {_cell(said)} | {pair['decision']} | "
                         f"{_cell(wrote)} |")
    return "\n".join(lines) + "\n"


def review_past(folders=None):
    """past() and agreement(), written to exam/past.json and past.md. Returns agreement()."""
    pairs = past(folders)
    found = agreement(pairs)
    where = sorted({pair["from"] for pair in pairs}) or ["-"]
    _write("past.json", {"made": time.strftime("%Y-%m-%d %H:%M"), "folders": where,
                         "pairs": pairs, "agreement": {k: v for k, v in found.items()
                                                       if k != "misses"}})
    _write("past.md", past_markdown(found, "、".join(store.shown(w) if w != "log" else
                                                     "决定记录" for w in where)))
    return found


# -- the exam -----------------------------------------------------------------------------------

def load():
    """exam.json: {"version", "made", "items": [...]} (build()); no items before build()."""
    exam = surf._load_json(exam_file(), {})
    return exam if exam.get("version") == VERSION else {"version": VERSION, "items": []}


def build(folders=None, data=None, log=None):
    """Make the exam and write it to exam/exam.json: for each phrase you decided that the
    cache folders have a verdict for (verdicts()), the question the judge would ask about
    it now (judging.question_of()), from the lines, titles and explaining videos this cache
    folder has, with the learned memes and turned-down phrases like it as memes.json has
    them without it (_without()); a phrase in the decision log as it was asked then. Each
    item: {"key", "game", "phrase", "decision", "meme", "kept", "notes" or "reason"
    (_about()), "part": "test" or "train" (part_of()), "from": where its question comes
    from, "question"}. A phrase with no line left to ask about is left out (in "missing").
    Returns the exam."""
    data = store.load() if data is None else data
    log = decisions.load() if log is None else log
    wanted = []
    for key, found in verdicts(folders).items():
        game, _, phrase = key.partition(":")
        decision, meme = decision_of(phrase, data)
        if decision is not None:
            candidate = found["candidate"] or {"phrase": phrase, "game": game,
                                               "people": found["verdict"].get("people", 0)}
            wanted.append((key, decision, meme, candidate, found["folder"]))
    asked = {record["key"]: record for record in log if record.get("asked") and
             record.get("by", "you") == "you" and record.get("decision") in (ADD, NOT)}
    candidates = [candidate for key, decision, meme, candidate, folder in wanted
                  if key not in asked]
    spans = {}
    used = judging.uses_of(candidates, spans) if candidates else {}
    lines = judging.usage_lines(set(used), found=used)
    videos = surf._load_json(surf.VIDEOS_FILE, {})
    told = explainers.explained()
    alike = judging.alike_of(candidates, candidates)
    items, missing = [], []
    for key, decision, meme, candidate, folder in wanted:
        item = {"key": key, "game": candidate["game"], "phrase": candidate["phrase"],
                "decision": decision, "meme": meme, "part": part_of(key)}
        item.update(_about(decision, meme, data))
        if key in asked:  # asked before you decided: nothing of your decision is in it
            items.append(dict(item, **{"from": "log", "question": asked.pop(key)["asked"]}))
            continue
        where = (candidate["game"], candidate["phrase"])
        said = lines.get(where) or [judging._shown(example["text"]) for example in
                                    candidate.get("examples") or [] if example.get("text")]
        if not said:
            missing.append(key)
            continue
        question, _ = judging.question_of(
            candidate, said, judging._titles(used.get(where) or [], videos), told.get(key, ()),
            judging.learned_like(candidate["phrase"], _without(data, candidate["phrase"])),
            alike.get(key, ()), judging.moments(used.get(where) or [], spans, said))
        items.append(dict(item, **{"from": store.shown(folder), "question": question}))
    for key, record in asked.items():  # decided in a report, and no cache has its verdict now
        decision, meme = decision_of(record["phrase"], data)
        if decision is None:
            decision, meme = record["decision"], record["phrase"]  # forgotten since
        item = {"key": key, "game": record.get("game", ""), "phrase": record["phrase"],
                "decision": decision, "meme": meme, "part": part_of(key), "from": "log",
                "question": record["asked"]}
        item.update(_about(decision, meme, data))
        items.append(item)
    items.sort(key=lambda item: item["key"])
    exam = {"version": VERSION, "made": time.strftime("%Y-%m-%d %H:%M"),
            "folders": [store.shown(folder) for folder in folders or [surf.SURF_DIR]],
            "items": items, "missing": sorted(missing)}
    _write("exam.json", exam)
    return exam


def score(answers):
    """How a run's answers stand to your decisions: {"all", "test", "train": {"answers",
    "same": how many say what you decided (a meme for an Add, anything else for Not a
    meme)}, "kinds": {kind: {ADD: n, NOT: n}}}."""
    found = {part: {"answers": 0, "same": 0} for part in ("all", "test", "train")}
    kinds = collections.defaultdict(lambda: {ADD: 0, NOT: 0})
    for answer in answers:
        for part in ("all", answer["part"]):
            found[part]["answers"] += 1
            found[part]["same"] += answer["same"]
        kinds[answer["kind"]][answer["decision"]] += 1
    found["kinds"] = dict(kinds)
    return found


def _name(model):
    """A model's name as part of a file name (deepseek/deepseek-flash -> deepseek-flash)."""
    return re.sub(r"[^\w.-]+", "-", model.rsplit("/", 1)[-1]).strip("-") or "model"


SKILLS = {"none": "不带规则", "checked": "带上你确认过的规则", "all": "带上所有规则（包括还没检查的草稿）"}


def run_markdown(result):
    """A run (run()) as a page to read."""
    found, answers = result["score"], result["answers"]
    rules = result.get("skill") or {"mode": "none", "rules": 0}
    lines = [f"# 考试：{result['model']}，{SKILLS[rules['mode']]}"
             + (f"（{rules['rules']} 条）" if rules["rules"] else "") + f"，{result['made']}", ""]
    if result.get("stopped"):
        lines += [f"只问了 {len(answers)} 个（一共 {result['asked']} 个）就停了：{result['stopped']}", ""]
    if result.get("looped"):
        lines += [f"有 {result['looped']} 个问题模型一直重复同一个词，再问一次也一样，没有答案，"
                  "算作看不出（kind unclear）。", ""]
    for part, name in (("all", "全部"), ("test", "测试部分"), ("train", "其余部分")):
        counted = found[part]
        if counted["answers"]:
            lines.append(f"- {name}：{counted['answers']} 个说法，{counted['same']} 个和你的决定一样"
                         f"（{_share(counted['same'], counted['answers'])}）")
    lines += ["", "| 模型说它是 | 你 Add | 你 Not a meme |", "| --- | --- | --- |"]
    for kind, counts in sorted(found["kinds"].items(), key=lambda item: -sum(item[1].values())):
        lines.append(f"| {kind} | {counts[ADD]} | {counts[NOT]} |")
    wrong = [answer for answer in answers if not answer["same"]]
    if wrong:
        lines += ["", f"## 和你不一样的 {len(wrong)} 个", "", "| 说法 | 模型说 | 你的决定 |",
                  "| --- | --- | --- |"]
        lines += [f"| {_cell(a['phrase'])} | {_cell(a['kind'] + ('：' + a['meaning'] if a['meaning'] else ''))}"
                  f" | {a['decision']} |" for a in wrong]
    meant = [answer for answer in answers if answer["decision"] == ADD and answer["meaning"]]
    if meant:
        lines += ["", "## 意思：模型写的和学成的"
                  + (f"（前 {SHOWN_ANSWERS} 个）" if len(meant) > SHOWN_ANSWERS else ""), "",
                  "| 说法 | 模型写的 | 学成的意思 |", "| --- | --- | --- |"]
        lines += [f"| {_cell(a['phrase'])} | {_cell(a['meaning'])} | {_cell(a['kept'])} |"
                  for a in meant[:SHOWN_ANSWERS]]
    return "\n".join(lines) + "\n"


def run(model=None, limit=None, part=None, rules="none"):
    """Ask model (default judging.MODEL) the exam's questions (only one part's, "test" or
    "train", when part is given; the first limit of them), the way the judge asks its
    first question, with the rules of the skill (skill.py) of a mode: "none", "checked"
    (the ones the judge goes by) or "all" (the drafts too); PARALLEL at a time when it is an
    online model; and score the answers (score()). Writes
    exam/run-<model>[-skill-<mode>]-<when>.json and .md, also when stopped partway (the
    model stops answering, or Ctrl+C: the answers so far). Returns {"model", "made", "part",
    "skill": {"mode", "rules": how many, "mark": skill.mark()}, "asked": how many
    questions, "stopped": why it stopped partway (None when it didn't), "seconds": how long
    a question took on average (all the time over the answers), "looped": questions a local
    model kept repeating itself on (judging.UNLOOP: no answer, so "unclear"), "answers": [{"key",
    "phrase", "part", "decision", "kind", "meaning", "english", "why", "kept", "same"}] in
    the exam's order, "score", "files": the two files}. Raises judging.ModelUnavailable when
    the model can't be asked at all (no stand-in: the exam is of this model), and ValueError
    when there is no exam yet or skill.json can't be read."""
    model = model or judging.MODEL
    items = [item for item in load()["items"] if part in (None, item["part"])][:limit]
    if not items:
        raise ValueError("no exam yet: run py -m memelearner exam build first")
    went_by = skill.rules(rules)
    told = judging.with_rules(skill.block(went_by))
    judging.check_model(model)
    spent_before = collections.Counter(judging.usage[model])
    answered, made, stopped = {}, time.strftime("%Y-%m-%d %H:%M"), None
    print(f"Asking {model} the exam's {len(items)} questions"
          + (f", with {len(went_by)} rules of the skill" if went_by else "") + " ...")
    started = time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(PARALLEL if judging.online(model) else 1)
    asking = {pool.submit(judging._answer, told, item["question"], model): item
              for item in items}
    try:
        for future in concurrent.futures.as_completed(asking):
            item, answer = asking[future], future.result()
            kind = answer.get("kind") if answer.get("kind") in judging.KINDS else "unclear"
            meme = kind == "meme"
            same = meme == (item["decision"] == ADD)
            answered[item["key"]] = {
                "key": item["key"], "phrase": item["phrase"], "part": item["part"],
                "decision": item["decision"], "kind": kind,
                "meaning": judging._text(answer.get("meaning")) if meme else "",
                "english": judging._text(answer.get("english")) if meme else "",
                "why": judging._text(answer.get("why")), "kept": item.get("kept", ""),
                "same": same}
            print(f"  {len(answered)}/{len(items)} {item['phrase']}: {kind}"
                  f"{'' if same else '  (you: ' + item['decision'] + ')'}")
    except judging.ModelUnavailable as error:
        stopped = str(error)
        print(f"Stopped: {error}. Scoring the answers so far.")
    except KeyboardInterrupt:
        stopped = "Ctrl+C"
        print("Stopped: scoring the answers so far.")
    finally:
        for future in asking:
            future.cancel()  # the questions not sent yet
        pool.shutdown()
    answers = [answered[item["key"]] for item in items if item["key"] in answered]
    took = time.monotonic() - started
    spent = judging.usage[model] - spent_before
    result = {"model": model, "made": made, "part": part or "all",
              "skill": {"mode": rules, "rules": len(went_by), "mark": skill.mark(went_by)},
              "asked": len(items), "stopped": stopped,
              "seconds": round(took / len(answers), 1) if answers else None,
              "looped": spent["looped"], "answers": answers, "score": score(answers)}
    if spent["looped"]:
        print(f"{model} kept repeating itself on {spent['looped']} question(s), also when asked "
              "again: no answer there, so they count as unclear.")
    stem = f"run-{_name(model)}" + (f"-skill-{rules}" if went_by else "") + \
        f"-{time.strftime('%Y%m%d-%H%M')}"
    result["files"] = [_write(stem + ".json", result), _write(stem + ".md", run_markdown(result))]
    if judging.online(model) and spent["calls"]:
        print(judging._spent(model, spent))
    return result


# -- the runs side by side --------------------------------------------------------------------

def runs():
    """The newest run of each model with each set of rules (none, or the skill's of a mode,
    by their mark) in exam_dir(), as run() wrote them, each with its "file": [result], the
    oldest first."""
    found = {}
    names = sorted(os.listdir(exam_dir())) if os.path.isdir(exam_dir()) else []
    for name in names:
        if not (name.startswith("run-") and name.endswith(".json")):
            continue
        result = surf._load_json(os.path.join(exam_dir(), name), {})
        if not result.get("model") or not isinstance(result.get("answers"), list):
            continue
        rules = result.get("skill") or {}
        group = (result["model"], rules.get("mode", "none") if rules.get("rules") else "none",
                 rules.get("mark", "") if rules.get("rules") else "")
        if group not in found or (result.get("made") or "") >= (found[group].get("made") or ""):
            found[group] = dict(result, file=name)
    return sorted(found.values(), key=lambda result: (result.get("made") or "", result["file"]))


def compare(results=None):
    """How runs (default: runs()) do on the exam's test part, the phrases no rule of the
    skill was drafted from: each on the test phrases it answered, and all of them on the
    ones every one of them answered, so models and rules compare on the same questions.
    Returns {"common": how many test phrases all answered, "runs": [{"model", "rules": the
    mode ("none" for none), "count": how many rules, "made", "file", "part", "stopped",
    "seconds", "test": {"answers", "same"}, "common": {"answers", "same"}}], the best on
    the common phrases first}."""
    results = runs() if results is None else results
    tested = [{answer["key"]: answer for answer in result["answers"]
               if answer.get("part") == "test"} for result in results]
    common = set.intersection(*(set(answers) for answers in tested)) if tested else set()
    found = []
    for result, answers in zip(results, tested):
        rules = result.get("skill") or {}
        found.append({
            "model": result["model"],
            "rules": rules.get("mode", "none") if rules.get("rules") else "none",
            "count": rules.get("rules", 0), "made": result.get("made", ""),
            "file": result.get("file", ""), "part": result.get("part", "all"),
            "stopped": result.get("stopped"), "seconds": result.get("seconds"),
            "test": {"answers": len(answers),
                     "same": sum(bool(answer["same"]) for answer in answers.values())},
            "common": {"answers": len(common),
                       "same": sum(bool(answers[key]["same"]) for key in common)}})
    found.sort(key=lambda run: (-run["common"]["same"], -run["test"]["same"], run["made"]))
    return {"common": len(common), "runs": found}


def compare_markdown(found):
    """compare()'s answer as a page to read."""
    lines = ["# 考试：几次考试放在一起比", "",
             "只算考试的测试部分：总结 skill 规则时没看过这些说法。「大家都答了的」是每次考试都答了的那些"
             f"（{found['common']} 个），在同样的题上比。", "",
             "| 模型 | 规则 | 测试部分答了 | 和你一样 | 大家都答了的里和你一样 | 平均每题（秒） | 考试时间 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for run in found["runs"]:
        rules = SKILLS[run["rules"]] + (f"（{run['count']} 条）" if run["count"] else "")
        test, common = run["test"], run["common"]
        lines.append(
            f"| {_cell(run['model'])} | {rules} | {test['answers']}"
            + ("（中途停了）" if run["stopped"] else "")
            + f" | {test['same']}（{_share(test['same'], test['answers'])}） | "
            f"{common['same']} / {common['answers']}（{_share(common['same'], common['answers'])}） | "
            f"{run['seconds'] if run['seconds'] is not None else '-'} | {run['made']} |")
    if not found["runs"]:
        lines.append("| 还没有考过 | | | | | | |")
    return "\n".join(lines) + "\n"


def review_compare():
    """compare(), written to exam/compare.md. Returns compare()'s answer with "file"."""
    found = compare()
    found["file"] = _write("compare.md", compare_markdown(found))
    return found


# -- lessons for a model of your own ----------------------------------------------------------

LESSONS = "train.jsonl"  # in exam_dir(): the lessons, one JSON line each
# The reason a lesson's answer gives when neither you nor the judge gave one that fits
WHY = {ADD: "例句里大家把它当梗用，不只是字面意思。", NOT: "这里只是字面意思或者普通的话，不算梗。"}
# Where a question can show a learned meme's source, and the judge's source_how for it
SHOWS_SOURCE = (("learned", ("learned",)), ("video", ("videos",)), ("page", ("pages",)),
                ("explanation", ("explanations",)), ("guess", ("alike", "lines")))
AUTO_REASONS = ("not a meme (", "the whole pattern")  # reasons the report wrote, not you


def _source(entry, question):
    """A learned meme's source (the phrase of memes.json's "source") as a lesson's answer
    gives it, with how the question shows it (judging.EXPLAIN's source_how); ("", "") when
    the question doesn't show it, since the judge may only name a source it was given."""
    source = (entry.get("source") or {}).get("phrase") or ""
    for how, fields in SHOWS_SOURCE if source else ():
        if any(source in json.dumps(question.get(field) or [], ensure_ascii=False)
               for field in fields):
            return source, how
    return "", ""


def answer_of(item, data, said=None):
    """The answer the judge should have given to an exam item, in judging.EXPLAIN's format:
    for an Add, a meme with your learned meaning (memes.json's meaning, english and
    meme_when, and its source where the question shows it); for Not a meme, the kind the
    judge said when it said no meme, else "everyday". The reason: yours (a reason you wrote
    when you turned it down), else the judge's (said: its answer in a run) when it decided
    as you did, else WHY's."""
    said = said or {}
    agrees = said.get("kind") in judging.KINDS and \
        (said["kind"] == "meme") == (item["decision"] == ADD)
    answer = dict.fromkeys(("kind", "meaning", "english", "literal", "source", "source_how",
                            "when", "why"), "")
    if item["decision"] == ADD:
        entry = data["memes"].get(item["meme"]) or {}
        source, how = _source(entry, item["question"])
        if store.owners(data["memes"]).get(store.normal(source)) == item["meme"]:
            source, how = "", ""  # another way of writing this meme: not where it came from
        answer.update(kind="meme", meaning=entry.get("meaning") or item.get("kept") or "",
                      english=entry.get("english") or "", source=source, source_how=how,
                      when=entry.get("meme_when") or "")
        why = ""
    else:
        answer["kind"] = said["kind"] if agrees else "everyday"
        why = item.get("reason") or ""
        why = "" if why.startswith(AUTO_REASONS) else " ".join(why.split())
    answer["why"] = why or (agrees and said.get("why")) or WHY[item["decision"]]
    return answer


def _judges_words(rules):
    """The newest run of the judge's model (judging.MODEL) that answered the train part,
    one with the rules of this mode if there is one: ({key: its answer}, its file name);
    ({}, None) when there is none."""
    best = None
    for result in runs():
        told = result.get("skill") or {}
        if result["model"] != judging.MODEL or result.get("part") == "test":
            continue
        rank = ((told.get("mode") if told.get("rules") else "none") == rules,
                result.get("made") or "")
        if best is None or rank >= best[0]:
            best = (rank, result)
    if best is None:
        return {}, None
    return {answer["key"]: answer for answer in best[1]["answers"]}, best[1]["file"]


def lessons(rules="checked", data=None):
    """The exam's train part as lessons for a model of your own: [{"key", "decision",
    "messages": [the judge's instructions with the skill's rules of a mode, as exam run asks
    ("system"); the question, as the judge sends it ("user"); answer_of() as JSON
    ("assistant")]}], and the file name of the run whose words they use (None for none).
    Only the train part: the test part stays the exam's, to score the model taught. Raises
    ValueError when there is no exam yet or skill.json can't be read, OSError when it
    can't be read at all."""
    data = store.load() if data is None else data
    items = [item for item in load()["items"] if item["part"] == "train"]
    if not items:
        raise ValueError("no exam yet: run py -m memelearner exam build first")
    told = judging.with_rules(skill.block(skill.rules(rules)))
    said, used = _judges_words(rules)
    found = []
    for item in items:
        answer = answer_of(item, data, said.get(item["key"]))
        found.append({"key": item["key"], "decision": item["decision"], "messages": [
            {"role": "system", "content": told},
            {"role": "user", "content": json.dumps(item["question"], ensure_ascii=False)},
            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]})
    return found, used


def write_lessons(rules="checked"):
    """lessons() written to exam/train.jsonl, one JSON line each. Returns {"file",
    "lessons", "add", "not": how many, "run": the run whose words they use (None for none),
    "rules": how many rules they ask with}."""
    found, used = lessons(rules)
    path = os.path.join(exam_dir(), LESSONS)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        for lesson in found:
            f.write(json.dumps(lesson, ensure_ascii=False) + "\n")
    os.replace(path + ".tmp", path)
    return {"file": path, "lessons": len(found),
            "add": sum(lesson["decision"] == ADD for lesson in found),
            "not": sum(lesson["decision"] == NOT for lesson in found), "run": used,
            "rules": len(skill.rules(rules))}
