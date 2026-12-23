"""How sure the bot is that it would decide a phrase as you would, so it decides the sure
ones by itself and leaves you the rest (docs/DESIGN.md, section 3.14).

    py -m memelearner sure             learn from your decisions how sure it can be, and say
                                       how many phrases it would decide and how well
    py -m memelearner sure --from DIR  ... with the verdicts in other cache folders too

It learns from your decisions (Add, Not a meme) what the judge's verdicts on them were: a
small logistic regression on what a verdict says (facts(), features()), from the verdicts in
the cache folders and the decision log, as the exam pairs them (exam.verdicts(), the log's
own answers first). It also reads the words the judge gave as its reason and the meaning it
wrote: which pieces of them come with your Adds (调侃, 意味) and which with what you turn down
(普通, 字面) says more than its verdict does (leanings(), learn()).

How far it may go it finds on your decisions too, each one scored by what the others teach
(checked()), and in each game apart, since the judge knows some games better than others:
what it called everyday words was hardly ever a meme for you in LoL, and more often than not
in the Valorant comments of 2026-12-22. There (thresholds()) it adds a phrase when its
chance of being an Add is high or more and its meaning was tested or explained
(review._group() 0 or 1), turns one down when the chance is low or less, and asks you about
the rest; each as far as it decides at least TARGET of the game's phrases there as you did
(counted with one right and one wrong more, so a few lucky ones aren't enough), with
MIN_CHECKED of them or more. So in a game you have decided little in yet, it asks about
everything. Templates, copypasta and phrases not judged yet always go to you.

The report (review.py) shows the phrases it decides apart, folded, each with what it
decided: you can change any; 完成 learns the others as it decided, marked as its own in
memes.json ("by": "bot", or for new ways of writing a meme you learned, its
"bot_variants": store.bot_phrases()), and the decision log keeps them with "by": "bot".
Its own decisions are never learned from (exam.decision_of() and the skill leave them out).

Spot checks: of the phrases it would decide, a random SPOT_SHARE go to you like any other
(you don't see what it would decide), and the decision log keeps what it would have
decided with yours ("bot"). When its last RECENT spot checks have MIN_SPOT or more and
fewer than TARGET of them were right, it decides nothing by itself: every phrase it would
decide goes to you as a spot check, until they are right often enough again
(spot_checks()).

Everything it learned is kept in surf/sure.json: build() writes it, the report reads it,
and 完成 has it learn again with your new decisions.
"""

import collections
import hashlib
import math
import os
import time

from . import decisions, judging, store, surf

VERSION = 3  # sure.json's format
TARGET = 0.93  # the share of its decisions that must be yours (Hao's choice after the exam
#                 of 2026-12-19: at 0.95 it turned phrases down but added none by itself)
MIN_CHECKED = 20  # phrases of a game in a part it decides, for it to decide that part at all
FOLDS = 10  # parts your decisions are in, each scored by what the others teach (checked())
SPOT_SHARE = 0.10  # of the phrases it would decide, the share that go to you to check it
RECENT = 40  # spot checks counted for whether it may decide
MIN_SPOT = 10  # ... at least this many, before it stops for being wrong
SEEN = 3  # phrases whose verdicts a piece of the judge's words must be in, to go by it
LEAN = 4.0  # how far the judge's words usually lean (leaning()): brings that to about 1
RIDGE = 1.0  # how much the weights are held back (they are learned from a few hundred)
STEPS = 25  # Newton steps at most
ADD, NOT = "Add", "Not a meme"
BOT_REASON = "not a meme (decided by the bot, report {})"
KINDS = judging.KINDS
NAMES = (["bias"] + [f"group {n}" for n in range(5)] + [f"kind {k}" for k in KINDS[:4]] +
         ["guess", "meaning", "explained", "plain share", "everyday words", "people",
          "a learned meme's variant", "learned like it", "turned down like it",
          "the judge's words", "shape"])


def sure_file():
    return os.path.join(surf.SURF_DIR, "sure.json")


# -- what a verdict says ----------------------------------------------------------------------

