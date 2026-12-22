"""The meme bot: read Bilibili for the newest memes of each game, for you to look through.

    py surf.py                        # read Bilibili for every game, then list the phrases
    py surf.py --games cs2 dota2      # only some games (cs2, lol, valorant, dota2)
    py surf.py --videos 3             # fewer videos per game: a quick test
    py surf.py --days 3               # "new" means the last 3 days instead of 7
    py surf.py --no-fetch             # don't visit Bilibili; list again from what was read
    py surf.py --known G:\\SBtranslator\\sbtranslator\\data   # skip what another app knows

(py surf.py is short for py -m memelearner learn; cli.py has the other commands.)

It only reads, like a visitor who isn't logged in: it never posts, likes or replies, and it
waits 5 to 7 seconds between requests (bilibili.py), since Bilibili stops answering a visitor
who asks faster. A run reads about 40 videos in about 20 minutes; the first run reads about
twice as many (see step 2).

How it works:

    1. Find videos     Bilibili asks a visitor's search for a captcha more often than not, and
                       the bot never solves captchas. So it finds videos the way a viewer
                       does: in the related videos beside a video. For each game it starts
                       from the seeds in data/surf_sources.json and the newest videos it read
                       before, keeps following the newest videos it finds (EXPAND lists),
                       and reads the ones posted in the last DAYS days with the most danmu.
                       Only videos whose titles name the game count. The search is tried
                       too, once, and used while Bilibili answers it.
    2. Read            Read each video's danmu and hot comments into the cache folder (surf/),
                       with every sender replaced by a short hash, and each danmu with the
                       second of the video it shows at (what was going on). The first time,
                       it also reads some older videos (posted 30 to 90 days ago), so it
                       knows what people were saying before and can tell what's new.
    3. Find phrases    Memes are sent on their own: people send 阿一古 or 正义必胜 as the
                       whole danmu, while names and game words (奥拉夫, 号种子) sit inside
                       longer lines. So a phrase is a whole short danmu that at least
                       MIN_PEOPLE different people send, in at least MIN_VIDEOS videos, and
                       that at least MIN_ALONE of the people who use it send on its own. A
                       danmu that repeats itself counts once (正义必胜正义必胜 is 正义必胜), and
                       mood words at its end don't count (怎么翻的 is 怎么翻): phrase_of().
                       Variants of one meme (超威同意了, chovy同意了, 三叔不同意: see
                       variants.py) are listed together, under the one most people send
                       (_group()); twists that mean something else (千言万语赶紧退役 next to
                       千言万语感谢现役) are listed on their own. Known phrases
                       are left out (known_phrases()): the memes already learned or turned
                       down, and the phrases on a pattern turned down as a whole (ig加油 on
                       「XX加油」), everyday ones in data/surf_common.txt, and another app's
                       words if you say where; so are players' nicknames on their own
                       (chooovy), from data/nicknames.txt (nicknames.py).
                       Two more kinds of meme are found. A template is a line with a space
                       people put different words in (我们是冠军, 我们是区, 我们是路边:
                       「我们是XX」): it grows from the phrases listed and the memes known
                       (_templates()), needs TEMPLATE_FILLS fills, TEMPLATE_NEW of them not
                       known, and TEMPLATE_ALONE of the people who use its own words sending
                       them as a whole line on it (这么XX is everyday Chinese), among other
                       things (_template_rows()). Its lines are listed with it, not on their
                       own. Copypasta is a long text (COPY_MIN characters or more) that
                       COPY_PEOPLE people or more send, word for word or a little changed
                       (_piles()).
    4. How new         Each phrase's share of the people writing in the last DAYS days is
                       compared with its share before that: nobody sent it before = new, at
                       least RISE times as common = rising, RISE times rarer = older, else
                       steady. Only a change that luck would explain less than once in
                       10^SURE counts, and steady needs enough lines on both sides to show a
                       change (MIN_EXPECTED): with too few, a phrase is a first look, or
                       older when it was more common before.
    5. Save            The candidates, with example lines and the videos they came from, go
                       to surf/candidates.json in the cache folder. Nothing is learned until
                       you accept one (store.py), which adds it to data/memes.json.
"""

import collections
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error

from . import bilibili, nicknames, store

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES_FILE = os.path.join(HERE, "data", "surf_sources.json")
COMMON_FILE = os.path.join(HERE, "data", "surf_common.txt")
WORDS_FILE = os.path.join(HERE, "data", "words", "common_english.txt")


def _cache_dir():
    """Where the bot keeps what it read (never committed): MEMELEARNER_HOME if it is set,
    else .cache/ beside the code, or %LOCALAPPDATA%\\MemeLearnerBot when run as an exe."""
    if os.environ.get("MEMELEARNER_HOME"):
        return os.environ["MEMELEARNER_HOME"]
    if getattr(sys, "frozen", False):
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                            "MemeLearnerBot")
    return os.path.join(HERE, ".cache")


SURF_DIR = os.path.join(_cache_dir(), "surf")
VIDEOS_FILE = os.path.join(SURF_DIR, "videos.json")
CANDIDATES_FILE = os.path.join(SURF_DIR, "candidates.json")
# Other files whose phrases count as known, like another app's word tables: paths separated
# by ; on Windows (: elsewhere), the same as --known
KNOWN_ENV = "MEMELEARNER_KNOWN"
PARTICLES = set("了呢吧啊吗的哦呀嘛啦")  # mood words at the end of a phrase that don't change it

DAYS = 7  # "new" means used in the last DAYS days; videos posted in that time are read
VIDEOS_PER_GAME = 10  # the videos with the most danmu are read for each game
EXPAND = 8  # related-video lists read for each game to find its videos (a request each)
FILL_DAYS = 30  # too few videos from the last DAYS days: add ones from the last FILL_DAYS
BASELINE_DAYS = (90, 30)  # older videos (posted 90 to 30 days ago) show what's not new
BASELINE_SHARE = 1  # ... as many of them as recent ones (only the first time)
MIN_BEFORE_MESSAGES = 2000  # fewer earlier messages than this and older videos are read
MAX_PARTS = 3  # parts (分P) of a video whose danmu are read; match videos have one per game
COMMENT_PAGES = 3  # pages of hot comments read under each video (20 per page; a visitor gets 1)
COMMENT_THREADS = 5  # comments under each video whose replies (楼中楼) are read, the ones with
# the most: about 18 replies each for a visitor. Each only once (videos.json "threads")
MIN_PEOPLE = 3  # different people who must send a phrase on its own before it counts
MIN_VIDEOS = 2  # videos it must be sent in, so one video's own catchphrase doesn't count
MIN_ALONE = 0.5  # the share of the people using a phrase who must send it on its own
MAX_SHORT = 12  # characters a whole danmu (said once) can have and still be a phrase
RISE = 3.0  # how many times as common as before a phrase must be to count as rising (or as
            # rare, to count as older)
SURE = 2  # how sure a change must be, in powers of ten: 2 is a 1 in 100 chance of luck
MIN_EXPECTED = 5  # a phrase is only steady when, had it been as common all along, at least
                  # this many of its senders would be from before and from the last DAYS days
