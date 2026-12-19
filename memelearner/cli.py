"""The command line: py -m memelearner COMMAND, or memelearner COMMAND once pip-installed.

    py -m memelearner learn                    read Bilibili, then list the phrases, sentence
                                               templates and copypasta people send
    py -m memelearner judge                    a model tells memes from names
    py -m memelearner explain                  read videos that explain the memes it found
    py -m memelearner compare qwen3:14b deepseek/deepseek-flash   several models side by side
    py -m memelearner candidates               what the last run found, to look through
    py -m memelearner watching                 what the model wasn't sure of yet
    py -m memelearner accept 阿一古 --meaning "..."   learn a phrase as a meme
    py -m memelearner accept chovy同意了 --note "..."   ... merging your note with the meaning
    py -m memelearner reject 下路               turn a phrase down: it isn't listed again
    py -m memelearner forget 下路               undo accept or reject
    py -m memelearner memes                    the memes learned so far
    py -m memelearner lookup 绷不住了            one learned meme
    py -m memelearner find "这下真的绷不住了"     the learned memes in a text
    py -m memelearner live https://live.bilibili.com/6 --until 22:55   record a live room's danmu
    py -m memelearner live-phrases             the phrases in the last recording, and which are new
    py -m memelearner report                   the report in your browser: mark, decide, then 完成
    py -m memelearner live-report              live-phrases, judge and explain, then the report
    py -m memelearner uses                     a model writes when and how each meme is said
    py -m memelearner regroup                  put the old memes together by their skeletons
    py -m memelearner say "TheShy 一级被抓送了两个"   a few danmu lines with the memes that fit
    py -m memelearner say                      the page: say what's going on, rate the lines
    py -m memelearner live-say https://live.bilibili.com/6   say lines by itself as a room goes on
    py -m memelearner sources 阿一古 --explain   which search engines and wikis explain some memes
    py -m memelearner auto start               run by itself for days (Windows Task Scheduler)
    py -m memelearner auto extend --days 4     ... for 4 days from its start instead
    py -m memelearner auto status | stop | report   how it's going, stop it, what it found

py surf.py is short for learn, with the same options (py -m memelearner learn --help), and
learn --judge also judges what it found (learn --explain then also reads videos that explain
the memes, and judges them again). candidates, watching, memes, lookup, find and say take
--json to print JSON for another program (UTF-8) instead of lines for people, in the shapes
__init__.py describes; lookup exits with 1 when the phrase isn't a learned meme. With
MEMELEARNER_LOG set to a file, what a command prints goes to that file too (and only there
when there's no window, as with pythonw).
"""

import argparse
import json
import os
import sys
import time

from . import (ModelUnavailable, accept, auto, candidates, explainers, find, forget, judging,
               livesay, lookup, meanings, memes, nicknames, reject, store, surf, watching, web)


def _print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=1))


FOUND = {"whole": "the whole line", "pattern": "on its template", "inside": "in the line",
         "copypasta": "a copy of it", "context": "may be: an everyday word, or a new fill"}


def _show_meme(meme):
    games = ", ".join(meme["games"]) or "-"
    meaning = " / ".join(part for part in (meme["meaning"], meme["english"]) if part)
    written = meme.get("variants") or []
    also = f"  (also {', '.join(written[:3])}{' ...' if len(written) > 3 else ''})" if written else ""
    print(f"  {meme['phrase']}  [{games}]  {meaning or '(no meaning yet)'}{also}")


def _show_candidate(c):
    how = c["status"] if c["status"] != "rising" else f"rising x{c['rise']}"
    alone = f", {round(c['alone'] * 100)}% on its own" if c.get("alone") is not None else ""
    kind, phrase = c.get("kind"), c["phrase"]
    if kind == "template":  # a sentence with a space: what goes in it, and how many say each
        fills = c.get("fills") or []
        also = ", fills " + ", ".join(f"{f['fill']} {f['people']}" for f in fills[:4]) + (
            " ..." if len(fills) > 4 else "")
        phrase = f"template {phrase}"
    elif kind == "copypasta":  # a long text many people copy, a little changed
        also = f", {len(c['variants']) + 1} versions" if c.get("variants") else ""
        phrase = f"copypasta {phrase[:30]}{'...' if len(phrase) > 30 else ''}"
    else:
        also = "".join(f", also {v['phrase']}" for v in (c.get("variants") or [])[:2])
    example = c["examples"][0]["text"] if c["examples"] else ""
    verdict = c.get("judge") or {}
    said = {"meme": f"  -> a meme: {verdict.get('meaning', '')}",
            "not a meme": "  -> not a meme: " + judging.NOT_MEMES.get(verdict.get("kind"), "?"),
            "watching": "  -> watching"}.get(verdict.get("verdict"), "")
    if verdict.get("verdict") == "untested":
        said = "  -> a meme, " + judging.untested(verdict)
    source = verdict.get("source")
    if said and source:
        said += f" (from {source['phrase']}, {'a guess' if source['how'] == 'guess' else 'found'})"
    if said and verdict.get("model") and verdict["model"] != judging.MODEL:
        said += f"  (judged by {verdict['model']})"  # like the offline model, standing in
    pattern = f" 「{c['pattern']}」" if c.get("pattern") not in (None, c["phrase"]) else ""
    print(f"  {c['game']:<9} {how:<12} {phrase}{pattern}  ({c['people']} people{alone}, "
          f"{c['videos']} videos{also})  e.g. {example[:40]}{said}")


def _judge(games, model=None, again=False, hint=True):
    """Judge the last run's candidates and (with hint) say what to do next; False when the
    model couldn't be asked."""
    try:
        with judging.awake():  # a run can take a while: Windows mustn't sleep meanwhile
            judging.judge(games, model, again)
    except ModelUnavailable as error:
        print(f"Couldn't ask the model: {error}.")
        return False
    if not hint:
        return True
    print('Learn one with: py -m memelearner accept PHRASE (it takes the judge\'s meaning '
          'unless it is only a guess, or give your own with --meaning); turn one down with: '
          'py -m memelearner reject PHRASE')
    return True


def _explain(games, phrases=None, links=(), model=None, top=explainers.TOP,
             videos=explainers.VIDEOS, again=False, hearing=True, judge=True):
    """Read videos that explain memes and judge those memes again; False when no model
    could be asked."""
    try:
        with judging.awake():  # hearing and summing up take a while too
            explainers.explain(phrases, games, {phrases[0]: links} if links else None, model,
                               videos, top, again, hearing, judge)
    except ModelUnavailable as error:
        print(f"Couldn't ask the model: {error}. What was read so far is kept.")
        return False
    return True