def facts(said, people=0, told=(), learned=False, asked=None, shape=""):
    """What the bot goes by about a phrase, the same from a verdict, a log record and a row
    of the report: {"group", "kind", "guess", "meaning", "explained", "plain_share",
    "wordlike", "people", "learned": a new variant of a learned meme, "like": learned memes
    like it the judge was shown, "turned": phrases turned down like it, "shape", "words": the
    reason the judge gave and the meaning it wrote}."""
    from . import review  # here: review.py marks its rows through this module
    asked = asked if isinstance(asked, dict) else {}
    like = said.get("learned") if isinstance(said.get("learned"), list) else asked.get("learned")
    turned = said.get("turned_down") if isinstance(said.get("turned_down"), list) else \
        asked.get("turned_down")
    return {"group": review._group(said), "kind": said.get("kind") or "",
            "guess": bool(said.get("guess")), "meaning": bool(said.get("meaning")),
            "explained": any(how in ("video", "page", "explanation") for how in told or ()),
            "plain_share": said.get("plain_share") or 0, "wordlike": bool(said.get("wordlike")),
            "people": people or 0, "learned": bool(learned),
            "like": len(like or []), "turned": len(turned or []), "shape": shape or "",
            "words": "\n".join(filter(None, (said.get("why"), said.get("meaning"))))}


def of_verdict(verdict, candidate=None):
    """facts() of a verdict in judge.json (candidate: the finder's, for its shape)."""
    from . import review
    same = any(isinstance(m, dict) and m.get("same") for m in verdict.get("learned") or [])
    told = [told["how"] for told in review._told(verdict, "learned" if same else None)]
    return facts(verdict, verdict.get("people") or (candidate or {}).get("people", 0), told,
                 same, verdict.get("asked"), (candidate or {}).get("kind", ""))


def of_record(record):
    """facts() of a record of the decision log."""
    return facts(record.get("said") or {}, record.get("people", 0), record.get("told") or (),
                 record.get("learned"), record.get("asked"), record.get("shape", ""))


def of_row(row):
    """facts() of a row of the report (review.rows())."""
    return facts(row, row.get("people", 0), [t.get("how") for t in row.get("told") or []],
                 row.get("learned"), row.get("asked"), row.get("shape", ""))


def pieces(words):
    """The characters and the pairs of characters in the judge's words, each once."""
    return {words[i:i + size] for size in (1, 2) for i in range(len(words) - size + 1)}


def leaning(words, table):
    """How far the judge's words lean to an Add (more than 0) or to Not a meme (less), by a
    table of leanings(): 0 for no words, or none it knows."""
    found = pieces(words)
    return sum(table.get(piece, 0.0) for piece in found) / math.sqrt(len(found) + 1) / LEAN


def features(fact, table):
    """facts() as numbers, in the order of NAMES. table: leanings(), what the judge's words
    lean to."""
    return ([1.0] + [float(fact["group"] == n) for n in range(5)] +
            [float(fact["kind"] == kind) for kind in KINDS[:4]] +
            [float(fact["guess"]), float(fact["meaning"]), float(fact["explained"]),
             float(fact["plain_share"]), float(fact["wordlike"]),
             math.log1p(fact["people"]) / 5, float(fact["learned"]),
             min(fact["like"], 5) / 5, min(fact["turned"], 3) / 3,
             leaning(fact["words"], table), float(bool(fact["shape"]))])


# -- learning ---------------------------------------------------------------------------------

def _chance(weights, x):
    z = sum(w * v for w, v in zip(weights, x))
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def _solve(matrix, vector):
    """matrix⁻¹ vector, by Gaussian elimination (the matrix is small and well held)."""
    n = len(vector)
    rows = [list(matrix[i]) + [vector[i]] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        if abs(rows[col][col]) < 1e-12:
            continue
        for r in range(n):
            if r != col and rows[r][col]:
                factor = rows[r][col] / rows[col][col]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[col])]
    return [rows[i][n] / rows[i][i] if abs(rows[i][i]) >= 1e-12 else 0.0 for i in range(n)]


