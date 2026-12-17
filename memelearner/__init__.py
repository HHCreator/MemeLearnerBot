"""MemeLearnerBot: a bot that reads Bilibili for the newest gaming memes, and the way other
apps learn them from it. Other apps only need what is in this file.

    import memelearner

    memelearner.memes()                     # the memes learned so far, newest first
    memelearner.memes(game="lol")           # only one game's
    memelearner.lookup("绷不住了")            # one learned meme, or None
    memelearner.find("这下真的绷不住了")       # the learned memes in a text, in order, and how
    memelearner.find("多读书", unsure=True)  # ... also the ones that may be (an everyday word)
    memelearner.candidates()                # what the last run found, not looked at yet
    memelearner.learn(games=["lol"])        # read Bilibili now (takes minutes)
    memelearner.judge()                     # a model tells memes from names (minutes)
    memelearner.explain()                   # read videos and pages that explain them (minutes)
    memelearner.watching()                  # what the model wasn't sure of yet
    memelearner.accept("绷不住了", meaning="笑得忍不住了")   # a candidate becomes a meme
    memelearner.reject("下路")              # not a meme: never list it again
    memelearner.write_uses()                # a model writes when and how each meme is said
    memelearner.say("TheShy 一级被抓送了两个")  # a few danmu lines with the memes that fit it
    memelearner.rate(said, 0, "funny")      # its first line was funny: say more like it

A meme is a dict:

    {"phrase": "绷不住了",              lowercase and half-width, the way the bot finds it
     "meaning": "笑得忍不住了",          what it means, in Chinese ("" when not known yet)
     "english": "can't keep a straight face",    an English gloss, or ""
     "games": ["lol"],                 where it was seen: cs2, lol, valorant, dota2
     "added": "2026-11-01",            when it was learned
     "examples": ["这下真的绷不住了"],    a few lines that used it
     "sources": ["https://www.bilibili.com/video/BV17XxP6CE7n"],   videos those came from
     "variants": [],                   other ways the same meme is written: lookup() and
                                       find() find it by any (超威同意了: chovy同意了 ...)
     "source": None,                   the meme it comes from, and how the judge knows:
                                       {"phrase": "我们是冠军", "how": "learned"} for
                                       我们是路边 (see store.py), or None
     "use": None,                      when and how it is said, once write_uses() did:
                                       {"when": ["打得烂"], "tone": "骂", "how": "...",
                                       "template": "XX出", "who": "选手", "by": "...",
                                       "of": "...", "checked": False} (see uses.py), or None
     "family": "",                     the meme it is a branch of, with another meaning:
                                       "我们是冠军" for 我们是路边 (see regroup.py), or ""
     "wordlike": False,                whether it is an everyday word (读书): find() leaves
                                       it out of a longer line unless unsure=True
     "meme_when": "",                  when it is the meme and when only its words, by the
                                       judge (恭喜XX: 比赛还没赢就刷是反讽), or ""
     "plain_share": None}              of the lines that say more than it, the share that
                                       use its words literally, by the judge, or None: from
                                       store.WORDLIKE_SHARE on, it is wordlike unless you
                                       said it isn't

find() gives each meme it finds with "match", how it was found (see skeletons.py):

    {"how": "pattern",                 whole (the line is the meme), pattern (on a template
                                       with a slot filled: chovy这把同意了), inside (in a
                                       longer line), copypasta (a copy of a long meme), or
                                       context (an everyday word in a longer line, or a
                                       template filled with what it doesn't take: only
                                       with unsure=True)
     "fills": ["chovy"],               what went where XX is, each once
     "pieces": ["chovy这把同意了"],     the parts of the text that are the meme, as the bot
                                       reads them (lowercase, no spaces or punctuation)
     "skeleton": "XX同意了"}            the phrase, variant or template it was found by

A candidate is a short danmu that many people send on their own, with how new it is, its
numbers, its variants (the same meme written differently: variants.py), its pattern
(XX同意了), the names in it and example lines (see surf.find_candidates()), and once
judged, the model's verdict and meaning ("judge", see judging.judge()). One with "kind" is
another kind of meme: "template", a line with a space people put different words in (its
phrase is 我们是XX, its "fills" what goes in it: 冠军, 路边), or "copypasta", a long text
many people copy (its variants are the other versions). Apps that aren't written
in Python get the same through the command line with --json (cli.py), or read
data/memes.json, which holds the learned memes (its format is in store.py). API_VERSION
changes when a field changes meaning or goes away; a new field doesn't change it.
"""

import contextlib
import io

from . import explainers, judging, meanings, store, surf
from .judging import ModelUnavailable, watching
from .store import find, forget, lookup, memes, reject

__version__ = "0.3.0"
API_VERSION = 4  # 2: a candidate is a phrase people send on their own, new or not;
#                 3: a meme written in more than one way is one meme, with its "variants";
#                 4: find() finds memes by their skeletons, each with "match", and leaves out
#                    an everyday word in a longer line unless unsure=True; a candidate can
#                    be a template (我们是XX) or copypasta ("kind")