def _learn(args):
    missing = [path for path in args.known if not os.path.exists(path)]
    if missing:
        sys.exit(f"--known: there's no {', '.join(missing)}")
    try:
        found, summary = surf.learn(args.games, args.days, args.videos, args.people,
                                    not args.no_fetch, known_files=args.known)
    except ValueError as error:
        sys.exit(str(error))
    for game in [game.lower() for game in args.games] if args.games else list(surf.sources()):
        s = summary.get(game)
        if not s:
            print(f"{game}: nothing read yet")
            continue
        print(f"{game}: {s['videos']} videos, {s['recent']} lines from the last {args.days} "
              f"days, {s['before']} from before" + (
                  "" if s["baseline"] else " (too few to compare with: all are a first look)"))
    kinds = [c.get("kind") for c in found]
    print(f"\n{kinds.count(None)} phrases people send on their own (at least {args.people} "
          f"people, in at least {surf.MIN_VIDEOS} videos), {kinds.count('template')} sentence "
          f"templates and {kinds.count('copypasta')} copypasta:")
    for c in found:
        _show_candidate(c)
    print(f"\nSaved them with example lines to {surf.CANDIDATES_FILE}")
    if (args.judge or args.explain) and found:
        print()
        if not _judge(args.games):
            sys.exit("The candidates are saved: judge them later with py -m memelearner judge")
        if args.explain:
            print()
            if not _explain(args.games):
                sys.exit(1)
        return
    print('Learn one with: py -m memelearner accept PHRASE --meaning "..."; '
          "turn one down with: py -m memelearner reject PHRASE")


def _judge_command(args):
    if not _judge(args.games, args.model, args.again):
        sys.exit(1)


def _explain_command(args):
    if args.video and len(args.phrases) != 1:
        sys.exit("--video: give the one phrase the video explains, like: "
                 "py -m memelearner explain 阿一古 --video https://b23.tv/...")
    if not _explain(args.games, args.phrases or None, args.video, args.model, args.top,
                    args.videos, args.again, not args.no_audio, not args.no_judge):
        sys.exit(1)


def _compare(args):
    try:
        judging.compare(args.models, args.games, args.top, args.add)
    except ModelUnavailable as error:
        sys.exit(f"Couldn't compare: {error}.")
    except KeyboardInterrupt:
        sys.exit(f"Stopped. What was judged so far is in {judging.comparison_file('md')}")


def _watching(args):
    found = watching(args.game)
    if args.json:
        return _print_json(found)
    if not found:
        print("Nothing on the watching list.")
    for verdict in found:
        print(f"  {verdict['game']:<9} {verdict['phrase']}  {verdict.get('why', '')}  "
              f"(judged {verdict.get('judged', '?')})")


def _candidates(args):
    found = candidates(args.game)
    if args.json:
        return _print_json(found)
    if not found:
        print("No candidates: run py -m memelearner learn first, or all of them are looked at.")
    for c in found:
        _show_candidate(c)


def _accept(args):
    try:
        meme = accept(args.phrase, meaning=args.meaning, english=args.english, game=args.game,
                      note=args.note, model=args.model)
    except ModelUnavailable as error:
        sys.exit(f"Couldn't ask the model to merge your note: {error}. Nothing was learned.")
    print(f"Learned (saved to {store.MEMES_FILE}):")
    _show_meme(meme)
    left_out = [word for word in meanings.kept(args.note)
                if store.normal(word) not in store.normal(meme["meaning"])]
    if left_out:
        print(f"Check its meaning: it leaves out {', '.join(left_out)} of your note.")


def _reject(args):
    reject(args.phrase, args.reason)
    print(f"Turned down {store.normal(args.phrase)}: it won't be listed again.")


def _forget(args):
    phrase = store.normal(args.phrase)
    if forget(args.phrase):
        print(f"Forgot {phrase}: it is neither learned nor turned down now.")
    else:
        print(f"{phrase} was neither learned nor turned down.")


def _memes(args):
    found = memes(args.game)
    if args.json:
        return _print_json(found)
    if not found:
        print("No memes learned yet: look through py -m memelearner candidates and accept some.")
    for meme in found:
        _show_meme(meme)


def _lookup(args):
    meme = lookup(args.phrase)
    if args.json:
        _print_json(meme)
    elif meme:
        _show_meme(meme)
    else:
        print(f"{store.normal(args.phrase)} isn't a learned meme.")
    if meme is None:
        sys.exit(1)


def _find(args):
    from . import skeletons
    found = find(args.text, args.unsure)
    if args.json:
        return _print_json(found)
    if not found:
        print("No learned memes in it." + ("" if args.unsure else
                                          " (--unsure: also the ones that may be)"))
    for meme in found:
        _show_meme(meme)
        match = meme["match"]
        fills = f", XX = {' / '.join(match['fills'])}" if match["fills"] else ""
        print(f"      {skeletons.HOW[match['how']]} ({FOUND[match['how']]}): "
              f"{match['skeleton']}{fills}")


def _live(args):
    from . import bilibili, live
    try:
        until = live.end_time(args.until, args.hours)
        live.record(args.room, until, game=args.game.lower())
    except ValueError as error:
        sys.exit(str(error))
    except live.NeedBrotli as error:
        sys.exit(str(error))
    except (bilibili.Error, bilibili.Blocked, OSError, KeyError, TypeError) as error:
        sys.exit(f"Couldn't open the live room: {error!r}")


def _live_phrases(args):
    from . import live
    paths = []
    for path in args.recordings:
        if not os.path.exists(path):
            path = os.path.join(live.live_dir(), path if path.endswith(".jsonl")
                                else path + ".jsonl")
        if not os.path.exists(path):
            sys.exit(f"There's no recording {path}")
        paths.append(path)
    if args.all:
        paths = live.recordings()
    try:
        found, summary, compared = live.find(paths, args.slice, args.people)
    except ValueError as error:
        sys.exit(str(error))
    start = time.strftime("%Y-%m-%d %H:%M", time.localtime(compared["start"]))
    print(f"{', '.join(compared['recordings'])}: {compared['danmu']} danmu from "
          f"{compared['senders']} senders since {start}, in {compared['parts']} parts of "
          f"{args.slice} minutes (each counts as a video)")
    print(f"Compared with {compared['before']} lines read before it (replays, earlier "
          "recordings)")
    groups = (("new", "New: nobody sent these in what was read before"),
              ("rising", "Rising: sent before, but much more now"),
              ("first look", "First look (too little to compare with)"))
    keep = []  # what's listed, in the same order (new first), is what judge and compare get
    for status, title in groups:
        some = [c for c in found if c["status"] == status][:args.top]
        if some:
            print(f"\n{title}:")
            for c in some:
                _show_candidate(c)
            keep += some
    others = [c for c in found if c["status"] in ("steady", "older")][:args.known_top]
    if others:
        print(f"\nAlso sent a lot, but not new (the {len(others)} most sent):")
        for c in others:
            _show_candidate(c)
    keep += others
    surf.save(keep, summary, 0, live=compared)
    print(f"\nSaved {len(keep)} phrases with example lines to {surf.CANDIDATES_FILE}, as the "
          "candidates: py -m memelearner judge (or compare) works on them now; "
          "py -m memelearner learn --no-fetch lists the usual ones again.")