def train(examples):
    """Logistic regression weights for [(features, 1 for an Add, 0 for Not a meme)], held
    back by RIDGE (the bias isn't), by Newton's method."""
    size = len(NAMES)
    weights = [0.0] * size
    sparse = [([(i, v) for i, v in enumerate(x) if v], y) for x, y in examples]
    for _ in range(STEPS):
        gradient = [0.0] * size
        hessian = [[0.0] * size for _ in range(size)]
        for pairs, y in sparse:
            z = sum(weights[i] * v for i, v in pairs)
            p = 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))
            for i, v in pairs:
                gradient[i] += (y - p) * v
                row = hessian[i]
                for j, w in pairs:
                    row[j] += p * (1 - p) * v * w
        for i in range(1, size):
            gradient[i] -= RIDGE * weights[i]
            hessian[i][i] += RIDGE
        hessian[0][0] += 1e-6
        step = _solve(hessian, gradient)
        weights = [w + s for w, s in zip(weights, step)]
        if max(abs(s) for s in step) < 1e-6:
            break
    return weights


def leanings(found):
    """What the judge's words lean to, from your decisions (examples()): {piece: the log of
    how many times as often it is in the words about a phrase you added as in those about one
    you turned down}, for the pieces() in the words about SEEN phrases or more. (Naive Bayes:
    a table this small is learned well from a few hundred phrases, in no time.)"""
    phrases, seen = [0, 0], (collections.Counter(), collections.Counter())  # turned down, added
    for _, fact, label in found:
        phrases[label] += 1
        seen[label].update(pieces(fact["words"]))
    turned_down, added = seen
    return {piece: math.log((added[piece] + 1) / (phrases[1] + 2)) -
            math.log((turned_down[piece] + 1) / (phrases[0] + 2))
            for piece in added.keys() | turned_down.keys()
            if added[piece] + turned_down[piece] >= SEEN}


def _parts(found):
    """Your decisions (examples()) in FOLDS parts, by a hash of the phrase: one found in two
    games is in one part."""
    parts = [[] for _ in range(FOLDS)]
    for item in found:
        phrase = item[0].partition(":")[2]
        digest = int(hashlib.sha1(phrase.encode("utf-8")).hexdigest()[:8], 16)
        parts[digest % FOLDS].append(item)
    return parts


def _but(parts, part):
    """What is in the parts other than this one."""
    return [item for other in parts if other is not part for item in other]


def learn(found):
    """What your decisions (examples()) teach: (the weights of features(), leanings()). While
    the weights are learned, the words about each phrase are read by a table of the other
    parts' phrases, as a new report's will be: read by a table that knows the phrase itself
    they always lean to what you decided, and the weights would trust them too much."""
    parts = _parts(found)
    taught = []
    for part in parts:
        table = leanings(_but(parts, part)) if part else {}
        taught += [(features(fact, table), label) for _, fact, label in part]
    return train(taught), leanings(found)


def _smoothed(right, n):
    return (right + 1) / (n + 2)


def thresholds(scored):
    """How far it may decide in a game, from its [(chance of an Add, group, your decision)]
    (checked()): {"high": adds at this chance or more (None: no adds), "low": turns down at
    this chance or less (None: none), "add": {"n", "right"}, "not": {"n", "right"}: the
    phrases in each part and how many are your decision there, "asked": the rest}."""
    found = {"high": None, "low": None, "add": {"n": 0, "right": 0},
             "not": {"n": 0, "right": 0}}
    may_add = sorted(((p, d) for p, g, d in scored if g <= 1), key=lambda item: -item[0])
    right = 0
    for n, (p, decision) in enumerate(may_add, 1):
        right += decision == ADD
        nxt = may_add[n][0] if n < len(may_add) else None
        if nxt == p:
            continue  # the same chance as the next: they go together
        if n >= MIN_CHECKED and _smoothed(right, n) >= TARGET:
            found.update(high=p, add={"n": n, "right": right})
    may_not = sorted(((p, d) for p, g, d in scored), key=lambda item: item[0])
    right = 0
    for n, (p, decision) in enumerate(may_not, 1):
        right += decision == NOT
        nxt = may_not[n][0] if n < len(may_not) else None
        if nxt == p:
            continue
        if found["high"] is not None and p >= found["high"]:
            break  # the parts don't overlap
        if n >= MIN_CHECKED and _smoothed(right, n) >= TARGET:
            found.update(low=p, **{"not": {"n": n, "right": right}})
    found["asked"] = len(scored) - found["add"]["n"] - found["not"]["n"]
    return found