__all__ = ["memes", "lookup", "find", "candidates", "learn", "judge", "explain", "watching",
           "accept", "reject", "forget", "write_uses", "say", "rate", "ModelUnavailable",
           "API_VERSION"]


def candidates(game=None):
    """The phrases the last run found, best first, leaving out the ones accepted or turned
    down since; only one game's when game is given. [] before the first run."""
    found = surf._load_json(surf.CANDIDATES_FILE, {}).get("candidates") or []
    done = store.phrases()
    return [c for c in found if store.normal(c["phrase"]) not in done
            and game in (None, c["game"])]


def learn(games=None, videos=surf.VIDEOS_PER_GAME, days=surf.DAYS, people=surf.MIN_PEOPLE,
          fetch=True, known=(), judge=False, quiet=False):
    """Read Bilibili for new memes now, and return the candidates it found (also saved for
    candidates()). It waits 5 to 7 seconds between requests, so this takes minutes: about
    half a minute per video, 20 minutes for all games. Bilibili refusing or not answering
    stops the reading, not the call.

    games: some of cs2, lol, valorant, dota2 (all by default); videos: videos read per game;
    days: how recent "new" is; people: different people who must send a phrase on its own
    (in at least two videos); fetch=False
    finds phrases again in what was read before, without visiting Bilibili; known: phrases
    your app knows already, left out like the learned ones; judge: then have the model
    judge them, as judge() does (raises ModelUnavailable when it can't be asked; the
    candidates are saved all the same); quiet: print nothing.
    """
    with contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext():
        found, _ = surf.learn(games, days, videos, people, fetch, known)
        if judge and found:
            found = judging.judge(games)
    return found


def judge(games=None, model=None, again=False, quiet=False):
    """Have a model judge the last run's candidates: is each a meme, a name, a game word or
    an everyday word, and what does a meme mean? Returns the candidates, each with its
    verdict as "judge" (also saved for candidates()); see judging.py for how it works and
    what a verdict holds. It takes a few seconds per candidate.

    games: only these games' candidates; model: an online model named PROVIDER/MODEL, which
    reads your key from an environment variable (DEEPSEEK_API_KEY), or an Ollama model on
    this computer like qwen3:14b (default: MEMELEARNER_MODEL, or deepseek/deepseek-flash);
    again=True judges again what was judged before. When an online model can't be reached
    (no internet, no key, a key it refuses or no balance left), qwen3:14b on this computer
    judges instead (judging.LOCAL_MODEL), and each verdict's "model" says which one judged.
    Raises ModelUnavailable when no model can be asked (Ollama isn't running or doesn't
    have it, either); the verdicts given until then are kept. quiet: print nothing.
    """
    with contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext():
        return judging.judge(games, model or judging.MODEL, again)


def explain(phrases=None, games=None, videos=explainers.VIDEOS, top=explainers.TOP, links=None,
            model=None, again=False, hearing=True, judge=True, quiet=False):
    """Find and read the Bilibili videos that explain memes (阿一古是什么梗？), and the web
    pages for the ones no video explains, have the model sum up what each says, and judge
    those memes again with it (see explainers.py). It reads as a visitor, seconds between
    requests, so it takes minutes: about half a minute to a minute per video. Returns
    {"game:phrase": [summary, ...]} for the videos and pages read now; a video's summary is
    {"bvid", "url", "title", "author", "about", "meaning", "origin", "english", "quote",
    "heard", "model", "summarized"}, the web pages' {"kind": "page", "url", "site", "title",
    "about", "meaning", "origin", "english", "quote", "snippet", "pages", "model",
    "summarized"} (explainers.summarize_pages()).

    phrases: only these (default: the memes the judge found, the ones whose meaning is
    least sure first); games: only these games' phrases; videos: read per phrase; top:
    phrases looked up; links: {phrase: [video link, ...]} to read instead of looking;
    model: as for judge(), and qwen3:14b sums the videos up too when an online model can't
    be reached; again: also phrases looked up before; hearing=False: don't hear videos even
    with Whisper installed (py -m pip install faster-whisper); judge=False: don't judge them
    again. Raises ModelUnavailable when no model can be asked; what was read until then is
    kept. quiet: print nothing.
    """
    with contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext():
        return explainers.explain(phrases, games, links, model or judging.MODEL, videos, top,
                                  again, hearing, judge)