def _report(args):
    from . import review
    rows = review.rows()
    if not rows:
        print("Nothing to report: run py -m memelearner learn or live-phrases, and judge, "
              "first; or every phrase found is learned or turned down.")
        return
    try:
        report = review.Report(rows, args.model, args.port, review.about())
    except OSError as error:
        sys.exit(f"Couldn't open the report on port {args.port}: {error}")
    result = report.run(not args.no_browser)
    if result:
        print("\n".join(review.summary(result)))


def _uses(args):
    """The model writes the uses of the memes that need one, then the page opens."""
    from . import uses
    if not args.no_model:
        try:
            with judging.awake():  # a few seconds a meme: Windows mustn't sleep meanwhile
                result = uses.write(args.phrases or None, args.again, args.model)
        except ValueError as error:  # occasions.txt, or a phrase that isn't learned
            sys.exit(str(error))
        except ModelUnavailable as error:
            print(f"Couldn't ask a model: {error}.")
            if args.no_page:
                sys.exit(1)
            print("So the page shows the uses written before.")
        else:
            print(uses.summary(result))
    if args.no_page:
        return
    print()
    try:
        page = uses.UsesPage(args.port)
    except OSError as error:
        sys.exit(f"Couldn't open the page on port {args.port}: {error}")
    result = page.run(not args.no_browser)
    if result:
        print(f"Of {result['memes']} memes, {result['uses']} have a use, and you checked "
              f"{result['checked']}.")


def _surf_of(folder):
    """A cache folder's surf folder: the folder itself when it is one (it has judge.json)."""
    inner = os.path.join(folder, "surf")
    return inner if os.path.isdir(inner) and not os.path.isfile(
        os.path.join(folder, "judge.json")) else folder


def _exam(args):
    from . import exam
    folders = [surf.SURF_DIR] + [_surf_of(folder) for folder in args.folders]
    if args.action == "past":
        found = exam.review_past(folders)
        print(f"{found['pairs']} phrases you decided had a verdict: you added {found['add']} "
              f"and turned down {found['not']}. Adding what the model calls a meme and turning "
              f"down the rest decides {found['follows']} of them as you did "
              f"({exam._share(found['follows'], found['pairs'])}).")
        for group, counts in found["groups"].items():
            print(f"  {exam.GROUPS.get(group, 'not judged')}: Add {counts[exam.ADD]}, "
                  f"Not a meme {counts[exam.NOT]}")
        print(f"In full: {store.shown(os.path.join(exam.exam_dir(), 'past.md'))}")
    elif args.action == "compare":
        found = exam.review_compare()
        if not found["runs"]:
            print("No run yet: py -m memelearner exam run --model ... first.")
            return
        print(f"The exam's test part, on the {found['common']} phrases every run answered:")
        for run in found["runs"]:
            rules = f"{run['count']} rules ({run['rules']})" if run["count"] else "no rules"
            common = run["common"]
            print(f"  {run['model']}, {rules}: {common['same']} of {common['answers']} say what "
                  f"you decided ({exam._share(common['same'], common['answers'])}); on its own "
                  f"{run['test']['same']} of {run['test']['answers']}"
                  + (f", {run['seconds']} s a question" if run["seconds"] is not None else ""))
        print(f"In full: {store.shown(found['file'])}")
    elif args.action == "data":
        from . import skill
        try:  # as the judge asks now: with the rules you checked, if there are any
            mode = args.skill or ("checked" if skill.rules("checked") else "none")
            made = exam.write_lessons(mode)
        except (OSError, ValueError) as error:
            sys.exit(str(error))
        print(f"{made['lessons']} lessons from the exam's train part (Add {made['add']}, "
              f"Not a meme {made['not']}), asked "
              + (f"with {made['rules']} rules of the skill" if made["rules"] else "with no rules")
              + "; the reasons " + (f"of {made['run']} where it decided as you did"
                                    if made["run"] else "your own or a plain one")
              + f": {store.shown(made['file'])}")
    elif args.action == "build":
        made = exam.build(folders)
        test = sum(item["part"] == "test" for item in made["items"])
        print(f"The exam has {len(made['items'])} questions, {test} of them in its test part"
              + (f"; {len(made['missing'])} phrases you decided had no line left to ask about"
                 if made["missing"] else "") + f": {store.shown(exam.exam_file())}")
    else:
        from . import skill
        try:  # as the judge asks now, then with every rule of the skill, drafts too
            modes = [args.skill] if args.skill else \
                ["none"] + (["all"] if skill.rules("all") else [])
            if args.skill in ("checked", "all") and not skill.rules(args.skill):
                print("No rules to ask with: " + ("check them on the rules page first "
                      "(py -m memelearner skill)." if args.skill == "checked" else
                      "draft some first (py -m memelearner skill draft)."))
                return
        except (OSError, ValueError) as error:
            sys.exit(f"Couldn't read the skill's rules: {error}")
        for mode in modes:
            try:
                result = exam.run(args.model, args.limit, args.part, mode)
            except ValueError as error:
                sys.exit(str(error))
            except ModelUnavailable as error:
                sys.exit(f"Couldn't ask {args.model}: {error}.")
            rules = result["skill"]["rules"]
            print(f"\n{exam.SKILLS[mode] if rules else exam.SKILLS['none']}"
                  + (f"（{rules} 条）" if rules else "") + ":")
            if result["stopped"]:
                print(f"Stopped after {len(result['answers'])} of {result['asked']} questions "
                      f"({result['stopped']}): the scores are of those.")
            for part in ("all", "test", "train"):
                counted = result["score"][part]
                if counted["answers"]:
                    print(f"{part}: {counted['same']} of {counted['answers']} answers say what "
                          f"you decided ({exam._share(counted['same'], counted['answers'])})")
            print("In full: " + ", ".join(store.shown(path) for path in result["files"]))
            if result["stopped"]:
                break