def examples(folders=None, data=None, log=None):
    """Your decisions and what the judge said about them, each phrase once: [(key, facts(),
    1 for an Add or 0 for Not a meme)], from the decision log's records first (what the
    judge said when you decided), then the verdicts in the cache folders (exam.verdicts())."""
    from . import exam  # here: exam.py's pairs, which ask through the judge
    data = store.load() if data is None else data
    log = decisions.load() if log is None else log
    found = {}
    for record in log:  # the newest last: it wins
        if record.get("by", "you") == "you" and record.get("decision") in (ADD, NOT) and \
                (record.get("said") or {}).get("verdict"):
            found[record["key"]] = (of_record(record), int(record["decision"] == ADD))
    for key, seen in exam.verdicts(folders).items():
        if key in found:
            continue
        decision = exam.decision_of(key.partition(":")[2], data)[0]
        if decision:
            try:
                found[key] = (of_verdict(seen["verdict"], seen["candidate"]),
                              int(decision == ADD))
            except (AttributeError, KeyError, TypeError):
                continue  # a verdict from an older judge in another shape: not gone by
    return [(key, fact, label) for key, (fact, label) in sorted(found.items())]


def checked(found):
    """{game: [(chance of an Add, facts(), your decision)]}: your decisions (examples()),
    each scored by what the decisions in the other parts teach (_parts(), learn())."""
    parts = _parts(found)
    scored = {}
    for part in parts:
        weights, table = learn(_but(parts, part)) if part else (None, None)
        for key, fact, label in part:
            scored.setdefault(key.partition(":")[0], []).append(
                (_chance(weights, features(fact, table)), fact, ADD if label else NOT))
    return scored


def build(folders=None, data=None, log=None):
    """Learn from your decisions, find how far it may go in each game (thresholds() of
    checked()), and keep it all in sure.json. Returns it: {"version", "made", "folders",
    "weights", "names", "words": leanings(), "learned": how many decisions it learned from,
    "games": {game: thresholds()'s, with "checked": your decisions in it}}; "weights" None
    and no games when there are too few decisions to learn from (it decides nothing then)."""
    folders = list(folders or [surf.SURF_DIR])
    found = examples(folders, data, log)
    model = {"version": VERSION, "made": time.strftime("%Y-%m-%d %H:%M:%S"),
             "folders": [os.path.abspath(folder) for folder in folders], "names": NAMES,
             "learned": len(found), "weights": None, "words": {}, "games": {}}
    if len({label for _, _, label in found}) == 2 and len(found) >= MIN_CHECKED:
        model["weights"], table = learn(found)
        model["words"] = {piece: round(lean, 4) for piece, lean in sorted(table.items())}
        for game, scored in checked(found).items():
            limits = thresholds([(p, fact["group"], decision) for p, fact, decision in scored
                                 if not fact["shape"]])  # a template always goes to you
            limits.update(checked=len(scored), asked=len(scored) - limits["add"]["n"] -
                          limits["not"]["n"])
            model["games"][game] = limits
    surf._save_json(sure_file(), model)
    return model


def load():
    """sure.json (build()), or None before it is made."""
    model = surf._load_json(sure_file(), {})
    return model if model.get("version") == VERSION and "weights" in model else None


def again():
    """Learn again with your new decisions, from the cache folders it learned from before
    (that are still there; also those of a sure.json in an older format). Returns build()'s
    answer."""
    before = surf._load_json(sure_file(), {})
    folders = [f for f in before.get("folders") or [] if os.path.isdir(f)] or [surf.SURF_DIR]
    return build(folders)


# -- deciding ---------------------------------------------------------------------------------

