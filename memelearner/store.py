"""The memes the bot has learned: data/memes.json, the file other apps read.

The file is what the bot makes, so it is committed with the code (unlike what the bot read,
which stays in the cache folder, see surf.py), and an app can read it straight from GitHub
too. It looks like this:

    {"version": 2,
     "memes": {"绷不住了": {"meaning": "笑得忍不住了", "english": "can't keep a straight face",
                          "games": ["lol"], "added": "2026-11-01",
                          "examples": ["这下真的绷不住了"],
                          "sources": ["https://www.bilibili.com/video/BV17XxP6CE7n"]}},
     "rejected": {"下路": {"reason": "an everyday word", "date": "2026-11-01"}}}

"memes" are the learned memes, by phrase; "rejected" are the phrases you turned down (names,
everyday words), so the bot doesn't list them again. A meme you wrote notes on has them too,
word for word, as "notes": ["chovy就是超威，和超威同意了是同一个梗"]; its meaning is then the one
the model merged from them and its own (see meanings.py). A meme people write in more than one
way (超威同意了, chovy同意了 and 三叔不同意 are one meme, see variants.py) is one entry, under
the phrase sent most, with the others as "variants": ["chovy同意了", "三叔不同意"], and
lookup() and find() find it by any of them; it keeps EXAMPLES example lines for each. "apart"
holds the phrases you said aren't that meme, though they look like it (in the report). A
meme made from another one has "source": {"phrase": "我们是冠军", "how": "learned"}: where it
comes from, and how the judge knows ("video", "page", "explanation" or "learned" when one
of them says so, "guess" when it only looks like it; see judging.judge()). A meme the model
wrote a use for has "use": when and how it is said, and where a name goes in it
({"when": ["打得烂"], "tone": "骂", "how": "...", "template": "XX出", "who": "选手", ...};
see uses.py). A meme may also say how it is found in a line: its "skeletons" with what
their slots take ("slot", "fills", and "slot2", "fills2" for a second one), and "wordlike":
true when its phrase is an everyday word, false when you said it isn't (see skeletons.py).
When you didn't say, "plain_share" decides (is_wordlike()): of the lines that say more than
the meme, the share the judge found to use its words literally (所以还是要多读书 for 读书,
judging.judge()). "meme_when" is when it is the meme and when only its words, in a
sentence, by the judge too (恭喜XX: 比赛还没赢就刷是反讽，赢了以后是真心祝贺).
A meme made from another one, with another meaning, says which family it is in: "family":
"我们是冠军" for 我们是路边 (regroup.py). Every phrase is written the way the bot finds it
(normal()): lowercase, half-width, only letters, digits and Chinese characters. "rejected"
may also hold a whole pattern you turned down, with XX where any name goes, in upper case
so it is never a phrase: "XX加油": {"reason", "date", "phrases": the ones turned down on
it}; the bot then lists no phrase on it again (surf.py). "version" changes when a field
changes meaning or goes away; a new field doesn't change it.
"""

import json
import os
import re
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
MEMES_FILE = os.path.join(HERE, "data", "memes.json")
VERSION = 2  # 2: a meme written in more than one way is one entry, the others in "variants"
EXAMPLES = 3  # example lines (and the videos they're from) kept for each meme
WORDLIKE_SHARE = 0.25  # a meme whose words the lines that say more use literally this often
#                       (所以还是要多读书 for 读书) is an everyday word too, unless you said not
NOTE = ("Memes learned by MemeLearnerBot (https://github.com/HHCreator/MemeLearnerBot). "
        "Change them with py -m memelearner accept, reject or forget; the format is in "
        "memelearner/store.py and the README.")

NOT_TEXT = re.compile(r"[^0-9a-z一-鿿]+")
LATIN = re.compile(r"[0-9a-z]")
SLOT = "XX"  # where any name goes in a pattern turned down as a whole: never a phrase's text