def _sure(args):
    """The bot learns from your decisions which rows it may decide by itself, and says how
    far that goes (sure.py)."""
    from . import sure
    folders = [surf.SURF_DIR] + [_surf_of(folder) for folder in args.folders]
    try:
        model = sure.build(folders)
        checks = sure.spot_checks()
    except (OSError, ValueError) as error:  # memes.json, a verdict file or the log unreadable
        sys.exit(f"Couldn't learn from your decisions: {error}")
    print("\n".join(sure.described(model, checks)))
    print(f"Kept in {store.shown(sure.sure_file())}: the report goes by it, and learns again "
          "at each 完成.")


def _skill(args):
    """The rules page, a model drafting rules, or the rules as the judge is given them."""
    from . import skill
    try:
        if args.action == "show":
            checked, everything = skill.rules("checked"), skill.rules("all")
            print(skill.block(checked) or "The judge goes by no rules yet.")
            drafts = len(everything) - len(checked)
            if drafts:
                print(f"\n{drafts} draft(s) not checked yet: py -m memelearner skill")
            return
        if args.action == "draft":
            try:
                with judging.awake():
                    added = skill.draft(args.model)
            except ModelUnavailable as error:
                sys.exit(f"Couldn't ask {args.model}: {error}.")
            print(f"{args.model} drafted {len(added)} new rule(s):" if added else
                  f"{args.model} drafted no new rule.")
            for rule in added:
                print(f"- {rule['rule']}")
            if added:
                print("Check them on the page: py -m memelearner skill")
            return
        rows = skill.rows()
    except (OSError, ValueError) as error:  # skill.json or memes.json can't be read or written
        sys.exit(f"Couldn't read or write the rules: {error}")
    try:
        page = skill.SkillPage(rows, args.port)
    except OSError as error:
        sys.exit(f"Couldn't open the page on port {args.port}: {error}")
    result = page.run(not args.no_browser)
    if result:
        print(skill.summary(result))


def _regroup(args):
    """What the bot proposes for the old memes (a model asked first), then the page."""
    from . import regroup
    try:
        found = regroup.propose()
    except (OSError, ValueError) as error:  # memes.json can't be read
        sys.exit(f"Couldn't read the memes: {error}")
    about = "这次没问模型：提议是 bot 按理由猜的，日常词没问。"
    if not args.no_model:
        try:
            with judging.awake():  # a few seconds a question: Windows mustn't sleep meanwhile
                asked = regroup.ask(found, args.model)
        except ModelUnavailable as error:
            print(f"Couldn't ask a model: {error}. The page shows the bot's own proposals.")
        else:
            print(regroup.asked(asked))
            about = ""
    rows = regroup.rows(found)
    if about and any(row["by"] for row in rows):
        about = "这次没问模型：有模型名字的提议是它以前给的，别的是 bot 按理由猜的。"
    if args.json:
        _print_json(rows)
        return
    if not any(row["choices"] for row in rows):
        print("Nothing to propose: the memes are as they should be, as far as the bot can tell.")
        return
    print()
    try:
        page = regroup.RegroupPage(rows, args.port, about)
    except OSError as error:
        sys.exit(f"Couldn't open the page on port {args.port}: {error}")
    result = page.run(not args.no_browser)
    if result:
        print(regroup.summary(result))


def _say(args):
    """A few lines with the memes that fit what's going on; with nothing said about, the page
    to say and rate them."""
    from . import saying
    if not args.situation:
        try:
            page = saying.SayPage(args.port, args.model)
        except OSError as error:
            sys.exit(f"Couldn't open the page on port {args.port}: {error}")
        result = page.run(not args.no_browser)
        if result:
            print(f"It said {result['lines']} lines in {result['said']} moments; you rated "
                  f"{result['funny']} funny and {result['wrong']} wrong (kept in "
                  f"{saying.SAID_FILE}).")
        return
    try:
        result = saying.say(" ".join(args.situation), args.count, args.game, args.model)
    except ValueError as error:  # nothing said, occasions.txt, a count that can't be
        sys.exit(str(error))
    except ModelUnavailable as error:
        print(f"Couldn't ask a model: {error}.")
        sys.exit(1)
    if args.json:
        _print_json(result)
    else:
        print(saying.show(result))


def _live_say(args):
    """Listen to a live room and say lines that fit what is going on, until Ctrl+C."""
    from . import bilibili, live
    try:
        until = live.end_time(args.until, args.hours)
        livesay.run(args.room, args.count, args.every, args.port, args.model, args.game, until)
    except ValueError as error:  # the room, the time, the count, occasions.txt, said.json
        sys.exit(str(error))
    except live.NeedBrotli as error:
        sys.exit(str(error))
    except (bilibili.Error, bilibili.Blocked, KeyError, TypeError) as error:
        sys.exit(f"Couldn't open the live room: {error!r}")
    except OSError as error:
        sys.exit(f"Couldn't listen on port {args.port} ({error}): is it saying lines in another "
                 "window already? Close that one, or give another --port")


def _live_report(args):
    """live-phrases, judge and explain, then the report: a live recording in one command."""
    _live_phrases(args)
    print()
    if not _judge(None, args.model, hint=False):
        sys.exit("The phrases are saved: judge them later with py -m memelearner judge, then "
                 "open the report with py -m memelearner report")
    if not args.no_explain:
        print()
        if not _explain(None, model=args.model, top=args.explain_top,
                        hearing=not args.no_audio):
            print("So the report shows what the judge said before that.")
    print()
    _report(args)