def decide(fact, model, game):
    """(what it decides about a phrase of a game, its chance of being an Add): "Add", "Not a
    meme", or "" when it asks you (no model, a game it wasn't checked in, a template or
    copypasta, a phrase not judged yet, or a chance in between)."""
    if not model or not model.get("weights"):
        return "", None
    p = _chance(model["weights"], features(fact, model["words"]))
    limits = model["games"].get(game) or {}
    if fact["shape"] or fact["group"] > 4:  # 5: not judged (it never learned from one)
        return "", p
    if limits.get("high") is not None and p >= limits["high"] and fact["group"] <= 1:
        return ADD, p
    if limits.get("low") is not None and p <= limits["low"]:
        return NOT, p
    return "", p


def spot(key, model):
    """Whether a phrase it would decide goes to you as a spot check: SPOT_SHARE of them, by
    a hash of the phrase and when it learned, so it stays the same until it learns again."""
    digest = hashlib.sha1(f"{model.get('made', '')}:{key}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF < SPOT_SHARE


def spot_checks(log=None):
    """How its spot checks went: {"checked", "right": all of them, "recent": {"checked",
    "right"}: the last RECENT, "paused": True when those are MIN_SPOT or more and fewer than
    TARGET of them right (all it would decide is then a spot check)}."""
    log = decisions.load() if log is None else log
    checks = [record["decision"] == record["bot"]["decision"] for record in log
              if record.get("by", "you") == "you" and isinstance(record.get("bot"), dict)
              and record["bot"].get("spot") and record.get("decision") in (ADD, NOT)]
    recent = checks[-RECENT:]
    return {"checked": len(checks), "right": sum(checks),
            "recent": {"checked": len(recent), "right": sum(recent)},
            "paused": len(recent) >= MIN_SPOT and sum(recent) < TARGET * len(recent)}


def mark(rows, model=None, log=None):
    """Say on each row of the report what the bot decides ("bot": {"decision", "p",
    "spot": True when it goes to you as a spot check}); while its spot checks say it is too
    often wrong (spot_checks()), every row it would decide is a spot check. Returns
    {"decided", "spot", "paused"}."""
    model = load() if model is None else model
    checks = spot_checks(log)
    counted = {"decided": 0, "spot": 0, "paused": checks["paused"]}
    for row in rows:
        row.pop("bot", None)
        decision, p = decide(of_row(row), model, row["key"].partition(":")[0])
        if decision:
            row["bot"] = {"decision": decision, "p": round(p, 3),
                          "spot": checks["paused"] or spot(row["key"], model)}
            counted["spot" if row["bot"]["spot"] else "decided"] += 1
    return counted


def described(model, checks=None):
    """What build() found, in a few lines for people."""
    if not model or not model.get("weights"):
        return [f"Too few decisions to learn from ({model['learned'] if model else 0}): the "
                f"bot decides nothing by itself yet."]
    lines = [f"Learned from {model['learned']} of your decisions, and checked on them, each "
             f"by what the others teach:"]
    for game, limits in sorted(model["games"].items(), key=lambda item: -item[1]["checked"]):
        lines.append(f"{game}, {limits['checked']} decisions:")
        for part, name, how in (("add", "Add", f"a chance of {limits['high']:.2f} or more, "
                                 "its meaning tested or explained"
                                 if limits["high"] is not None else ""),
                                ("not", "Not a meme", f"a chance of {limits['low']:.2f} or "
                                 "less" if limits["low"] is not None else "")):
            counted = limits[part]
            if counted["n"]:
                lines.append(f"  {name} by itself ({how}): {counted['n']}, {counted['right']} "
                             f"of them as you decided "
                             f"({100 * counted['right'] / counted['n']:.0f}%).")
            else:
                lines.append(f"  {name} by itself: none (it isn't right {TARGET:.0%} of the "
                             f"time on {MIN_CHECKED} or more there yet).")
        lines.append(f"  It would ask you about {limits['asked']} of {limits['checked']} "
                     f"({100 * limits['asked'] / limits['checked']:.0f}%).")
    if checks and checks["checked"]:
        lines.append(f"Spot checks: {checks['right']} of {checks['checked']} right"
                     + (f"; the last {checks['recent']['checked']} too often wrong, so all it "
                        f"would decide goes to you as spot checks until they are better"
                        if checks["paused"] else "") + ".")
    return lines