TOP = 30  # phrases kept for each game
EXAMPLES = 8  # example lines kept for each phrase
ALONE_EXAMPLES = 2  # ... of them the phrase on its own, after the longer lines that use it
VARIANTS = 30  # variants kept with a phrase (chovy同意了 and 三叔不同意 with 超威同意了)
REPEATS = 3  # a piece said this many times in a row inside a line counts once (said_once())
SLOT = "XX"  # how a template writes the place its lines put different things (允许XX)
TURNED = "不没"  # what turns a template around at the end of a fill (三叔不同意)
TEMPLATE_PEOPLE = 2  # people who must send a line on a template for it to be one of its fills
TEMPLATE_FILLS = 3  # different fills a template needs (允许钢背, 允许狂, 允许韩语: 「允许XX」)
TEMPLATE_NEW = 2  # ... of them not learned or turned down yet
TEMPLATE_NEW_SHARE = 0.3  # the share of its people who must send those: with fewer, it's
#                           mostly memes learned (哪边是好人 and 那边是好人) or turned down (XX加油)
TEMPLATE_DULL = 1  # ... and more than this many times as many as send its lines turned down or
#                    everyday (bin哥加油, 李哥加油 turned down: 「XX哥加油」 would be too)
FILL_UNITS = 4  # units the fill at the start or the end of a line can have
TEMPLATE_EDGE = 0.75  # the share of a template's people whose fills must share a character
#                       next to its slot for it to go into the template (塞拉斯 isn't 「XX拉斯」)
TEMPLATE_ONE = 0.6  # the share of a template's people its most sent line must stay under:
#                     else it's one phrase, written in other ways or next to everyday lines
#                     with its words (保持质疑, and 保持警惕, 保持冷静)
TEMPLATE_ONE_CHAR = 0.5  # ... that its fills of one character must stay under: else it's a
#                          phrase with a character changed (老霸道了, 老霸到了) or a word cut
#                          (双射手, 三射手; 今天也要赢 and 明天也要赢 are 「XX也要赢」)
TEMPLATE_NAMES = 0.5  # ... that its fills that are names (or letters) must stay under: else
#                       it's one meme with other names in it, which variants.groups() lists
#                       as one (超威同意了, chovy同意了)
TEMPLATE_ALONE = 0.35  # the share of the people using a template's own words who must send
#                        them as a whole line on it (这么XX and 还是XX are just Chinese)
TOP_TEMPLATES = 10  # templates kept for each game
FILLS = 30  # fills kept with a template
COPY_MIN = 13  # characters from which a line can be copypasta (a long meme sent by many)
COPY_PEOPLE = 5  # people who must send a copypasta (in at least min_videos videos)
COPY_SAME = 2  # people who must send its most sent version word for word
COPY_SHARED = 0.45  # the share of their 3-character pieces two versions must share
COPY_ALIKE = 0.6  # ... or how alike two piles' most sent versions must be (difflib) to join
COPY_BANDS, COPY_ROWS = 6, 2  # how versions that may be alike are found (MinHash and LSH)
TOP_COPYPASTA = 10  # copypasta kept for each game
COMMENT_COPY_PEOPLE = 2  # ... or people who write it in comments, in any videos and not word
# for word: a visitor reads about 100 comments and replies a video, long sentences are copied
# and changed there (2026-12-22: 「就怕ig来个大的……」 and 「就怕tes来个大的……」), and two
# people's long lines alike are rare (3 piles in 948 comment lines)
TOP_COMMENT_COPYPASTA = 5  # copypasta kept for each game only by that, besides TOP_COPYPASTA
VERSIONS = 30  # versions kept with a copypasta
DAY = 86400

EMOTE = re.compile(r"\[[^\[\]\s]{1,30}\]")  # [doge] [笑哭] [RNG·2022LPL出征_优秀]: emotes
REPLY = re.compile(r"^回复\s*@[^:：\s]+\s*[:：]")  # "回复 @someone :" at the start of a reply
MENTION = re.compile(r"@[^\s@:：,，。!！?？]+")  # @someone: a user name, not a meme
LINK = re.compile(r"https?://\S+|www\.\S+|bv[0-9a-z]{10}|av\d+")
NOT_TEXT = re.compile(r"[^0-9a-z一-鿿]+")
LETTERS = re.compile(r"[0-9a-z]+")


# -- reading Bilibili ---------------------------------------------------------------------

def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def sources():
    """{game: {"words": [...], "seeds": [...]}} from data/surf_sources.json: the words a
    title must contain to be about the game, and links to videos to start from."""
    games = _load_json(SOURCES_FILE, {}).get("bilibili", {})
    found = {}
    for game, source in games.items():
        if game.startswith("_"):
            continue
        if isinstance(source, list):  # the first version of the file only had search words
            source = {"words": source}
        found[game] = {"words": list(source.get("words") or []),
                       "seeds": list(source.get("seeds") or [])}
    return found


def messages_path(bvid):
    return os.path.join(SURF_DIR, "bilibili", f"{bvid}.jsonl")


def about(title, words):
    """Whether a title names the game: it contains one of the game's words, in any case."""
    title = unicodedata.normalize("NFKC", title or "").lower()
    return any(unicodedata.normalize("NFKC", word).lower() in title for word in words)