def _sources(args):
    """Ask every search engine and wiki about some phrases (web.check()), and with --explain
    look them up as explain does, first: the search engines' patience goes to explain (Baidu
    wanted a captcha after 11 phrases on 2026-11-23, and explain then got nothing from it).
    Write what each found to a folder (sources.md for people, sources.json, links.json: the
    Bilibili videos found for each), beside what memes.json says the learned ones mean."""
    phrases = list(args.phrases)
    if args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            phrases += [line.strip() for line in f if line.strip() and not line.startswith("#")]
    phrases = [p for p in dict.fromkeys(store.normal(p) for p in phrases) if p]
    if not phrases:
        sys.exit("Give some phrases, or --file with one a line")
    folder = args.out or os.path.join(surf.SURF_DIR, "sources")
    os.makedirs(folder, exist_ok=True)
    looked = {}
    if args.explain:
        web.raw = os.path.join(folder, "raw") if args.raw else None
        try:
            with judging.awake():
                explainers.explain(phrases, None, None, args.model, args.videos, len(phrases),
                                   again=True, hearing=not args.no_audio, judge=False)
        except ModelUnavailable as error:
            print(f"Couldn't ask the model: {error}. What was read so far is kept.")
        finally:
            web.raw = None
        entries = explainers.load()["phrases"]
        looked = {phrase: next((e for k, e in entries.items() if k.split(":", 1)[1] == phrase), {})
                  for phrase in phrases}
        print()
    print(f"Asking {len(web.ENGINES)} search engines and {len(web.SITES)} wikis about "
          f"{len(phrases)} phrases (read only, a few seconds between two requests to the same "
          f"site) ...")
    checked = web.check(phrases, folder=folder if args.raw else None)
    memes_now = store.load()["memes"]
    links = {}
    for phrase in phrases:
        for answer in checked["phrases"][phrase].values():
            for video in answer.get("videos") or []:
                links.setdefault(phrase, []).append(
                    f"https://www.bilibili.com/video/{video['bvid']}")
        for video in (looked.get(phrase) or {}).get("videos") or []:
            links.setdefault(phrase, []).append(f"https://www.bilibili.com/video/{video['bvid']}")
        if phrase in links:
            links[phrase] = list(dict.fromkeys(links[phrase]))
    report = {"made": time.strftime("%Y-%m-%d %H:%M"), "phrases": phrases,
              "places": checked["places"], "checked": checked["phrases"], "explained": looked,
              "learned": {p: memes_now[p].get("meaning", "") for p in phrases if p in memes_now}}
    for name, value in (("sources.json", report), ("links.json", links)):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
    with open(os.path.join(folder, "sources.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(_sources_text(report)) + "\n")
    told = [p for p in phrases if explainers.told(looked.get(p) or {})]
    print()
    if args.explain:
        print(f"{len(told)} of {len(phrases)} phrases are explained by a video or a web page.")
    print(f"What each place found is in {os.path.join(folder, 'sources.md')}")


def _sources_text(report):
    """sources.md: for each phrase, what memes.json says, what each place found, what the
    videos and web pages explain read said, and the ones it skipped (not about games), each
    with its link."""
    lines = [f"# Where explanations come from ({report['made']})", ""]
    for place, counted in report["places"].items():
        lines.append(f"- {place}: answered {counted['answered']} of {counted['asked']}, found "
                     f"something for {counted['found']}" +
                     (f"; refused: {counted['refused']}" if counted["refused"] else ""))
    for phrase in report["phrases"]:
        lines += ["", f"## {phrase}", ""]
        if phrase in report["learned"]:
            lines.append(f"memes.json: {report['learned'][phrase]}")
            lines.append("")
        for place, answer in report["checked"][phrase].items():
            if not answer.get("ok"):
                lines.append(f"- {place}: {answer.get('error', '')}")
            elif "entry" in answer:
                entry = answer["entry"]
                lines.append(f"- {place}: " + (f"[{entry['title']}]({entry['url']}) "
                                               f"{' '.join(entry['text'].split())[:150]}"
                                               if entry else "no entry"))
            else:
                lines.append(f"- {place}: {len(answer['results'])} results, "
                             f"{len(answer['videos'])} Bilibili videos, "
                             f"{len(answer['pages'])} other pages that name it")
                for video in answer["videos"][:3]:
                    lines.append(f"  - video [{video['title']}]"
                                 f"(https://www.bilibili.com/video/{video['bvid']})")
                for page in answer["pages"][:3]:
                    lines.append(f"  - page [{page['title']}]({page['url']}): {page['snippet'][:80]}")
        entry = report["explained"].get(phrase)
        if entry is None:
            continue
        said = explainers._summaries(entry)
        skipped = entry.get("dropped") or []
        lines.append("")
        lines.append("Looked up as explain does: " + ("" if said or skipped else "nothing found"))
        for summary in said:
            where = (f"page {summary.get('site', '')} [{summary.get('title', '')}]"
                     f"({summary.get('url', '')})" if summary.get("kind") == "page" else
                     f"video [{summary.get('title', '')}]({summary.get('url', '')})" +
                     _found(summary))
            lines.append(f"- {where}: " + (
                summary["meaning"] + (f" (出自 {summary['origin']})" if summary.get("origin")
                                      else "") +
                (f" 「{summary['quote']}」" if summary.get("quote") else "")
                if summary.get("about") else "doesn't explain it"))
        for dropped in skipped:
            lines.append(f"- skipped [{dropped.get('title', '')}]({dropped.get('url', '')})"
                         f"{_found(dropped)}: {dropped.get('why', '')}")
    return lines


def _found(item):
    """How explain found a video, for sources.md: " (via Bilibili's search)"; "" when it
    didn't say (a page, or a video read before 2026-11-23)."""
    how = explainers.FOUND.get(item.get("found") or "")
    return f" (via {how})" if how else ""


def _auto(args):
    """auto start, extend, stop, status, report, daily or live (auto.py)."""
    logging = not os.environ.get("MEMELEARNER_LOG")  # else main() logs there already
    log = lambda: _log_to(auto.log_file(), ["auto", args.action]) if logging else None
    try:
        if args.action == "start":
            if not auto.start(args.at, auto.DAYS if args.days is None else args.days,
                              args.every or auto.EVERY, args.rooms or list(auto.ROOMS),
                              args.games or list(auto.GAMES), args.hours, bool(args.pull)):
                sys.exit(1)
        elif args.action == "extend":
            if args.days is None:
                sys.exit("auto extend wants --days N: how many days from when it started")
            if not auto.extend(args.days, args.every):
                sys.exit(1)
        elif args.action == "stop":
            auto.stop()
        elif args.action == "status":
            auto.status(args.lines)
        elif args.action == "report":
            auto.report(args.model, args.port, not args.no_browser)
        elif args.action == "daily":
            log()
            auto.daily(args.model, args.pull)
        else:
            auto.watch(args.model, log, args.rooms)
    except ValueError as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(f"Couldn't open the report on port {args.port}: {error}"
                 if args.action == "report" else str(error))


def _recording_options(command):
    """The options of live-phrases, which live-report has too."""
    command.add_argument("recordings", nargs="*", metavar="RECORDING",
                         help="recordings (files in surf/live/, like 6-20261103-1905); by "
                         "default the last day's (all of it, when the recorder was restarted)")
    command.add_argument("--all", action="store_true", help="every recording together")
    command.add_argument("--slice", type=int, default=60, metavar="MINUTES",
                         help="minutes of a recording that count as one video (default "
                         "%(default)s): a phrase must be sent in two")
    command.add_argument("--people", type=int, default=5, metavar="N",
                         help="different people who must send a phrase on its own (default "
                         "%(default)s)")
    command.add_argument("--top", type=int, default=40, metavar="N",
                         help="new phrases listed (default %(default)s)")
    command.add_argument("--known-top", type=int, default=10, metavar="N",
                         help="phrases listed that aren't new (default %(default)s)")


def _report_options(command, model_help):
    command.add_argument("--model", default=judging.MODEL, help=model_help)
    command.add_argument("--port", type=int, default=0, metavar="N",
                         help="the port the page is served on, on this computer only "
                         "(default: a free one)")
    command.add_argument("--no-browser", action="store_true",
                         help="don't open the browser: open the link it prints yourself")


def parser():
    commands = argparse.ArgumentParser(
        prog="memelearner", description="The meme bot: finds the newest gaming memes on "
        "Bilibili, and gives other programs the memes it learned.")
    sub = commands.add_subparsers(dest="command", required=True, metavar="COMMAND")

    learn = sub.add_parser("learn", help="read Bilibili, then list the phrases people send on "
                           "their own")
    learn.add_argument("--games", nargs="+", metavar="GAME",
                       help="only these games (cs2, lol, valorant, dota2); all by default")
    learn.add_argument("--videos", type=int, default=surf.VIDEOS_PER_GAME, metavar="N",
                       help="videos read per game (default %(default)s)")
    learn.add_argument("--days", type=int, default=surf.DAYS, metavar="N",
                       help='"new" means the last N days (default %(default)s)')
    learn.add_argument("--people", type=int, default=surf.MIN_PEOPLE, metavar="N",
                       help="different people who must send a phrase on its own (default "
                       "%(default)s)")
    learn.add_argument("--no-fetch", action="store_true",
                       help="don't visit Bilibili; find phrases again in what was read")
    learn.add_argument("--known", nargs="+", action="extend", default=[], metavar="PATH",
                       help="files or folders whose phrases aren't news, like another app's "
                       "word tables (.json or .txt; also MEMELEARNER_KNOWN)")
    learn.add_argument("--judge", action="store_true",
                       help="then have the model judge what was found (see judge)")
    learn.add_argument("--explain", action="store_true",
                       help="then judge, read videos that explain the memes found, and judge "
                       "those again (see explain)")
    learn.set_defaults(run=_learn)

    judge = sub.add_parser("judge", help="have a model tell memes from names, game words and "
                           "everyday words, and explain them")
    judge.add_argument("--games", nargs="+", metavar="GAME", help="only these games' phrases")
    judge.add_argument("--model", default=judging.MODEL,
                       help="an online model like deepseek/deepseek-v4-pro, or an Ollama "
                       "model on this computer like qwen3:14b (default %(default)s; also "
                       f"MEMELEARNER_MODEL). When an online model can't be reached, "
                       f"{judging.LOCAL_MODEL} judges instead")
    judge.add_argument("--again", action="store_true", help="judge again what was judged before")
    judge.set_defaults(run=_judge_command)

    explain = sub.add_parser("explain", help="find and read videos that explain the memes the "
                             "judge found (阿一古是什么梗), sum them up, and judge those again")
    explain.add_argument("phrases", nargs="*", metavar="PHRASE",
                         help="only these phrases (default: the memes the judge found, the "
                         "ones whose meaning is least sure first)")
    explain.add_argument("--video", action="append", default=[], metavar="LINK",
                         help="a video that explains the one phrase given, read instead of "
                         "looking for one (can be given more than once)")
    explain.add_argument("--games", nargs="+", metavar="GAME", help="only these games' phrases")
    explain.add_argument("--top", type=int, default=explainers.TOP, metavar="N",
                         help="phrases looked up in one run (default %(default)s)")
    explain.add_argument("--videos", type=int, default=explainers.VIDEOS, metavar="N",
                         help="videos read for each phrase (default %(default)s)")
    explain.add_argument("--model", default=judging.MODEL,
                         help="the model that sums the videos up and judges, as for judge "
                         "(default %(default)s; also MEMELEARNER_MODEL). When an online model "
                         f"can't be reached, {judging.LOCAL_MODEL} does instead")
    explain.add_argument("--again", action="store_true",
                         help="also phrases looked up before, and sum their videos up again")
    explain.add_argument("--no-audio", action="store_true",
                         help="don't hear the videos, even with Whisper installed")
    explain.add_argument("--no-judge", action="store_true",
                         help="don't judge the phrases again afterwards")
    explain.set_defaults(run=_explain_command)

    side = sub.add_parser("compare", help="judge the same phrases with several models, side by "
                          "side, to pick one (the verdicts judge keeps don't change)")
    side.add_argument("models", nargs="+", metavar="MODEL",
                      help="Ollama models (qwen3:14b) or online ones (deepseek/deepseek-flash)")
    side.add_argument("--games", nargs="+", metavar="GAME", help="only these games' phrases")
    side.add_argument("--top", type=int, metavar="N", help="only each game's N best phrases")
    side.add_argument("--add", action="store_true", help="keep the last comparison of the same "
                      "phrases: add these models to it, and let a model in it that stopped carry "
                      "on where it stopped")
    side.set_defaults(run=_compare)

    show = sub.add_parser("candidates", help="the phrases the last run found, to look through")
    show.add_argument("--game", help="only this game's")
    show.add_argument("--json", action="store_true", help="print JSON")
    show.set_defaults(run=_candidates)

    unsure = sub.add_parser("watching", help="the phrases the model wasn't sure of yet")
    unsure.add_argument("--game", help="only this game's")
    unsure.add_argument("--json", action="store_true", help="print JSON")
    unsure.set_defaults(run=_watching)

    yes = sub.add_parser("accept", help="learn a phrase as a meme")
    yes.add_argument("phrase")
    yes.add_argument("--meaning", default="",
                     help="what it means, in Chinese (default: the judge's, if it found one)")
    yes.add_argument("--english", default="", help="an English gloss (default: the judge's)")
    yes.add_argument("--game", help="a game it belongs to, besides the ones it was seen in")
    yes.add_argument("--note", default="",
                     help="your own note on it (what to add, or 和X是同一个梗): the model merges it "
                     "with the meaning into one whole meaning, in which your note wins, and "
                     "keeps it as you wrote it")
    yes.add_argument("--model", default=judging.MODEL,
                     help="the model that merges a --note (default %(default)s; also "
                     f"MEMELEARNER_MODEL). When an online model can't be reached, "
                     f"{judging.LOCAL_MODEL} does instead")
    yes.set_defaults(run=_accept)

    no = sub.add_parser("reject", help="turn a phrase down, so it isn't listed again")
    no.add_argument("phrase")
    no.add_argument("--reason", default="", help="why, like 'a player name'")
    no.set_defaults(run=_reject)

    undo = sub.add_parser("forget", help="undo accept or reject")
    undo.add_argument("phrase")
    undo.set_defaults(run=_forget)

    learned = sub.add_parser("memes", help="the memes learned so far")
    learned.add_argument("--game", help="only this game's")
    learned.add_argument("--json", action="store_true", help="print JSON")
    learned.set_defaults(run=_memes)

    one = sub.add_parser("lookup", help="one learned meme (exits with 1 when there's none)")
    one.add_argument("phrase")
    one.add_argument("--json", action="store_true", help="print JSON (null when there's none)")
    one.set_defaults(run=_lookup)

    watch = sub.add_parser("live", help="record a live room's danmu as a visitor (no login, "
                           "sends nothing), to find phrases in later")
    watch.add_argument("room", help="the room's link or number, like "
                       "https://live.bilibili.com/6")
    watch.add_argument("--until", metavar="HH:MM",
                       help="stop at this time on this computer's clock, like 22:55")
    watch.add_argument("--hours", type=float, metavar="N", help="stop after N hours")
    watch.add_argument("--game", default="lol",
                       help="the game the room shows, for finding phrases (default lol)")
    watch.set_defaults(run=_live)

    heard = sub.add_parser("live-phrases", help="the phrases people send on their own in a "
                           "recording, and which are new next to what was read before")
    _recording_options(heard)
    heard.set_defaults(run=_live_phrases)

    page = sub.add_parser("report", help="the last run's phrases and the judge's answers as a "
                          "page in your browser: mark them, decide, and 完成 learns them")
    _report_options(page, "the model that merges your My meaning with the judge's meaning "
                    f"(default %(default)s; {judging.LOCAL_MODEL} when it can't be reached)")
    page.set_defaults(run=_report)

    whole = sub.add_parser("live-report", help="live-phrases, judge and explain for the last "
                           "live recording, then open the report")
    _recording_options(whole)
    _report_options(whole, "the model that judges, sums up the videos and merges your notes "
                    f"(default %(default)s; {judging.LOCAL_MODEL} when it can't be reached)")
    whole.add_argument("--no-explain", action="store_true",
                       help="don't look for videos that explain the memes (that reads Bilibili "
                       "for some minutes)")
    whole.add_argument("--explain-top", type=int, default=explainers.TOP, metavar="N",
                       help="memes whose explaining videos are read (default %(default)s)")
    whole.add_argument("--no-audio", action="store_true",
                       help="don't hear the videos, even with Whisper installed")
    whole.set_defaults(run=_live_report)

    said = sub.add_parser("uses", help="a model writes when and how each learned meme is "
                          "said, then a page opens to look through them")
    said.add_argument("phrases", nargs="*", metavar="PHRASE",
                      help="only these memes, written again (default: every meme that needs "
                      "a use)")
    said.add_argument("--again", action="store_true",
                      help="write again every use the model wrote (the ones you checked stay)")
    said.add_argument("--no-model", action="store_true",
                      help="ask no model: only open the page")
    said.add_argument("--no-page", action="store_true",
                      help="only write the uses: don't open the page")
    _report_options(said, "the model that writes the uses (default %(default)s; "
                    f"{judging.LOCAL_MODEL} when it can't be reached)")
    said.set_defaults(run=_uses)

    together = sub.add_parser("regroup", help="put the old memes together by their skeletons: "
                              "the bot proposes which are one meme, branches, too wide or "
                              "everyday words, and a page opens to choose")
    together.add_argument("--no-model", action="store_true",
                          help="ask no model: the page shows the bot's own proposals")
    together.add_argument("--json", action="store_true",
                          help="print the proposals as JSON instead of opening the page")
    _report_options(together, "the model that proposes how the memes go together (default "
                    f"%(default)s; {judging.LOCAL_MODEL} when it can't be reached)")
    together.set_defaults(run=_regroup)

    speak = sub.add_parser("say", help="a few danmu lines with the learned memes that fit what "
                           "is going on in a match; without it, the page to say and rate them")
    speak.add_argument("situation", nargs="*", metavar="WHAT",
                       help="what is going on in the match, in a sentence (no quotes needed); "
                       "leave it out to open the page")
    speak.add_argument("-n", "--count", type=int, default=5, metavar="N",
                       help="lines to say, at most (default %(default)s)")
    speak.add_argument("--game", choices=sorted(judging.GAMES),
                       help="the game it is in (default: the model tells from what you wrote)")
    speak.add_argument("--json", action="store_true",
                       help="print what it said as JSON for another program (UTF-8)")
    _report_options(speak, "the model that judges what's going on and writes the lines "
                    f"(default %(default)s; {judging.LOCAL_MODEL} when it can't be reached)")
    speak.set_defaults(run=_say)

    chime = sub.add_parser("live-say", help="listen to a live room and say a few lines that "
                           "fit what is going on every so often, for the translator's overlay "
                           "to show (only reads: sends nothing)")
    chime.add_argument("room", help="the room's link or number, like "
                       "https://live.bilibili.com/6")
    chime.add_argument("-n", "--count", type=int, default=livesay.COUNT, metavar="N",
                       help="lines to say each time, at most (default %(default)s)")
    chime.add_argument("--every", type=float, default=livesay.EVERY, metavar="S",
                       help="seconds between two looks at the danmu (default %(default)s)")
    chime.add_argument("--port", type=int, default=livesay.PORT, metavar="N",
                       help="where the overlay asks for the lines, on this computer only "
                       "(default %(default)s)")
    chime.add_argument("--game", choices=sorted(judging.GAMES),
                       help="the game the room shows (default: the model tells from the danmu)")
    chime.add_argument("--until", metavar="HH:MM",
                       help="stop at this time on this computer's clock, like 22:55")
    chime.add_argument("--hours", type=float, metavar="N", help="stop after N hours")
    chime.add_argument("--model", default=judging.MODEL,
                       help="the model that tells what is going on and writes the lines "
                       f"(default %(default)s; {judging.LOCAL_MODEL} when it can't be reached)")
    chime.set_defaults(run=_live_say)

    look = sub.add_parser("sources", help="ask every search engine and wiki about some "
                          "phrases, to see which ones explain memes from this computer")
    look.add_argument("phrases", nargs="*", metavar="PHRASE")
    look.add_argument("--file", metavar="PATH", help="more phrases, one a line (UTF-8)")
    look.add_argument("--out", metavar="FOLDER",
                      help="where to write what was found (default: sources in the cache)")
    look.add_argument("--raw", action="store_true",
                      help="also keep every page as it came, in the folder's raw/")
    look.add_argument("--explain", action="store_true",
                      help="also look them up as explain does (videos, then web pages), "
                      "before asking every place, and sum up what they say with the model")
    look.add_argument("--videos", type=int, default=explainers.VIDEOS, metavar="N",
                      help="videos read for each phrase with --explain (default %(default)s)")
    look.add_argument("--model", default=judging.MODEL,
                      help=f"the model that sums up (default %(default)s; "
                      f"{judging.LOCAL_MODEL} when it can't be reached)")
    look.add_argument("--no-audio", action="store_true", help="don't hear videos (--explain)")
    look.set_defaults(run=_sources)

    by_itself = sub.add_parser(
        "auto", help="run by itself for days with Windows Task Scheduler: start, extend (a "
        "later end), stop, status, report (what the runs found), or one daily or live run "
        "(what the tasks run)")
    by_itself.add_argument("action", choices=("start", "extend", "stop", "status", "report",
                                              "daily", "live"))
    by_itself.add_argument("--at", default=auto.AT, metavar="HH:MM",
                           help="start: when the daily run starts (default %(default)s; the "
                           "first one starts at once)")
    by_itself.add_argument("--days", type=int, metavar="N",
                           help=f"start: days to run, then the tasks stop (default {auto.DAYS}); "
                           "extend: days from when it started")
    by_itself.add_argument("--games", nargs="+", metavar="GAME",
                           help="start: whose videos the daily run reads (default: "
                           f"{' '.join(auto.GAMES)})")
    by_itself.add_argument("--rooms", nargs="+", metavar="ROOM[:GAME]",
                           help="start: the live rooms watched, each by a task of its own: a "
                           "room's number or link, :valorant after it for a Valorant room "
                           f"(default: {' '.join(auto.ROOMS)}); live: the rooms to look at "
                           "(default: start's)")
    by_itself.add_argument("--every", type=int, metavar="MINUTES",
                           help="start, extend: minutes between two looks at the live rooms "
                           f"(default {auto.EVERY}; extend: as it was)")
    by_itself.add_argument("--hours", type=int, default=auto.LIVE_HOURS, metavar="N",
                           help="start: a recording stops after this many hours, if the room is "
                           "still live (default %(default)s)")
    pulling = by_itself.add_mutually_exclusive_group()
    pulling.add_argument("--pull", action="store_true", default=None,
                         help="start, daily: pull the newest code of this folder's branch "
                         "before each daily run (git pull --ff-only)")
    pulling.add_argument("--no-pull", dest="pull", action="store_false",
                         help="daily: don't pull, even if start was given --pull")
    by_itself.add_argument("--lines", type=int, default=auto.TAIL, metavar="N",
                           help="status: lines of the log shown (default %(default)s)")
    _report_options(by_itself, "the model that judges and sums up (daily, live), or merges your "
                    f"notes (report) (default %(default)s; {judging.LOCAL_MODEL} when it can't "
                    "be reached)")
    by_itself.set_defaults(run=_auto)

    tested = sub.add_parser("exam", help="how often the model's answer would have been your "
                            "decision: past (what the judge said when you decided; no model "
                            "is asked), build (the exam's questions), run (ask a model them), "
                            "compare (the runs side by side, on the exam's test part) or data "
                            "(the train part as lessons for a model of your own)")
    tested.add_argument("action", nargs="?", choices=("past", "build", "run", "compare", "data"),
                        default="past", help="past (the default), build, run, compare or data")
    tested.add_argument("--from", dest="folders", action="append", default=[], metavar="DIR",
                        help="another cache folder (or its surf folder) to take verdicts from "
                        "too, such as a test copy; give it again for more")
    tested.add_argument("--model", default=judging.MODEL,
                        help="the model run asks (default %(default)s)")
    tested.add_argument("--limit", type=int, metavar="N", help="run: only the first N questions")
    tested.add_argument("--part", choices=("test", "train"),
                        help="run: only the exam's test part, or the other phrases")
    tested.add_argument("--skill", choices=("none", "checked", "all"),
                        help="run: ask with no rules of the skill, the ones you checked, or "
                        "all of them, drafts too (default: with none, then with all); data: "
                        "the rules the lessons ask with (default: the ones you checked)")
    tested.set_defaults(run=_exam)

    deciding = sub.add_parser("sure", help="learn from your decisions which rows the bot "
                              "may decide by itself in the report, and say how many and how "
                              "well (it learns again at each 完成)")
    deciding.add_argument("--from", dest="folders", action="append", default=[], metavar="DIR",
                          help="another cache folder (or its surf folder) to take verdicts "
                          "from too, such as a test copy; give it again for more")
    deciding.set_defaults(run=_sure)

    rules = sub.add_parser("skill", help="the rules the judge goes by, drafted from your "
                           "decisions: the page to check them (the default), draft (a model "
                           "drafts more) or show (the rules as the judge is given them)")
    rules.add_argument("action", nargs="?", choices=("page", "draft", "show"), default="page",
                       help="page (the default), draft or show")
    _report_options(rules, "draft: the model that drafts the rules (default %(default)s)")
    rules.set_defaults(run=_skill)

    scan = sub.add_parser("find", help="the learned memes in a text")
    scan.add_argument("text")
    scan.add_argument("--unsure", action="store_true",
                      help="also an everyday word that is a meme, in a longer line, and a "
                           "template filled with what it doesn't take: they may be the meme")
    scan.add_argument("--json", action="store_true", help="print JSON")
    scan.set_defaults(run=_find)
    return commands


class _Log:
    """What a command prints, to the screen (when there is one) and to a file too."""

    encoding = "utf-8"

    def __init__(self, stream, file):
        self.stream, self.file = stream, file

    def write(self, text):
        if self.stream is not None:
            try:
                self.stream.write(text)
            except (OSError, ValueError):
                pass  # the window was closed
        self.file.write(text)
        self.file.flush()
        return len(text)

    def flush(self):
        for stream in (self.stream, self.file):
            try:
                stream and stream.flush()
            except (OSError, ValueError):
                pass

    def isatty(self):
        return False


def _log_to(path, argv):
    """Have what this command prints go to the file path too (MEMELEARNER_LOG)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    file = open(path, "a", encoding="utf-8")
    file.write(f"\n== {time.strftime('%Y-%m-%d %H:%M:%S')}  py -m memelearner "
               f"{' '.join(sys.argv[1:] if argv is None else argv)}\n")
    sys.stdout, sys.stderr = _Log(sys.stdout, file), _Log(sys.stderr, file)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Chinese in the Windows console and in --json
    if os.environ.get("MEMELEARNER_LOG"):
        _log_to(os.environ["MEMELEARNER_LOG"], argv)
    args = parser().parse_args(argv)
    try:
        args.run(args)
    except nicknames.TableError as error:  # a line of data/nicknames.txt it can't read
        sys.exit(str(error))