def shown(path):
    """One of the bot's files the way a page shows it: from the folder the bot is in
    (memelearner/data/said.json), or the whole path when it is on another drive (Windows
    has no path from G: to C:)."""
    try:
        return os.path.relpath(path, os.path.dirname(HERE))
    except ValueError:
        return path


def normal(text):
    """A phrase the way the bot writes it: ＹＹＤＳ -> yyds, 绷不住了！ -> 绷不住了."""
    return NOT_TEXT.sub("", unicodedata.normalize("NFKC", text or "").lower())


def load():
    """The file's content: {"version", "memes", "rejected"}; empty when there's no file.

    A file that isn't valid JSON raises ValueError instead of counting as empty, so a broken
    file (a merge gone wrong) is never saved over with nothing.
    """
    try:
        with open(MEMES_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    return {"version": data.get("version", VERSION), "memes": dict(data.get("memes") or {}),
            "rejected": dict(data.get("rejected") or {})}


def save(data):
    """Write the file, in a fixed order so its changes are easy to read in git."""
    content = {"_comment": NOTE, "version": VERSION,
               "memes": dict(sorted(data["memes"].items())),
               "rejected": dict(sorted(data["rejected"].items()))}
    os.makedirs(os.path.dirname(MEMES_FILE), exist_ok=True)
    temporary = MEMES_FILE + ".tmp"
    # newline="\n": the same line ends on Windows, so git shows only the lines that changed
    with open(temporary, "w", encoding="utf-8", newline="\n") as f:
        json.dump(content, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(temporary, MEMES_FILE)  # all at once, so a reader never sees half a file


def _meme(phrase, entry):
    """A meme as the API gives it out (see __init__.py)."""
    return {"phrase": phrase, "meaning": entry.get("meaning", ""),
            "english": entry.get("english", ""), "games": list(entry.get("games") or []),
            "added": entry.get("added", ""), "examples": list(entry.get("examples") or []),
            "sources": list(entry.get("sources") or []),
            "variants": list(entry.get("variants") or []),
            "source": dict(entry["source"]) if entry.get("source") else None,
            "use": dict(entry["use"]) if entry.get("use") else None,
            "family": entry.get("family") or "", "wordlike": is_wordlike(entry),
            "meme_when": entry.get("meme_when") or "", "plain_share": entry.get("plain_share")}


def is_wordlike(entry):
    """Whether a learned meme is an everyday word too (读书, 团队): you said so ("wordlike"),
    or, when you didn't say, the judge found its words used literally in WORDLIKE_SHARE of
    the lines that say more than it ("plain_share")."""
    if "wordlike" in entry:
        return bool(entry["wordlike"])
    return (entry.get("plain_share") or 0) >= WORDLIKE_SHARE


def owners(memes):
    """{phrase: the learned meme it is}: each meme's phrase, and each of its variants."""
    owner = {}
    for phrase, entry in memes.items():
        for variant in entry.get("variants") or []:
            owner.setdefault(variant, phrase)
    owner.update((phrase, phrase) for phrase in memes)  # a meme's own phrase is its own
    return owner


def memes(game=None):
    """The learned memes, newest first (in the order of their phrases within a day); only
    one game's when game is given."""
    found = [_meme(phrase, entry) for phrase, entry in load()["memes"].items()
             if game is None or game in (entry.get("games") or [])]
    found.sort(key=lambda meme: meme["phrase"])
    return sorted(found, key=lambda meme: meme["added"], reverse=True)


def lookup(phrase):
    """The learned meme for a phrase, written in any case or width, or None. A variant of a
    meme gives that meme: chovy同意了 gives 超威同意了's."""
    known = load()["memes"]
    owner = owners(known).get(normal(phrase))
    return None if owner is None else _meme(owner, known[owner])


def _whole(text, start, end):
    """Whether text[start:end] isn't part of a longer run of letters and digits (a meme
    like yyds only counts as a whole word; Chinese has no spaces, so it always does)."""
    if LATIN.match(text[start]) and start > 0 and LATIN.match(text[start - 1]):
        return False
    return not (LATIN.match(text[end - 1]) and end < len(text) and LATIN.match(text[end]))


def find(text, unsure=False):
    """The learned memes in a text, in the order they come, each once, each with "match":
    how it was found ({"how", "fills", "pieces", "skeleton"}, see skeletons.py).

    A meme is found by its skeletons: its phrase and its variants, and the template of its
    use with what goes in it (千言万语，感谢兰子 is 千言万语, on 「千言万语感谢XX」). Where
    two overlap, the longer one wins (这下真的绷不住了 has 绷不住了, not 不住), and a meme of
    letters or digits only counts as a whole word: "zywoo yyds" has yyds, "yydsx" doesn't.
    The text may be in any case or width. A meme that is an everyday word ("wordlike"),
    found in a longer line, or a template filled with what it doesn't take, isn't sure
    without the moment ("how": "context"): it is left out unless unsure.
    """
    from . import skeletons  # here, not at the top: skeletons.py imports this file
    matcher = skeletons.matcher()
    return [dict(_meme(found["phrase"], matcher.memes[found["phrase"]]),
                 match={key: found[key] for key in ("how", "fills", "pieces", "skeleton")})
            for found in matcher.match(text, unsure)]


def phrases():
    """Every phrase learned (a meme's variants too) or turned down: the bot doesn't list them
    again. A pattern turned down as a whole is in it the way "rejected" holds it (XX加油):
    nor are the phrases on it listed (surf.py)."""
    data = load()
    return set(owners(data["memes"])) | set(data["rejected"])


def _key(phrase):
    key = normal(phrase)
    if not key:
        raise ValueError(f"{phrase!r} has no letters, digits or Chinese characters")
    return key


def _merge(old, new):
    """old, then the items of new that aren't in it yet."""
    merged = list(old or [])
    for item in new:
        if item and item not in merged:
            merged.append(item)
    return merged


def accept(phrase, meaning="", english="", games=(), examples=(), sources=(), note="",
           variants=(), apart=(), source=None, when="", plain_share=None, skeletons=(),
           slot="", fills=(), by="you"):
    """Learn a phrase as a meme; returns it. Accepting it again updates it: a meaning or an
    English gloss given replaces the old one, and games, examples and sources are added.
    note: your own note on it, kept word for word in its "notes" (meanings.py merges it
    with the meaning; the meaning given here is the merged one). when, plain_share: the
    judge's, kept as "meme_when" and "plain_share" (judging.judge()), replacing the old ones.
    skeletons, slot, fills: a sentence template it is (我们是XX), what its slot takes (谁 or
    词, see skeletons.py; kept when it has one) and what was put in it, added to its own.

    variants: other phrases of the same meme (variants.py). A learned meme among them joins
    this one, with its variants, notes, games, examples and sources (its meaning only when
    this one has none; and where it comes from, unless that is this one), and its own entry
    goes: one meme, one entry. One that was another meme's variant moves here, and one you
    turned down isn't turned down any more. A phrase
    that is a variant of a learned meme already updates that meme (chovy同意了: 超威同意了).
    apart: phrases you said aren't this meme, though they look like it. source: the meme it
    comes from, {"phrase", "how"} (judging.judge()'s "source"), replacing the one it had.
    by: who decided it: "you", or "bot" for the bot deciding by itself (sure.py): what it
    learns that wasn't learned before is marked as the bot's (_mark_bot()), so it is never
    taken for your decision; you accepting a phrase takes the mark off it and its meme, and
    off the phrases you joined to it that weren't learned before, not off the rest (a
    learned meme joining it keeps its marks: joining isn't deciding)."""
    data = load()
    memes = data["memes"]
    known = set(owners(memes))  # learned before this
    key = _key(phrase)
    key = owners(memes).get(key, key)
    entry = memes.setdefault(key, {})
    bots = bot_phrases(key, entry)
    away = [p for p in dict.fromkeys(normal(p) for p in apart) if p and p != key]
    joining = [p for p in dict.fromkeys(normal(p) for p in variants)
               if p and p != key and p not in away]
    joined, notes = [], []
    for other in joining:
        owner = owners(memes).get(other)
        if owner == key:
            joined.append(other)
            continue
        if owner and owner != other:  # another meme's variant: it moves here
            bots |= {other} & bot_phrases(owner, memes[owner])
            _drop_variant(memes[owner], other)
        elif owner:  # a learned meme: it joins this one
            folded = memes.pop(other)
            bots |= bot_phrases(other, folded)
            meaning = meaning or entry.get("meaning") or folded.get("meaning", "")
            english = english or entry.get("english") or folded.get("english", "")
            when = when or entry.get("meme_when") or folded.get("meme_when", "")
            if plain_share is None and "plain_share" not in entry:
                plain_share = folded.get("plain_share")
            skeletons = list(skeletons) + list(folded.get("skeletons") or [])
            slot = slot or folded.get("slot", "")
            fills = list(fills) + list(folded.get("fills") or [])
            games = list(games) + list(folded.get("games") or [])
            examples = list(examples) + list(folded.get("examples") or [])
            sources = list(sources) + list(folded.get("sources") or [])
            notes += list(folded.get("notes") or [])
            came = normal((folded.get("source") or {}).get("phrase"))
            if came and came != key and owners(memes).get(came) != key:
                entry.setdefault("source", folded["source"])  # not from the one it joins
            joined += [p for p in folded.get("variants") or [] if p != key and p not in away]
            away += [p for p in folded.get("apart") or [] if p not in away]
        joined.append(other)
    kept = [p for p in entry.get("variants") or [] if p not in away]
    entry["variants"] = [p for p in _merge(kept, joined) if p != key]
    entry["apart"] = [p for p in _merge(entry.get("apart"), away) if p not in entry["variants"]]
    limit = EXAMPLES * (1 + len(entry["variants"]))  # EXAMPLES for each way it's written
    entry.update(meaning=meaning or entry.get("meaning", ""),
                 english=english or entry.get("english", ""),
                 games=_merge(entry.get("games"), games),
                 added=entry.get("added") or time.strftime("%Y-%m-%d"),
                 examples=_merge(entry.get("examples"), examples)[:limit],
                 sources=_merge(entry.get("sources"), sources)[:limit])
    notes += [" ".join(note.split())] if note.strip() else []
    if notes:
        entry["notes"] = _merge(entry.get("notes"), notes)
    if when and when.strip():
        entry["meme_when"] = " ".join(when.split())
    if plain_share is not None:
        entry["plain_share"] = plain_share
    if skeletons:
        entry["skeletons"] = _merge(entry.get("skeletons"), skeletons)
        entry["slot"] = entry.get("slot") or slot or "词"
        entry["fills"] = _merge(entry.get("fills"), [normal(fill) for fill in fills])
    if source and normal(source.get("phrase")):
        entry["source"] = {"phrase": source["phrase"], "how": source.get("how") or "guess"}
    for field in ("variants", "apart", "source"):
        if not entry.get(field):
            entry.pop(field, None)
    if by == "bot":
        bots |= {p for p in [key] + entry.get("variants", []) if p not in known}
    else:  # yours now: the phrase you accepted, and the new ones you joined to it
        bots -= {key, normal(phrase)} | {p for p in joining if p not in known}
    _mark_bot(entry, key, bots)
    for p in [key] + entry.get("variants", []):
        data["rejected"].pop(p, None)
    memes[key] = ordered(entry)
    save(data)
    return _meme(key, memes[key])


FIELDS = ("meaning", "english", "meme_when", "games", "added", "by", "examples", "sources",
          "notes", "source", "variants", "bot_variants", "apart", "use", "family", "skeletons",
          "slot", "fills", "slot2", "fills2", "wordlike",
          "plain_share")  # the order of a meme's fields in the file


def ordered(entry):
    """A meme's fields in the order of FIELDS (others after them)."""
    return dict(sorted(entry.items(), key=lambda item: FIELDS.index(item[0])
                       if item[0] in FIELDS else len(FIELDS)))


def _drop_variant(entry, phrase):
    for field in ("variants", "bot_variants"):
        entry[field] = [p for p in entry.get(field) or [] if p != phrase]
        if not entry[field]:
            del entry[field]


def bot_phrases(key, entry):
    """The ways of writing a learned meme (key: its phrase) that the bot decided by itself
    (sure.py): all of them for a meme it learned ("by": "bot"), else its "bot_variants"."""
    if not isinstance(entry, dict):
        return set()
    if entry.get("by") == "bot":
        return {key} | set(entry.get("variants") or [])
    return set(entry.get("bot_variants") or [])


def _mark_bot(entry, key, bots):
    """Mark which ways of writing a meme the bot decided by itself (bots): "by": "bot" when
    it decided all of them, else "bot_variants": the ones it did (none: no mark)."""
    entry.pop("by", None)
    entry.pop("bot_variants", None)
    phrases = [key] + list(entry.get("variants") or [])
    mine = [p for p in phrases if p in bots]
    if mine and len(mine) == len(phrases):
        entry["by"] = "bot"
    elif mine:
        entry["bot_variants"] = mine


def reject(phrase, reason="", by="you"):
    """Turn a phrase down (a name, an everyday word): the bot won't list it again. A learned
    meme isn't one any more, and its variants are turned down with it; a variant of one is
    only taken out of it. by: "bot" when the bot turned it down by itself (sure.py): it is
    then marked "by": "bot"."""
    key = _key(phrase)
    data = load()
    memes = data["memes"]
    owner = owners(memes).get(key)
    turned = [key]
    if owner and owner != key:
        _drop_variant(memes[owner], key)
    elif owner:
        turned += list(memes.pop(key).get("variants") or [])
    for p in turned:
        data["rejected"][p] = dict({"reason": reason, "date": time.strftime("%Y-%m-%d")},
                                   **({"by": "bot"} if by == "bot" else {}))
    save(data)


def by_bot(entry):
    """Whether a phrase turned down (an entry of "rejected"), or a learned meme as a whole,
    is the bot's own decision (sure.py), which isn't learned from (bot_phrases(): the ways
    of writing a meme that are)."""
    return isinstance(entry, dict) and entry.get("by") == "bot"


def is_pattern(phrase):
    """Whether a key of "rejected" is a whole pattern turned down (XX加油), not a phrase."""
    return SLOT in (phrase or "")


def _pattern(text):
    """A pattern written any way (xx加油, XX 加油！) the way "rejected" holds it: XX加油."""
    return SLOT.join(normal(part) for part in (text or "").upper().split(SLOT))


def reject_pattern(pattern, phrases=(), reason=""):
    """Turn a whole pattern down, with XX where any name goes (XX加油, see variants.pattern()):
    the bot lists no phrase on it again. phrases: the ones turned down on it so far. Returns
    the pattern, written the way "rejected" holds it."""
    key = _pattern(pattern)
    if not is_pattern(key) or not key.replace(SLOT, ""):
        raise ValueError(f"{pattern!r} isn't a pattern: write XX where a name goes (XX加油)")
    data = load()
    data["rejected"][key] = {"reason": reason, "date": time.strftime("%Y-%m-%d"),
                             "phrases": sorted({normal(p) for p in phrases} - {""})}
    save(data)
    return key


def forget(phrase):
    """Undo accept() or reject() (or reject_pattern(), for a pattern written with XX): the
    phrase is neither learned nor turned down, so the bot may list it again (a learned meme's
    variants too). Returns whether it was either."""
    data = load()
    pattern = _pattern(phrase)
    if is_pattern(pattern) and pattern in data["rejected"]:
        del data["rejected"][pattern]
        save(data)
        return True
    key = _key(phrase)
    memes = data["memes"]
    owner = owners(memes).get(key)
    if owner and owner != key:
        _drop_variant(memes[owner], key)
    elif owner:
        del memes[key]
    was = data["rejected"].pop(key, None) is not None or owner is not None
    if was:
        save(data)
    return was