def find_videos(game, source, videos, now, days, count, search=None):
    """The videos to read for a game: (recent, older, seeds).

    recent: the count busiest videos posted in the last days days (topped up with ones from
    the last FILL_DAYS days when there are too few); older: the busiest ones posted 30 to 90
    days ago, to compare with; seeds: the game's seeds in surf_sources.json, read as they are.

    They come from related videos: the lists Bilibili shows beside a video, which a visitor
    gets without a captcha. It follows the seeds first, then the newest videos found, then
    the newest ones read before (videos, from videos.json), up to EXPAND lists. The search is
    tried once per run (search is a dict shared by the games: {"refused": bool}). Videos in
    those lists that explain memes are kept for explainers.py.
    """
    from . import explainers  # here: explainers.py uses this module
    since = now - days * DAY
    search = {} if search is None else search
    found = {}

    def add(video):
        if video["bvid"] not in found and about(video["title"], source["words"]):
            found[video["bvid"]] = video

    for word in source["words"]:
        if search.get("refused"):
            break
        try:
            for video in bilibili.search_videos(word, since, now):
                add(video)
        except bilibili.Captcha:
            search["refused"] = True
            print("  Bilibili wants a captcha for the search, so it's skipped this time")
        except bilibili.Error as error:
            print(f"  search for {word} failed: {error}")

    seeds = []
    for link in source["seeds"]:
        try:
            bvid = bilibili.bvid_of(link)
        except OSError as error:  # a b23.tv link that doesn't lead anywhere
            bvid = None
            print(f"  couldn't open the seed {link}: {error}")
        if bvid and bvid not in seeds:
            seeds.append(bvid)
    read_before = [bvid for bvid, video in sorted(videos.items(),
                                                  key=lambda item: -(item[1].get("pubdate") or 0))
                   if video.get("game") == game]
    followed = set()
    for _ in range(EXPAND):
        newest = [video["bvid"] for video in sorted(found.values(), key=lambda v: -v["pubdate"])
                  if video["pubdate"] >= since]
        starts = seeds[:EXPAND // 2] + newest + read_before + seeds  # a few seeds first
        bvid = next((b for b in starts if b not in followed), None)
        if bvid is None:
            break
        followed.add(bvid)
        try:
            related = bilibili.related_videos(bvid)
        except bilibili.Captcha:
            print("  Bilibili wants a captcha for related videos, so they're skipped this time")
            break
        except bilibili.Error as error:
            print(f"  couldn't list the videos related to {bvid}: {error}")
            continue
        explainers.remember(related)  # videos that explain memes, for explain to look through
        for video in related:
            add(video)

    def busiest(start, end):
        posted = (v for v in found.values() if start <= v["pubdate"] <= end)
        return sorted(posted, key=lambda v: -v["danmu"])

    week = sum(video["pubdate"] >= since for video in found.values())
    print(f"  followed {len(followed)} related-video lists: {len(found)} videos about {game}, "
          f"{week} posted in the last {days} days")
    recent = busiest(since, now)[:count]
    if len(recent) < count:
        recent += busiest(now - FILL_DAYS * DAY, since - 1)[:count - len(recent)]
    first, last = BASELINE_DAYS
    return recent, busiest(now - first * DAY, now - last * DAY), seeds


def read_video(video, game, videos):
    """Read a video's danmu, hot comments and the replies under the busiest comments
    (楼中楼); append the new ones to its file in surf/.

    Returns (new danmu, new comments and replies). The danmu list only holds the newest
    danmu, so reading a video again later adds the ones sent since. Each danmu keeps the
    second of the video it is at ("at", and "part" when the video has more than one); danmu
    read before the bot kept it get it then, when they are still in the list. The comments
    whose replies were read are kept in the video's "threads" (videos.json), so a later read
    doesn't ask for them again.
    """
    info = bilibili.video_info(video["bvid"])
    path = messages_path(video["bvid"])
    kept, whole = [], True
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        kept.append(json.loads(line))
                    except ValueError:
                        whole = False  # a line cut off: the file is only added to
    seen = {message["id"]: message for message in kept}
    found = []
    parts = info["parts"][:MAX_PARTS]
    for number, cid in enumerate(parts, 1):
        for message in bilibili.danmu(cid):
            if len(parts) > 1:
                message["part"] = number  # the second ("at") is the second of this part
            found.append(message)
    threads = set((videos.get(video["bvid"]) or {}).get("threads") or [])
    try:
        found += bilibili.comments(info["aid"], COMMENT_PAGES, COMMENT_THREADS, skip=threads)
    except (bilibili.Error, bilibili.Captcha):
        pass  # comments closed, hidden or behind a captcha: the danmu are still worth keeping
    threads |= {message["id"] for message in found if message.get("thread")}
    new, filled = [], False
    for message in found:
        had = seen.get(message["id"])
        if had is None:
            seen[message["id"]] = message
            new.append(message)
        elif "at" in message and "at" not in had:  # read before the second was kept
            had.update((field, message[field]) for field in ("at", "part") if field in message)
            filled = True
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if filled and whole:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            for message in kept + new:
                f.write(json.dumps(message, ensure_ascii=False) + "\n")
        os.replace(path + ".tmp", path)
    else:
        with open(path, "a", encoding="utf-8") as f:
            for message in new:
                f.write(json.dumps(message, ensure_ascii=False) + "\n")
    entry = videos.setdefault(video["bvid"], {"game": game, "read": []})
    entry.update(title=info["title"], author=info["author"], pubdate=info["pubdate"],
                 url=f"https://www.bilibili.com/video/{video['bvid']}",
                 baseline=video.get("baseline", False))
    entry["read"].append(time.strftime("%Y-%m-%d %H:%M"))
    if threads:
        entry["threads"] = sorted(threads)
    return (sum(m["kind"] == "danmu" for m in new), sum(m["kind"] == "comment" for m in new))


def fetch(games, sources, days, videos_per_game, now):
    """Steps 1 and 2: find each game's busiest recent videos and read them."""
    videos = _load_json(VIDEOS_FILE, {})
    before = collections.Counter(game for game, _, message in load_messages(videos)
                                 if 0 < message["sent"] < now - days * DAY)
    search = {}  # shared by the games: once the search asks for a captcha, it's skipped
    for game in games:
        print(f"{game}: looking for videos ...")
        recent, older, seeds = find_videos(game, sources[game], videos, now, days,
                                           videos_per_game, search)
        found = list(recent)
        if before[game] < MIN_BEFORE_MESSAGES:
            # Nothing much to compare with yet: also read some older videos
            have = {video["bvid"] for video in found}
            found += [dict(video, baseline=True) for video in older
                      if video["bvid"] not in have][:max(2, videos_per_game // BASELINE_SHARE)]
        have = {video["bvid"] for video in found}
        found += [{"bvid": bvid} for bvid in seeds if bvid not in videos and bvid not in have]
        if not found:
            print(f"{game}: found no videos. Add a link to a recent {game} video under "
                  f'"seeds" in {SOURCES_FILE}')
            continue
        print(f"{game}: reading {len(found)} videos ...")
        for video in found:
            try:
                danmu, comments = read_video(video, game, videos)
            except bilibili.Captcha as error:
                print(f"  skipped {video['bvid']}: {error}")
                continue
            except bilibili.Error as error:
                print(f"  skipped {video['bvid']}: {error}")
                continue
            except (urllib.error.URLError, OSError) as error:
                print(f"  skipped {video['bvid']} (network trouble: {error})")
                continue
            except (KeyError, TypeError, ValueError) as error:
                print(f"  skipped {video['bvid']} (Bilibili answered in an unexpected way: "
                      f"{error!r})")
                continue
            finally:
                _save_json(VIDEOS_FILE, videos)  # keep what was read if the run stops
            print(f"  {video['bvid']}  {danmu} new danmu, {comments} new comments  "
                  f"{videos[video['bvid']]['title'][:40]}")


def load_messages(videos=None, live=True):
    """Yield (game, bvid, message) for everything read so far: the videos' danmu and
    comments, then (with live) the live rooms recorded (live.py), where each hour counts as
    a video ("live:6-20261103-1905#2")."""
    videos = _load_json(VIDEOS_FILE, {}) if videos is None else videos
    for bvid, video in videos.items():
        try:
            with open(messages_path(bvid), encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        yield video["game"], bvid, json.loads(line)
        except OSError:
            continue
    if live:
        from . import live as rooms  # live.py uses this module too
        yield from rooms.slices(rooms.recordings())


# -- finding phrases ----------------------------------------------------------------------

def clean(text):
    """Lowercase, half-width text without emotes, @names, links or long repeats (哈哈哈哈 ->
    哈哈哈), so the same thing written slightly differently counts as the same."""
    text = unicodedata.normalize("NFKC", text).lower().strip()
    text = REPLY.sub(" ", text)
    text = LINK.sub(" ", MENTION.sub(" ", EMOTE.sub(" ", text)))
    text = re.sub(r"(.)\1{3,}", r"\1\1\1", text)
    return " ".join(text.split())


UNIT = re.compile(r"[0-9a-z]+|[一-鿿]")


def units(text):
    """A cleaned text as units: each Chinese character, and each word of Latin letters and
    digits (ig, yyds, 666). Spaces, punctuation and emoji are left out."""
    return UNIT.findall(text)


def said_once(parts):
    """The units of a line said once: a line that repeats itself (正义必胜正义必胜, 阿一古 阿一古
    阿一古, and one cut off in its last copy), a piece of two to four units said REPEATS times
    or more in a row inside it (blg加油加油加油加油 is blg加油) and a word of letters or digits
    that repeats a piece of two or more REPEATS times (4848484848 is 48, s8shys8shys8shy is
    s8shy). One unit said again and again stays as it is: 哈哈哈, 好好好, ggg."""
    parts = _pieces_once([_word_once(part) for part in parts])
    for period in range(2, len(parts) // 2 + 1):
        if all(parts[i] == parts[i - period] for i in range(period, len(parts))):
            return parts[:period]
    return parts


def _word_once(word):
    """A word of letters or digits that repeats a piece of two or more characters REPEATS
    times or more (igigigig), said once (ig); any other word as it is."""
    for period in range(2, len(word) // REPEATS + 1):
        if word == (word[:period] * (len(word) // period + 1))[:len(word)]:
            return word[:period]
    return word


def _pieces_once(parts):
    """parts with each piece of two to four units that comes REPEATS times or more in a row
    said once (加油加油加油 in blg加油加油加油); a copy cut off at the end of the line goes too."""
    out, at = [], 0
    while at < len(parts):
        for size in range(2, 5):
            piece = parts[at:at + size]
            times = 1
            while parts[at + times * size:at + (times + 1) * size] == piece and len(piece) == size:
                times += 1
            if len(piece) == size and times >= REPEATS:
                out += piece
                at += times * size
                rest = parts[at:]
                if rest and len(rest) < size and piece[:len(rest)] == rest:
                    at = len(parts)  # 加油加油加油加: the last copy cut off
                break
        else:
            out.append(parts[at])
            at += 1
    return out


def phrase_of(parts, english_words=()):
    """(form, key) for a whole line, given as units: (None, None) when it is too long to be
    a phrase people send on its own.

    form is the line said once, as text (阿一古！！！ and 阿一古阿一古 are 阿一古). key is the
    form's units without the mood words at its end, so 怎么翻的 and 怎么翻 count as one; it is
    None when nothing is left that could be a meme: one character, digits only (666), or
    English words only (nice).
    """
    form = said_once(parts)
    text = "".join(form)
    if not form or len(text) > MAX_SHORT:
        return None, None
    key = list(form)
    while key and key[-1] in PARTICLES:
        key.pop()
    joined = "".join(key)
    if len(joined) < 2 or joined.isdigit() or all(part in english_words for part in key):
        return text, None
    return text, key


def key_of(text):
    """The key a line or a phrase counts under when it is sent on its own (phrase_of()), as
    text, or None."""
    key = phrase_of(units(clean(text)))[1]
    return "".join(key) if key else None


def contains(parts, wanted):
    """Whether the units wanted come one after another in parts: ig is in ig牛逼 and in
    "ig 赢了", not in big."""
    n = len(wanted)
    return any(parts[i:i + n] == wanted for i in range(len(parts) - n + 1))


def shared(a, b):
    """How many units two phrases share at their start and their end together
    (千言万语感谢现役 and 千言万语赶紧退役: 千言万语 and 役, 5)."""
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) - start and a[-1 - end] == b[-1 - end]:
        end += 1
    return start + end


def variant(a, b):
    """Whether two phrases are on one template: they share at least two units at their start
    and end, and more than half of the longer one (我们是冠军 and 我们是路边; not 怎么翻 and
    怎么回事). Such a pair is often a meme and another made from it (variants.twists()); the
    variants of one meme are told by variants.py."""
    both = shared(a, b)
    return both >= 2 and 2 * both > max(len(a), len(b))


Line = collections.namedtuple("Line", "game bvid who recent parts form key message")


def surprise(recent, before, people_recent, people_before):
    """How surprising it is that a phrase has `recent` users now and only `before` earlier,
    if it had been just as common all along: -log10 of the chance of `before` or fewer
    earlier users (a binomial test). 2 means a 1 in 100 chance, 6 one in a million."""
    n = recent + before
    q = people_before / max(1, people_recent + people_before)  # an "earlier" person's share
    if n == 0 or q <= 0:
        return 0.0
    if q >= 1:
        return float("inf") if recent else 0.0
    terms = [math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
             + k * math.log(q) + (n - k) * math.log(1 - q) for k in range(before + 1)]
    top = max(terms)
    chance = top + math.log(sum(math.exp(t - top) for t in terms))  # log of the sum
    return max(0.0, -chance / math.log(10))


def read_phrases(paths):
    """The phrases in some files, lowercase: a .json file's keys and values at any depth
    (another app's word tables, like the translator's data/*.json and its settings.json), a
    .txt file's lines (lines starting with # are notes). A folder means the .json and .txt
    files right in it, not in its subfolders."""
    known = set()

    def add(value):
        if isinstance(value, str):
            known.add(store.normal(value))
        elif isinstance(value, dict):
            for key, item in value.items():
                if not str(key).startswith("_"):
                    add(key)
                    add(item)
        elif isinstance(value, list):
            for item in value:
                add(item)

    files = []
    for path in paths:
        if os.path.isdir(path):
            files += sorted(os.path.join(path, name) for name in os.listdir(path)
                            if name.endswith((".json", ".txt")))
        else:
            files.append(path)
    for path in files:
        if path.endswith(".json"):
            add(_load_json(path, {}))
        else:
            try:
                with open(path, encoding="utf-8") as f:
                    add([line.strip() for line in f if line.strip() and not line.startswith("#")])
            except OSError:
                pass
    known.discard("")
    return known


def known_phrases(extra=(), files=()):
    """The phrases that aren't news, lowercase: everyday ones in data/surf_common.txt, the
    memes already learned or turned down (data/memes.json), the phrases in the files listed
    in MEMELEARNER_KNOWN and in files (as for read_phrases()), and extra, phrases another
    app already knows."""
    paths = [COMMON_FILE] + [p for p in os.environ.get(KNOWN_ENV, "").split(os.pathsep) if p]
    known = read_phrases(paths + list(files)) | store.phrases()
    known |= {store.normal(phrase) for phrase in extra}
    known.discard("")
    return known


def _english_words():
    with open(WORDS_FILE, encoding="utf-8") as f:
        return {line.strip().lower() for line in f if line.strip()}


def find_candidates(messages, days=DAYS, now=None, min_people=MIN_PEOPLE,
                    min_videos=MIN_VIDEOS, min_before=MIN_BEFORE_MESSAGES, known=None,
                    english_words=None, top=TOP):
    """Steps 3 and 4: the phrases people send on their own, for each game, and how new they
    are.

    messages is an iterable of (game, bvid, message). Returns (candidates, summary): the
    candidates sorted best first (top of them for each game), and per game {"videos", "recent", "before", "baseline"}
    (line counts, and whether there were enough earlier lines to compare with). A candidate:

        {"phrase": "阿一古", "game": "lol",
         "status": "new", "rising", "steady", "older" or "first look",
         "people": 52,            different people who sent it on its own (at any time)
         "people_recent": 50, "people_before": 2,    ... in the last days days, and before
         "alone": 0.98,           the share of the people using it who sent it on its own
         "videos": 5,             videos it was sent in on its own
         "rise": 9.1,             how many times as common as before (None for a first look)
         "score": 172.7,          what they are sorted by: people * (1 + log2(videos))
         "variants": [{"phrase": "阿古", "people": 4}],   other ways to write the same meme
         "pattern": "阿一古",      the meme's pattern, a name in it as XX (XX同意了)
         "names": [{"name", "player"}],   the names in it and its variants (variants.py)
         "examples": [{"text", "video", "kind", "sent", "at", "part"}]}  lines that use it

    A template or copypasta also has "kind" ("template" or "copypasta"; a phrase has none).
    A template's phrase and pattern is the line with its space as XX (我们是XX), its
    variants are the lines on it, and "fills" [{"fill": "冠军", "phrase": "我们是冠军",
    "people": 9, "known": False}] what people put in the space. Copypasta's phrase is the
    version most people send, its variants the other versions, its "alone" is None, and
    "commenters" counts the people who wrote it in comments.
    An example's "at" is the second of the video (in its part "part", when it has more).
    """
    now = time.time() if now is None else now
    cut = now - days * DAY
    known = known_phrases() if known is None else known
    english_words = _english_words() if english_words is None else english_words
    by_game = collections.defaultdict(list)
    for game, bvid, message in messages:
        text = clean(message.get("text", ""))
        parts = units(text)
        if parts and message.get("sent"):  # a line with no time can't be placed: skip it
            form, key = phrase_of(parts, english_words)
            by_game[game].append(Line(game, bvid, message["who"], message["sent"] >= cut,
                                      parts, form, key, message))
    candidates, summary = [], {}
    for game, lines in by_game.items():
        found, summary[game] = _game_candidates(game, lines, min_people, min_videos,
                                                min_before, known, top)
        candidates += found
    candidates.sort(key=lambda c: -c["score"])
    return candidates, summary


def _keep(pool, line):
    """Keep a line as a possible example in {bvid: {text: message}}: up to EXAMPLES different
    ones from each video."""
    texts = pool[line.bvid]
    if len(texts) < EXAMPLES and line.message["text"] not in texts:
        texts[line.message["text"]] = line.message


def _game_candidates(game, lines, min_people, min_videos, min_before, known, top=TOP):
    """find_candidates() for the lines of one game."""
    recent_people = {line.who for line in lines if line.recent}
    before_people = {line.who for line in lines if not line.recent}
    recent_lines = sum(1 for line in lines if line.recent)
    summary = {"videos": len({line.bvid for line in lines}), "recent": recent_lines,
               "before": len(lines) - recent_lines,
               "baseline": len(lines) - recent_lines >= min_before}

    # Who sends each phrase on its own, and how they write it; and each long line, said once
    alone, long = {}, {}
    for line in lines:
        if line.form is None:
            text = "".join(said_once(line.parts))
            if len(text) >= COPY_MIN:
                entry = long.get(text)
                if entry is None:
                    entry = long[text] = {"recent": set(), "before": set(), "videos": set(),
                                          "commenters": set(),
                                          "forms": collections.defaultdict(set),
                                          "examples": collections.defaultdict(dict)}
                entry["recent" if line.recent else "before"].add(line.who)
                entry["videos"].add(line.bvid)
                if line.message.get("kind") == "comment":
                    entry["commenters"].add(line.who)
                entry["forms"][line.message["text"].strip()].add(line.who)
                _keep(entry["examples"], line)
        if line.key is None:
            continue
        key = "".join(line.key)
        entry = alone.get(key)
        if entry is None:
            entry = alone[key] = {"parts": line.key, "recent": set(), "before": set(),
                                  "videos": set(), "forms": collections.defaultdict(set),
                                  "examples": collections.defaultdict(dict)}
        entry["recent" if line.recent else "before"].add(line.who)
        entry["videos"].add(line.bvid)
        entry["forms"][line.form].add(line.who)
        _keep(entry["examples"], line)
    from . import variants  # here, not at the top: variants.py imports this file
    patterns = {_bare(phrase) for phrase in known if store.is_pattern(phrase)}  # XX加油
    learned, is_name = _learned_templates()
    wanted, popular = {}, set()
    for key, entry in alone.items():
        senders = entry["recent"] | entry["before"]
        if len(senders) < min_people:
            continue
        popular.add(key)
        if key not in known and not any(form in known for form in entry["forms"]) and \
                not nicknames.is_name(key) and \
                not (patterns and (_bare(variants.pattern(key)) in patterns or
                                   _turned_down(entry["parts"], patterns, is_name))):
            wanted[key] = (entry, senders)  # (chooovy is a name)

    # ... and who writes them inside a longer line, which is how names and game words are
    # used. A line that many send on its own is no discussion, so it doesn't count against
    # a phrase in it: 这怎么翻的 is a variant of 怎么翻的
    sizes = sorted({len(entry["parts"]) for entry, _ in wanted.values()})
    inside = collections.defaultdict(set)
    inside_examples = collections.defaultdict(lambda: collections.defaultdict(dict))
    for line in lines:
        if line.key and "".join(line.key) in popular:
            continue
        text = "".join(line.parts)
        ends = [0]
        for part in line.parts:
            ends.append(ends[-1] + len(part))
        used = set()
        for n in sizes:
            for start in range(len(line.parts) - n + 1):
                piece = text[ends[start]:ends[start + n]]
                if piece in wanted:
                    used.add(piece)
        for piece in used:
            inside[piece].add(line.who)
            _keep(inside_examples[piece], line)

    # The phrases mostly sent on their own
    found = {}
    for key, (entry, senders) in wanted.items():
        share = len(senders) / len(senders | inside[key])
        if share >= MIN_ALONE:
            found[key] = (entry, senders, share)
    score = {key: len(senders) * (1 + math.log2(len(entry["videos"])))
             for key, (entry, senders, _) in found.items()}
    heads, variants, about = _group(found, score, min_videos)

    # How new each one is: a change only counts when luck would explain it less than once
    # in 10^SURE times
    now_people, then_people = len(recent_people), len(before_people)

    def freshness(entry):
        now, then = len(entry["recent"]), len(entry["before"])
        if not summary["baseline"]:
            return "first look", None
        if not now_people:
            return "older", 0.0
        # How many times as many of the people send it now as before. One person is added
        # to each side, so a phrase is only new when the earlier lines were enough to show
        # it, had it been as common then
        rise = (now / now_people) / ((then + 1) / then_people)
        if rise >= RISE and surprise(now, then, now_people, then_people) >= SURE:
            return ("new" if then == 0 else "rising"), rise
        fall = (then / then_people) / ((now + 1) / now_people)
        if fall >= RISE and surprise(then, now, then_people, now_people) >= SURE:
            return "older", rise
        # No clear change. That only makes it steady when the lines could have shown one:
        # had it been as common all along, at least MIN_EXPECTED of its senders would be on
        # each side. With too few lines on one side (one game's last days had 591), it's
        # older when it was more common before, else a first look
        share_now = now_people / (now_people + then_people)
        if min(share_now, 1 - share_now) * (now + then) >= MIN_EXPECTED:
            return "steady", rise
        return ("older" if then / then_people > now / now_people else "first look"), rise

    def rounded(rise):
        return None if rise is None else round(rise, 2 if rise < 1 else 1)

    def phrase_row(key, folded):
        entry, senders, share = found[key]
        status, rise = freshness(entry)
        return {
            "phrase": _written(entry), "game": game, "status": status,
            "people": len(senders), "people_recent": len(entry["recent"]),
            "people_before": len(entry["before"]), "alone": round(share, 2),
            "videos": len(entry["videos"]), "rise": rounded(rise),
            "score": round(score[key], 1),
            "variants": [{"phrase": _written(found[other][0]), "people": len(found[other][1])}
                         for other in sorted(variants[key], key=lambda k: -len(found[k][1]))
                         if other not in folded][:VARIANTS],
            "pattern": about[key]["pattern"], "names": about[key]["names"],
            "examples": _pick_examples(entry["examples"], inside_examples[key]),
        }

    # Templates grow from the lines listed (and those learned or turned down); the lines on
    # one are listed with it, not on their own. Then the copypasta
    heads.sort(key=lambda key: -score[key])
    listed = set(heads[:top]) | {other for key in heads[:top] for other in variants[key]}
    known_lines = {key for key, entry in alone.items()
                   if key in known or any(form in known for form in entry["forms"])}
    templates = _template_rows(game, alone, long, listed | known_lines, known_lines, known,
                               learned, is_name, min_people, min_videos, freshness, rounded)
    folded = {fill["key"] for row in templates for fill in row.pop("keys")}
    phrases = [phrase_row(key, folded) for key in heads if key not in folded][:top]
    copypasta = _copypasta_rows(game, long, known, min_videos, freshness, rounded)
    candidates = phrases + templates + copypasta
    candidates.sort(key=lambda c: -c["score"])
    return candidates, summary


def _template_rows(game, alone, long, anchors, known_lines, known, learned, is_name,
                   min_people, min_videos, freshness, rounded):
    """The templates the whole lines of one game are on (_templates()), as candidates, the
    best TOP_TEMPLATES. Each keeps "keys" ([{"key"}], the lines on it) for the caller to pop.
    A template needs TEMPLATE_NEW fills that aren't known_lines (learned, turned down,
    everyday), min_people people sending those and TEMPLATE_NEW_SHARE of its people (else
    it is mostly memes learned or turned down) and TEMPLATE_DULL times as many as send its
    lines turned down or everyday (bin哥加油 and 李哥加油 were turned down: 「XX哥加油」 would
    be too), fewer than
    TEMPLATE_ONE of its people on its most sent line, min_videos videos, and TEMPLATE_ALONE
    of the people who use its own words sending them as a whole line on it (这么XX and 还是XX
    are everyday Chinese: people write 这么 and 还是 in all sorts of lines). Templates that
    share most of their people with a better one are left out."""
    found = _templates(alone, anchors, known, learned, is_name)
    owned = {store.normal(form) for form in store.owners(store.load()["memes"])}
    rows = []
    for skeleton, fills in found.items():
        keys = sorted(set(fills.values()),
                      key=lambda key: (-len(alone[key]["recent"] | alone[key]["before"]), key))
        people = {key: alone[key]["recent"] | alone[key]["before"] for key in keys}
        new = [key for key in keys if key not in known_lines]
        senders = set().union(*people.values())
        new_senders = set().union(*(people[key] for key in new)) if new else set()
        dull = set().union(*(people[key] for key in keys if key in known_lines and
                             key not in owned and not owned & set(alone[key]["forms"])))
        videos = set().union(*(alone[key]["videos"] for key in keys))
        if len(new) < TEMPLATE_NEW or len(new_senders) < min_people or \
                len(new_senders) < TEMPLATE_NEW_SHARE * len(senders) or \
                len(new_senders) <= TEMPLATE_DULL * len(dull) or \
                len(people[keys[0]]) >= TEMPLATE_ONE * len(senders) or \
                len(videos) < min_videos:
            continue
        fill_of = {key: fill for fill, key in fills.items()}
        rows.append({"skeleton": skeleton, "keys": keys, "people": people, "senders": senders,
                     "new": new_senders, "videos": videos, "fill_of": fill_of})
    if not rows:
        return []
    # Who uses each template's own words in lines that aren't on it
    texts = {key: entry["recent"] | entry["before"] for key, entry in alone.items()}
    texts.update((text, entry["recent"] | entry["before"]) for text, entry in long.items())
    words = {row["skeleton"]: max(row["skeleton"].split(SLOT), key=len) for row in rows}
    used = _inside(texts, set(words.values()))
    kept, taken = [], set()
    for row in sorted(rows, key=lambda row: -len(row["new"]) * (1 + math.log2(len(row["videos"])))):
        mine = set(row["keys"])
        elsewhere = set().union(*(people for text, people in used[words[row["skeleton"]]].items()
                                  if text not in mine))
        share = len(row["senders"]) / len(row["senders"] | elsewhere)
        if share < TEMPLATE_ALONE:
            continue
        if 2 * sum(len(row["people"][key]) for key in mine & taken) >= len(row["senders"]):
            continue  # mostly another template's lines
        taken |= mine
        row["share"] = share
        kept.append(row)
        if len(kept) == TOP_TEMPLATES:
            break
    candidates = []
    for row in kept:
        keys, people = row["keys"], row["people"]
        written = row["skeleton"] + ("" if row["skeleton"].endswith(SLOT) else _mood(keys, alone))
        entry = {"recent": set().union(*(alone[key]["recent"] for key in keys)),
                 "before": set().union(*(alone[key]["before"] for key in keys))}
        status, rise = freshness(entry)
        lines = [{"key": key, "fill": row["fill_of"][key], "phrase": _written(alone[key]),
                  "people": len(people[key]), "known": key in known_lines} for key in keys]
        candidates.append({
            "phrase": written, "kind": "template", "game": game, "status": status,
            "people": len(row["senders"]), "people_recent": len(entry["recent"]),
            "people_before": len(entry["before"]), "alone": round(row["share"], 2),
            "videos": len(row["videos"]), "rise": rounded(rise),
            "score": round(len(row["new"]) * (1 + math.log2(len(row["videos"]))), 1),
            "fills": [{k: line[k] for k in ("fill", "phrase", "people", "known")}
                      for line in lines][:FILLS],
            "variants": [{"phrase": line["phrase"], "people": line["people"]}
                         for line in lines][:VARIANTS],
            "pattern": written,
            "names": [{"name": line["fill"], "player": nicknames.player_of(line["fill"])}
                      for line in lines if nicknames.player_of(line["fill"])],
            "examples": _each_one([alone[key]["examples"] for key in keys]),
            "keys": [{"key": key} for key in keys],
        })
    return candidates


def _copypasta_rows(game, long, known, min_videos, freshness, rounded):
    """The copypasta in the long lines of one game ({text: entry}), as candidates, the best
    TOP_COPYPASTA: long lines that COPY_PEOPLE people or more send, word for word or nearly
    (_piles()), in min_videos videos or more, the most sent version by COPY_SAME people or
    more (lines that only look alike, like a date and a time, aren't copied); and the best
    TOP_COMMENT_COPYPASTA of the rest that COMMENT_COPY_PEOPLE people write in comments. One
    that is learned or turned down already isn't listed."""
    texts = {text: entry["recent"] | entry["before"] for text, entry in long.items()}
    candidates, commented = [], []
    for pile in _piles(texts):
        senders = set().union(*(texts[text] for text in pile))
        videos = set().union(*(long[text]["videos"] for text in pile))
        if any(text in known for text in pile):
            continue
        commenters = set().union(*(long[text]["commenters"] for text in pile))
        if len(senders) >= COPY_PEOPLE and len(videos) >= min_videos and \
                len(texts[pile[0]]) >= COPY_SAME:
            listed = candidates
        elif len(commenters) >= COMMENT_COPY_PEOPLE:
            listed = commented
        else:
            continue
        entry = {"recent": set().union(*(long[text]["recent"] for text in pile)),
                 "before": set().union(*(long[text]["before"] for text in pile))}
        status, rise = freshness(entry)
        listed.append({
            "phrase": _written(long[pile[0]]), "kind": "copypasta", "game": game,
            "status": status, "people": len(senders), "people_recent": len(entry["recent"]),
            "people_before": len(entry["before"]), "alone": None, "videos": len(videos),
            "commenters": len(commenters), "rise": rounded(rise),
            "score": round(len(senders) * (1 + math.log2(len(videos))), 1),
            "variants": [{"phrase": _written(long[text]), "people": len(texts[text])}
                         for text in pile[1:]][:VERSIONS],
            "pattern": _written(long[pile[0]]), "names": [],
            "examples": _each_one([long[text]["examples"] for text in pile]),
        })
    candidates.sort(key=lambda c: -c["score"])
    commented.sort(key=lambda c: -c["score"])
    return candidates[:TOP_COPYPASTA] + commented[:TOP_COMMENT_COPYPASTA]


def _each_one(pools):
    """Up to EXAMPLES lines from pools ([{bvid: {text: message}}], the best first): the
    newest of each pool in turn, so the examples show the different lines."""
    queues = [sorted(((bvid, message) for bvid, messages in pool.items()
                      for message in messages.values()), key=lambda item: -item[1]["sent"])
              for pool in pools]
    picked, seen = [], set()
    while len(picked) < EXAMPLES and any(queues):
        for queue in queues:
            while queue and len(picked) < EXAMPLES:
                bvid, message = queue.pop(0)
                same = NOT_TEXT.sub("", clean(message["text"]))
                if same not in seen:
                    seen.add(same)
                    picked.append(_example(message, bvid))
                    break
    return picked


def _example(message, bvid):
    """An example line as candidates keep it: its text, video, kind (danmu, comment, live),
    the day it was sent and, for a video's danmu, the second of the video it is at ("at")
    and which part of the video ("part", when it has more than one)."""
    example = {"text": message["text"], "video": bvid, "kind": message["kind"],
               "sent": time.strftime("%Y-%m-%d", time.localtime(message["sent"]))}
    for field in ("at", "part"):
        if message.get(field) is not None:
            example[field] = message[field]
    return example


def _written(entry):
    """How most of the people sending a phrase write it (怎么翻的, rather than 怎么翻)."""
    forms = entry["forms"]
    return min(forms, key=lambda form: (-len(forms[form]), len(form), form))


def _group(found, score, min_videos):
    """Put the variants of one meme together (variants.groups()): (heads, {head: [variant,
    ...]}, {head: {"pattern", "names"}}). The one with the best score leads its group, unless
    it was sent in fewer than min_videos videos (one video's catchphrase): such a phrase can
    only be another one's variant, and a group of only those isn't listed."""
    from . import variants  # here: variants.py uses this module
    written = {key: _written(found[key][0]) for key in found}
    key_of = {text: key for key, text in written.items()}
    heads, members, about = [], {}, {}
    for group in variants.groups({written[key]: score[key] for key in found}):
        keys = [key_of[phrase] for phrase in group["phrases"]]
        leaders = [key for key in keys if len(found[key][0]["videos"]) >= min_videos]
        if leaders:
            heads.append(leaders[0])
            members[leaders[0]] = [key for key in keys if key != leaders[0]]
            about[leaders[0]] = {"pattern": group["pattern"], "names": group["names"]}
    return heads, members, about


def _pick_examples(alone, inside):
    """Up to EXAMPLES different lines with a phrase, from {bvid: {text: message}} of lines
    that are the phrase on its own (alone) and of longer lines that use it (inside): the
    longer lines first, with some context (up to 60 characters) before short ones, then
    ALONE_EXAMPLES of the others, newest first; each kind taking turns between the videos."""
    def queues(pools, order):
        return [[(bvid, m) for m in sorted(messages.values(), key=order)]
                for bvid, messages in sorted(pools.items())]

    picked, seen = [], set()

    def take(queues, limit):
        while len(picked) < limit and any(queues):
            for queue in queues:  # take turns, so the examples span the videos
                while queue and len(picked) < limit:
                    bvid, message = queue.pop(0)
                    same = NOT_TEXT.sub("", clean(message["text"]))
                    if same not in seen:  # 阿一古！！！ is the same line as 阿一古
                        seen.add(same)
                        picked.append(_example(message, bvid))
                        break

    longer = queues(inside, lambda m: (len(m["text"]) > 120, -min(len(m["text"]), 60),
                                       -m["sent"]))
    short = queues(alone, lambda m: -m["sent"])
    take(longer, EXAMPLES - ALONE_EXAMPLES)
    take(short, len(picked) + ALONE_EXAMPLES)
    take(longer, EXAMPLES)
    take(short, EXAMPLES)
    return picked


# -- templates and copypasta --------------------------------------------------------------

def _bare(skeleton):
    """A template without the mood words at its end (XX同意了 -> XX同意)."""
    return skeleton.rstrip("".join(PARTICLES))


def _masks(parts, is_name, turned=False):
    """Each template a whole line (its key's units) is on, with what it puts in the slot:
    {(skeleton, fill)}. The slot holds a name, or a word of letters or digits, anywhere in
    the line (恭喜XX夺冠 from 恭喜gen夺冠), or 1 to FILL_UNITS units at its start or its end
    (允许XX from 允许钢背, XX的一集 from 最害怕的一集); one that ends with 不 or 没 only
    with turned (三叔不同意 is 「XX同意」 turned around, not with 三叔不 in it)."""
    found = set()
    for start in range(len(parts)):
        for end in range(start + 1, min(len(parts), start + FILL_UNITS) + 1):
            if start == 0 and end == len(parts):
                continue
            fill = "".join(parts[start:end])
            if fill[-1] in TURNED and not turned or \
                    0 < start and end < len(parts) and not is_name(fill) and \
                    not (end - start == 1 and LETTERS.fullmatch(fill)):
                continue
            found.add(("".join(parts[:start]) + SLOT + "".join(parts[end:]), fill))
    return found


def _own_words_ok(skeleton, is_name):
    """Whether a template's own words can make it one: two characters or more that aren't
    only mood words, with no letters, digits or names (blg加油XX and XX一穿四lck are a team's
    or a phrase's, not a template)."""
    own = skeleton.replace(SLOT, "")
    if len(own) < 2 or set(own) <= PARTICLES or LETTERS.search(own):
        return False
    return not any(is_name(own[a:b]) for a in range(len(own)) for b in range(a + 2, len(own) + 1))


def _tighten(skeleton, fills, people):
    """(skeleton, fills) with a character next to the slot that the fills of TEMPLATE_EDGE
    of the people share (people: {key: how many send it}) moved into the skeleton, and the
    fills without it left out: 「XX油」 with 中国加 and ig加 is 「XX加油」. (None, None) when a
    fill would be left empty: the template is a phrase with words added to it (塞拉斯,
    ban塞拉斯 and 小心塞拉斯 aren't 「XX拉斯」). A character stays in the fills when it would
    leave TEMPLATE_ONE_CHAR of the people with a fill of one character, since it is part of
    their words (今天也要加油, 明天也要加油: 「XX也要加油」), and so does a letter or a digit
    (blg, ig)."""
    while skeleton != SLOT:
        for start in (True, False):
            if not (skeleton.startswith(SLOT) if start else skeleton.endswith(SLOT)):
                continue
            near = collections.Counter()
            for fill, key in fills.items():
                near[fill[-1] if start else fill[0]] += people[key]
            char, most = near.most_common(1)[0]
            if most < TEMPLATE_EDGE * sum(near.values()) or LETTERS.fullmatch(char):
                continue
            kept = {fill: key for fill, key in fills.items()
                    if (fill[-1] if start else fill[0]) == char}
            if min(map(len, kept)) == 1:
                return None, None
            kept = {(fill[:-1] if start else fill[1:]): key for fill, key in kept.items()}
            if sum(people[key] for fill, key in kept.items() if len(fill) == 1 and
                   not LETTERS.fullmatch(fill)) >= TEMPLATE_ONE_CHAR * most:
                continue
            fills = kept
            skeleton = SLOT + char + skeleton[len(SLOT):] if start else \
                skeleton[:-len(SLOT)] + char + SLOT
            break
        else:
            break
    return skeleton, fills


def _learned_templates():
    """(learned, is_name): the learned memes' skeletons with slots (XX同意 for 超威同意了's),
    and their phrases and variants with a name in them as XX (超威不同意: XX不同意), without
    mood words at their end, which no template found may be; and whether a piece of a line
    is a name, in the nickname table or one the learned memes know
    (skeletons.learned_names(): 多兰)."""
    from . import skeletons  # here: skeletons.py uses this module
    memes = store.load()["memes"]
    found = set()
    for phrase, entry in memes.items():
        for skeleton in skeletons.of(phrase, entry):
            if skeleton.slots:
                found.add(_bare(store.normal(skeleton.written.replace("YY", SLOT)).replace(
                    SLOT.lower(), SLOT)))
    names = skeletons.learned_names(memes)
    table = nicknames._read()["keys"]  # once: the templates ask about every piece of a line

    def is_name(piece):
        return bool(store.normal(piece)) and nicknames.key(piece) in table or \
            skeletons.squeezed(piece) in names

    for phrase, entry in memes.items():
        for written in [phrase] + list(entry.get("variants") or []):
            key = phrase_of(units(clean(written)))[1]
            found.update(_bare(skeleton) for skeleton, fill in _masks(key or [], is_name, True)
                         if is_name(fill))
    return found, is_name


def _turned_down(parts, patterns, is_name):
    """Whether a whole line (its key's units) is on a pattern turned down as a whole
    (patterns, without mood words at their end): 大家加油 and ig加油 are on 「XX加油」."""
    return any(_bare(skeleton) in patterns for skeleton, _ in _masks(parts, is_name))


def _templates(alone, anchors, known, learned, is_name):
    """The sentence templates the short whole lines are on: {skeleton: {fill: key}}.

    A template grows from a line the bot lists, learned or turned down (anchors): of the
    templates that line is on (_masks(), _tighten()), the one with the most fills, where
    TEMPLATE_PEOPLE or more send each. One a learned meme has (超威同意了's 「XX同意」), one
    turned down as a whole (「XX加油」), or one whose own words are too few, a name or letters
    (_own_words_ok(): 我们是冠军 is on 「我XX」 too, with more fills) doesn't count, nor does a
    line on one of those grow another. Nor does one where TEMPLATE_ONE_CHAR of the people
    send a fill of one character (a word cut: 「XX天也要赢」 for 今天也要赢 and 明天也要赢, or
    a character changed: 老霸道了, 老霸到了), or TEMPLATE_NAMES a name (超威同意了, chovy同意了:
    variants.groups() lists those as one meme already)."""
    turned_down = {_bare(phrase) for phrase in known if store.is_pattern(phrase)}
    sent = {key: entry for key, entry in alone.items()
            if len(entry["recent"] | entry["before"]) >= TEMPLATE_PEOPLE}
    people = {key: len(entry["recent"] | entry["before"]) for key, entry in sent.items()}
    masks = {key: _masks(entry["parts"], is_name) for key, entry in sent.items()}
    fills = collections.defaultdict(dict)
    for key, its in masks.items():
        for skeleton, fill in its:
            fills[skeleton][fill] = key
    found = {}
    for key in sorted(anchors & sent.keys()):
        if any(_bare(skeleton) in learned | turned_down
               for skeleton, _ in _masks(sent[key]["parts"], is_name, turned=True)):
            continue  # a learned meme's line (超威不同意 too), or one on a pattern turned down
        options = []
        for skeleton, _ in masks[key]:
            if len(fills[skeleton]) < TEMPLATE_FILLS:
                continue
            skeleton, its = _tighten(skeleton, fills[skeleton], people)
            its = {fill: line for fill, line in (its or {}).items() if fill[-1] not in TURNED}
            if not skeleton or len(its) < TEMPLATE_FILLS or \
                    _bare(skeleton) in learned | turned_down or \
                    not _own_words_ok(skeleton, is_name):
                continue
            total = sum(people[line] for line in its.values())
            one_char = sum(people[line] for fill, line in its.items()
                           if len(fill) == 1 and not LETTERS.fullmatch(fill))
            named = sum(people[line] for fill, line in its.items()
                        if is_name(fill) or LETTERS.fullmatch(fill))
            if one_char < TEMPLATE_ONE_CHAR * total and named < TEMPLATE_NAMES * total:
                options.append((len(its), len(skeleton), skeleton, its))
        if options:
            _, _, skeleton, its = max(options, key=lambda option: option[:3])
            found[skeleton] = its
    return found


def _mood(keys, alone):
    """The mood word most of a template's lines end with (了 for 桌子翻了 and 皮包翻了), or ""."""
    ends = collections.Counter()
    for key in keys:
        for form, people in alone[key]["forms"].items():
            rest = form[len(key):] if form.startswith(key) else ""
            ends[rest[:1] if rest[:1] in PARTICLES else ""] += len(people)
    return ends.most_common(1)[0][0] if ends else ""


def _inside(texts, words):
    """Who uses some words in the lines texts ({text: people}): {word: {text: people}}. A
    word is looked for as it is; the lines are as units() wrote them, without spaces."""
    sizes = sorted({len(word) for word in words})
    used = collections.defaultdict(dict)
    for text, people in texts.items():
        for size in sizes:
            for start in range(len(text) - size + 1):
                piece = text[start:start + size]
                if piece in words:
                    used[piece][text] = people
    return used


def _shingles(text):
    """The 3-character pieces of a text (the text itself when it is shorter)."""
    return {text[i:i + 3] for i in range(len(text) - 2)} or {text}


def _piles(texts):
    """Put the versions of one copypasta together: [[text, ...]] for texts ({text: people}),
    the most sent first. Versions that share COPY_SHARED of their 3-character pieces join
    (found through MinHash and LSH, so not every pair is compared); then piles of two people
    or more whose most sent versions are COPY_ALIKE alike (difflib) join too."""
    import difflib
    import hashlib
    order = sorted(texts, key=lambda text: (-len(texts[text]), text))
    pieces = [_shingles(text) for text in order]
    hashes, size = {}, COPY_BANDS * COPY_ROWS
    signatures = []
    for its in pieces:
        rows = []
        for piece in its:
            row = hashes.get(piece)
            if row is None:
                digest = hashlib.blake2b(piece.encode("utf-8"), digest_size=4 * size).digest()
                row = hashes[piece] = tuple(int.from_bytes(digest[i:i + 4], "little")
                                            for i in range(0, 4 * size, 4))
            rows.append(row)
        signatures.append(tuple(map(min, zip(*rows))))
    parent = list(range(len(order)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(a, b):
        a, b = root(a), root(b)
        if a != b:
            parent[max(a, b)] = min(a, b)  # the most sent version stays the root

    for band in range(COPY_BANDS):
        buckets = collections.defaultdict(list)
        for i, signature in enumerate(signatures):
            buckets[signature[band * COPY_ROWS:(band + 1) * COPY_ROWS]].append(i)
        for ids in buckets.values():
            for other in ids[1:]:
                a, b = pieces[ids[0]], pieces[other]
                if len(a & b) >= COPY_SHARED * len(a | b):
                    join(ids[0], other)
    piles = collections.defaultdict(list)
    for i in range(len(order)):
        piles[root(i)].append(i)
    big = [i for i, ids in piles.items()
           if len(set().union(*(texts[order[j]] for j in ids))) >= 2]
    for n, a in enumerate(big):
        for b in big[n + 1:]:
            x, y = order[a], order[b]
            if abs(len(x) - len(y)) * 2 <= max(len(x), len(y)) and \
                    difflib.SequenceMatcher(None, x, y, autojunk=False).ratio() >= COPY_ALIKE:
                join(a, b)
    piles = collections.defaultdict(list)
    for i in range(len(order)):
        piles[root(i)].append(order[i])
    return list(piles.values())


# -- a whole run --------------------------------------------------------------------------

def save(candidates, summary, days, **extra):
    """Write surf/candidates.json: the phrases, their examples and the videos they're from
    (and extra, like what a live room's run compared)."""
    from . import live  # live.py uses this module too
    videos = _load_json(VIDEOS_FILE, {})
    used = {example["video"] for c in candidates for example in c["examples"]}
    for bvid in used:
        if bvid not in videos and bvid.startswith("live:"):
            videos[bvid] = live.video_entry(bvid)
    _save_json(CANDIDATES_FILE, dict({
        "made": time.strftime("%Y-%m-%d %H:%M"),
        "days": days,
        "games": summary,
        "videos": {bvid: {k: videos[bvid].get(k) for k in ("game", "title", "author", "url")}
                   for bvid in sorted(used) if bvid in videos},
        "candidates": candidates,
    }, **extra))


def learn(games=None, days=DAYS, videos=VIDEOS_PER_GAME, people=MIN_PEOPLE, fetching=True,
          known=(), known_files=()):
    """Steps 1 to 5 for some games (all of surf_sources.json by default): read Bilibili
    (unless fetching is False), find the new and rising phrases and save them. known and
    known_files are more phrases to leave out (known_phrases()). Returns (candidates,
    summary), like find_candidates(); raises ValueError for a game it doesn't know."""
    where = sources()
    games = list(where) if games is None else [game.lower() for game in games]
    unknown = [game for game in games if game not in where]
    if unknown or not games:
        raise ValueError(f"Unknown game {', '.join(unknown) or '(none given)'}; "
                         f"data/surf_sources.json has: {', '.join(where)}")

    now = time.time()
    if fetching:
        print("Reading Bilibili (read only, a request every 5 to 7 seconds) ...")
        try:
            fetch(games, where, days, videos, now)
        except bilibili.Blocked as error:
            print(error)
            print("Listing phrases from what was read so far.")
        except OSError as error:  # no internet, or Bilibili can't be reached from here
            print(f"Couldn't reach Bilibili ({getattr(error, 'reason', error)}).")
            print("Listing phrases from what was read so far.")
        except KeyboardInterrupt:
            print("Stopped reading. Listing phrases from what was read so far.")

    candidates, summary = find_candidates(
        ((game, bvid, message) for game, bvid, message in load_messages() if game in games),
        days=days, now=now, min_people=people, known=known_phrases(known, known_files))
    save(candidates, summary, days)
    return candidates, summary


def main(argv=None):
    """py surf.py [options]: short for py -m memelearner learn [options] (see cli.py)."""
    from . import cli
    cli.main(["learn"] + list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    main()