def accept(phrase, meaning="", english="", game=None, note="", model=None):
    """Learn a phrase as a meme, usually one of candidates(), and return the meme.

    When the phrase was a candidate in the last run, its games, example lines and videos
    come from there, and when the judge found it a meme and its meaning isn't only a guess
    (it was tested, or lines explained it), so do its meaning and English gloss, unless you
    give them, and when it is the meme and how often only its words ("meme_when",
    "plain_share"); its example lines are then only ones that use it as the meme, by the
    judge (so 所以还是要多读书 isn't one for 读书). Accepting it again updates it: a meaning or
    English gloss given replaces the old one.

    note: your own note on it, like something to add to the meaning (一般只用在theshy选手的
    比赛), or that it is the same meme as a learned one (和超威同意了是同一个梗). A model merges
    it with the meaning (the one given, else the one learned before, else the judge's) into
    one whole meaning, in which your note wins, and the note is kept as you wrote it (see
    meanings.py). That asks model (default: the judge's, with qwen3:14b standing in when an
    online one can't be reached) and takes seconds; it raises ModelUnavailable, learning
    nothing, when no model can be asked.
    """
    key = store.normal(phrase)
    last = surf._load_json(surf.CANDIDATES_FILE, {})
    urls = {bvid: video.get("url") for bvid, video in (last.get("videos") or {}).items()}
    found = [c for c in last.get("candidates") or [] if c["phrase"] == key]
    verdict = judging.verdict_of(key) or {}
    lines = [(label["line"], label.get("video")) for label in verdict.get("labels") or []
             if label["use"] == "meme"] + [(e["text"], e.get("video"))
                                           for c in found for e in c["examples"]]
    examples, seen = [], set()  # the lines that use it as the meme, each once
    for line, video in judging.meme_uses(verdict, lines, found[0] if found else {"phrase": key}):
        if store.normal(line) not in seen and len(examples) < store.EXAMPLES:
            seen.add(store.normal(line))
            examples.append((line, video))
    learned = store.lookup(key)
    if not (meaning and english) and not learned:
        judged = judging.meaning_of(key)
        meaning, english = meaning or judged[0], english or judged[1]
    if note.strip():
        base = meaning or (learned or {}).get("meaning", "")
        gloss = english or ("" if meaning else (learned or {}).get("english", ""))
        merged = meanings.merge(key, note, base, gloss, model)
        meaning, english = merged["meaning"], merged["english"]
    return store.accept(key, meaning, english,
                        games=[c["game"] for c in found] + ([game] if game else []),
                        examples=[line for line, _ in examples],
                        sources=[urls[video] for _, video in examples if urls.get(video)],
                        note=note, when=verdict.get("when", ""),
                        plain_share=verdict.get("plain_share"))


def write_uses(phrases=None, again=False, model=None, quiet=False):
    """Have a model write when and how each learned meme is said, and where a name goes in
    it: the "use" of a meme (see uses.py), which a bot that says memes by itself picks memes
    by. Only the memes that need one get one: those without a use, and those whose meaning,
    notes or variants changed since; again=True writes again every use the model wrote, and
    phrases only those memes' (again, too). A use you changed or ticked on the page
    (py -m memelearner uses) is never written again. It takes a few seconds per meme.

    model: as for judge(), with qwen3:14b standing in when an online one can't be reached.
    Returns {"written": [phrase, ...], "failed": [phrase, ...], "kept": the number that
    needed none, "model", "spent"} (uses.write()). Raises ModelUnavailable when no model can
    be asked (the uses written until then are kept), and ValueError when data/occasions.txt
    can't be read or a phrase isn't a learned meme. quiet: print nothing.
    """
    from . import uses
    with contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext():
        return uses.write(phrases, again, model)


def say(situation, count=5, game=None, model=None, quiet=False):
    """A few danmu lines that say the learned memes fitting what is going on in a match
    (situation, a sentence like "TheShy 一级被抓送了两个"), the way people in the danmu would.
    A model judges the moment (its occasions, its game and the people in it); the memes whose
    use fits it are drawn, those about someone in it most; the model writes up to count
    short lines with them; and each line is checked to say its meme as learned, or on its
    template with a name from the moment (see saying.py). Nothing is made up: a line that
    doesn't say a learned meme is left out. It takes a few seconds, and the same moment gets
    other lines next time.

    game: the game it is in (lol, valorant ...), when the model mustn't judge that; model:
    as for judge(), with qwen3:14b standing in when an online one can't be reached. Returns
    {"situation", "when": its occasions, "game", "names": the people in it, "lines": [{"line",
    "meme", "template", "name"}], "rejected": the lines left out and why, "drawn", "model",
    "spent", "why": why there are no lines, or ""} (saying.say()). Raises ModelUnavailable
    when no model can be asked, and ValueError when situation is empty or
    data/occasions.txt can't be read. quiet: print nothing (it says so when a model stands
    in for another).
    """
    from . import saying
    with contextlib.redirect_stdout(io.StringIO()) if quiet else contextlib.nullcontext():
        return saying.say(situation, count, game, model)


def rate(said, index, rating):
    """Rate line number index (from 0) of what say() returned (said): "funny" (好笑) or
    "wrong" (用错了), or "" to take your rating back. say() goes by your ratings from then
    on: the memes you rated funny in such moments come more often, with those lines for the
    model to go by, and the ones you said were wrong less, with those lines not to. They are
    kept in data/said.json. Returns the line as kept, or None when taken back."""
    from . import saying
    return saying.rate(said, index, rating)
