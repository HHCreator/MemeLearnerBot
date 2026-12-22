"""Memes as skeletons: the words of a meme that stay the same, in order, with slots where
something changes, so a meme is found in a whole danmu line however it is filled in, spaced
or written (docs/DESIGN.md, section 3.11).

    超威同意了, chovy同意了, 三叔不同意     one meme, skeletons 「XX同意了」「XX不同意」
    千言万语，感谢兰子                      「千言万语感谢XX」 with 兰子 in the slot
    41中，41上，41教，41翻，41评            「41XX」 five times: one meme, five fills

A skeleton is written like a phrase, with XX where something goes (YY for a second slot:
「把XX借给YY」) and … where a few more characters may come (MAX_GAP). What a slot takes is
its kind (KINDS): 谁 a player, team or champion (a name the bot knows, or a word in
letters), 位置 a position (上, 中, 打野 ...), 按键 a key (q w e r d f), 词 a word. A learned
meme may say its skeletons itself in memes.json:

    "skeletons": ["XX同意了", "XX不同意"], "slot": "谁", "fills": ["超威", "chovy"],
    "slot2": "谁", "fills2": [],       (only with a second slot)
    "wordlike": false

and one that doesn't has the ones its data gives (of()): its phrase and its variants as they
are, and the template of its use (use.template, use.who: uses.py) when its phrase or a
variant fits it. fills are what the meme has been seen with; a slot of 谁, 位置 or 按键 also
takes any name, position or key, but one of 词 only what it has been seen with. A meme
whose phrase is an everyday word (wordlike: 读书, 团队, 开门; or, when you didn't say, its
plain_share from the judge: store.is_wordlike()) is only sure as the whole line, said again
and again, or in a skeleton with a slot.

Matcher(memes).match(line) finds them. Where matches overlap, the ones kept cover most of
the line with sure matches, then most of it at all, with the fewest matches (so the longest:
千言万语，感谢退役 is 千言万语感谢退役, not 千言万语 and 退役 as well); a meme found several
times in a line is found once, with all its fills. Each is found with how sure the bot is
(HOW):

    whole      整句       the line is the meme: 千言万语，感谢兰子, 超威同意了吧, 警钟长鸣警钟长鸣
    pattern    句式       a skeleton with a slot, filled the way it takes: chovy这把同意了
    inside     句中       a meme that isn't an everyday word, in a longer line: 下雨了阿一古
    copypasta  长文案     a long meme (COPY_MIN characters) with most of them in order
                          (COPY_SHARE): a copy with a few characters changed
    context    要看上下文  an everyday word in a longer line (所以还是要多读书), or a slot
                          filled with what it doesn't take: not sure without the moment,
                          so left out unless asked for

How a line is read (prepare()): full-width, case, traditional characters and stickers
([委屈]; but [前方高能] is the learned meme) don't matter, nor a letter written more times in a
row than the meme has it (chooooovy is chovy, gggggg is ggg, gg isn't; a digit only where
the meme has it twice or more: 666666 is 666, 411 isn't 41); 啊 is 阿. Spaces and punctuation may come between a skeleton's parts (千言万语，感谢现役), and inside
its words only where both sides keep PIECE_MIN characters, so 早上好，兄弟们 isn't 好兄弟. A slot's
fill is one part of the line: no space or punctuation in it, nor 不 or 没 at its end (三叔不同意
is 「XX同意了」 turned around). A name the slot takes may have a word or two after it
(MAX_INSERT), in its part of the line, before two characters or more of the skeleton:
chovy这把同意了, but not 多兰0输出. A meme of letters or digits is a whole word (yyds isn't in
yydsx); a skeleton with fewer than SHORT characters of its own must have them where a part
of the line starts or ends (mood words may follow): 这把theshy出了 is on 「XX出」, bin出装了 isn't;
and a meme whose last character is a mood word (MOOD) may leave it out where another one
comes or the part ends (超威同意吗; 发狂的人 isn't 发狂了).
"""

import difflib
import hashlib
import re
import unicodedata

from . import meanings, nicknames, store, surf, variants

WHOLE, PATTERN, INSIDE, COPYPASTA, CONTEXT = "whole", "pattern", "inside", "copypasta", "context"
HOW = {WHOLE: "整句", PATTERN: "句式", INSIDE: "句中", COPYPASTA: "长文案", CONTEXT: "要看上下文"}
SURE = (WHOLE, PATTERN, INSIDE, COPYPASTA)  # what find() gives unless asked for the rest
RANK = {WHOLE: 0, PATTERN: 1, COPYPASTA: 2, INSIDE: 3, CONTEXT: 4}  # the surer first, on a tie

WHO, WORD, POSITION, KEY = "谁", "词", "位置", "按键"
KINDS = (WHO, WORD, POSITION, KEY)
FROM_USE = {"选手": WHO, "战队": WHO, "英雄": WHO, "位置": POSITION, "别的": WORD}  # use.who
MAX_FILL = {WHO: 12, WORD: meanings.NAME, POSITION: 3, KEY: 1}  # characters a fill may have
#            (a letter written more times in a row counted once)
HAN_NAME = 4  # characters a name in Chinese characters has at most (jackeylove: 10 letters)
POSITIONS = ("上", "中", "野", "下", "辅", "ad", "adc", "上单", "中单", "打野", "射手", "辅助")
KEYS = ("q", "w", "e", "r", "d", "f")
SLOTS = ("XX", "YY")  # how slots are written in a skeleton; upper case: never a line's text
GAPS = ("…", "...")
MAX_GAP = 6  # characters a gap (…) may stand for
MAX_INSERT = 2  # characters that may come between a name and the words after it: chovy这把同意了
PIECE_MIN = 2  # characters a skeleton's words keep on each side of a space inside them
SHORT = 2  # a skeleton with fewer characters of its own than this must have them where a
#            part of the line starts or ends (wei出, 好e: 出 and 好 are in too many lines)
COPY_MIN = surf.COPY_MIN  # characters from which a skeleton without slots is copypasta (13,
#                           the finder's)
COPY_SHARE = 0.8  # its characters a line must have in order to be a copy of it
NAME_MIN = 2  # characters a name learned from skeletons has (兰 is in too many words)

EMOTE = re.compile(r"\[[^\[\]\s]{1,30}\]")  # a sticker: [委屈], [doge], [BLG2026LPL出征表情包_享受]
LATIN = re.compile(r"[0-9a-z]")
LETTERS = re.compile(r"[0-9a-z]+")
RUN = re.compile(r"([a-z])\1+")  # a letter written more than once in a row: chooooovy
TOKEN = re.compile(r"XX|YY|…|\.\.\.")
HAN = re.compile(r"[一-鿿]+")
DIGITS = "0123456789"
NOT = "不没"  # what turns a meme around (三叔不同意): never the end of a fill
PARTICLES = set(surf.PARTICLES) | {"阿"}  # mood words at the end of a line (啊 is 阿 here)
MOOD = PARTICLES - {"的"}  # mood words a meme may leave out at its end, or end with instead
#                           of its own (超威同意吗 for 超威同意了)


def prepare(text, keep=frozenset()):
    """A line the way skeletons are found in it: (chars, cuts), the line's characters without
    spaces, punctuation and stickers (see the top of this file), and where those were: the
    positions in chars before which one was. keep: the stickers that stay, as store.normal()
    writes what is in their brackets ([前方高能] is a learned meme too)."""
    text = EMOTE.sub(lambda code: code.group() if store.normal(code.group()) in keep else " ",
                     unicodedata.normalize("NFKC", text or "")).lower()
    text = text.translate(variants._simplified())
    chars, cuts = "", set()
    for piece in store.NOT_TEXT.split(text):
        if piece:
            if chars:
                cuts.add(len(chars))
            chars += piece.replace("啊", "阿")  # 啊一古 is 阿一古, 冲啊 is 冲阿
    return chars, frozenset(cuts)


def squeezed(text):
    """text with each letter written once where it is written more than once in a row, the
    way names are compared (chooooovy is chovy, as in nicknames.key())."""
    return RUN.sub(r"\1", text)


class Slot:
    """What a skeleton's slot takes: its kind (KINDS) and what it has been seen with."""

    def __init__(self, kind=WORD, fills=()):
        self.kind = kind if kind in KINDS else WORD
        self.fills = {squeezed(prepare(fill)[0]) for fill in fills} - {""}

    def seen(self, fill):
        return squeezed(fill) in self.fills

    def takes(self, fill, names):
        """Whether fill goes in this slot as the meme is used: one it has been seen with, or
        a name the bot knows (names, squeezed()) or a word in letters for 谁, a position for
        位置, a key for 按键."""
        if self.seen(fill):
            return True
        if self.kind == WHO:
            return squeezed(fill) in names or bool(LETTERS.fullmatch(fill))
        if self.kind == POSITION:
            return fill in POSITIONS
        if self.kind == KEY:
            return fill in KEYS
        return False


class Skeleton:
    """One skeleton of a meme, parsed: words (as prepare() writes them, with the places a
    space or punctuation may come inside them), slots and gaps, in order. shown: the way
    memes.json writes it (a use's template may be X出); who: the use's who (uses.WHO) when
    it is the use's template."""

    def __init__(self, written, slots=(), shown=None, who=""):
        self.written, self.shown, self.who = written, written if shown is None else shown, who
        self.puts = ()  # a phrase or variant on a skeleton with slots: what it puts in them
        self.parts = []  # ("words", (chars, allowed cuts)) | ("slot", number) | ("gap", None)
        at = 0
        for token in TOKEN.finditer(written):
            self._words(written[at:token.start()])
            self.parts.append(("gap", None) if token.group() in GAPS
                              else ("slot", SLOTS.index(token.group())))
            at = token.end()
        self._words(written[at:])
        numbers = sorted({n for kind, n in self.parts if kind == "slot"})
        self.slots = {n: (slots[n] if n < len(slots) else Slot()) for n in numbers}
        self.length = len(self.text())
        last = self.parts[-1] if self.parts else None
        # a mood word at the end may be left out: 超威同意 is 「XX同意了」 (的 isn't one:
        # 怎么翻 isn't 怎么翻的)
        self.mood_end = bool(last and last[0] == "words" and len(last[1][0]) > PIECE_MIN
                             and last[1][0][-1] in MOOD)
        self.copypasta = not self.slots and self.length >= COPY_MIN
        # where a match must start or end a part of the line (SHORT): at its own words
        short = self.length < SHORT
        self.edges = (short and bool(self.parts) and self.parts[0][0] != "slot",
                      short and bool(self.parts) and self.parts[-1][0] != "slot")

    def _words(self, text):
        chars, cuts = prepare(text)
        if chars:
            self.parts.append(("words", (chars, cuts)))

    def text(self):
        """The skeleton's own characters, without slots and gaps."""
        return "".join(value[0] for kind, value in self.parts if kind == "words")

    def ends(self, chars, cuts, at, k=0, fills=(), names=()):
        """Every way parts[k:] are in chars from at: [(end, ((slot, fill), ...))]; names:
        the names the bot knows (Slot.takes())."""
        if k == len(self.parts):
            return [(at, fills)]
        kind, value = self.parts[k]
        found = []
        if kind == "words":
            words, allowed = value
            end = _words_end(words, allowed, chars, cuts, at)
            if end < 0 and k == len(self.parts) - 1 and self.mood_end:
                # without it, another mood word comes, or the part ends: 超威同意吗, but not
                # 发狂的人 for 发狂了
                end = _words_end(words[:-1], allowed, chars, cuts, at)
                if end >= 0 and not (end == len(chars) or end in cuts or chars[end] in MOOD):
                    end = -1
            if end >= 0:
                found += self.ends(chars, cuts, end, k + 1, fills, names)
        elif kind == "gap":
            for end in range(at, min(len(chars), at + MAX_GAP) + 1):
                found += self.ends(chars, cuts, end, k + 1, fills, names)
        else:
            slot = self.slots[value]
            for end in range(at + 1, len(chars) + 1):
                fill = chars[at:end]
                if end - 1 > at and end - 1 in cuts or len(squeezed(fill)) > MAX_FILL[slot.kind]:
                    break  # a fill is one part of the line, and not too long
                if not _whole(chars, cuts, at, end) or not self._may_be(slot, fill):
                    continue
                filled = fills + ((value, fill),)
                found += self.ends(chars, cuts, end, k + 1, filled, names)
                if (slot.kind == WHO and slot.takes(fill, names) and k + 1 < len(self.parts)
                        and self.parts[k + 1][0] == "words"
                        and len(self.parts[k + 1][1][0]) >= PIECE_MIN):
                    for more in range(1, MAX_INSERT + 1):  # chovy这把同意了, in one part
                        if (end + more > len(chars) or end + more in cuts
                                or chars[end + more - 1] in NOT):  # 三叔不同意: turned around
                            break
                        found += self.ends(chars, cuts, end + more, k + 1, filled, names)
        return found

    def _may_be(self, slot, fill):
        """Whether fill can be what a slot of this skeleton holds at all: a name is a word in
        letters or up to HAN_NAME characters, no fill ends with 不 or 没 (三叔不同意 is
        「XX同意了」 turned around, not with 三叔不 in it), and none has the skeleton's own
        words in it (翻了椅子 isn't what 「XX翻了」 holds in 桌子翻了椅子翻了)."""
        if slot.kind == WHO and not (LETTERS.fullmatch(fill) or
                                     HAN.fullmatch(fill) and len(fill) <= HAN_NAME):
            return False
        if fill[-1] in NOT:
            return False
        return not any(len(value[0]) >= PIECE_MIN and value[0] in fill
                       for kind, value in self.parts if kind == "words")


def _words_end(words, allowed, chars, cuts, at):
    """Where a skeleton's words end in chars when they start at at, or -1 when they aren't
    there. A space or punctuation may come inside them only where the skeleton has one
    (allowed) or where both sides keep PIECE_MIN characters, and a letter may be written more
    times in a row (a digit only where the words have it twice or more)."""
    i, j, size = 0, at, len(words)
    if not words:
        return -1
    while i < size:
        char, run = words[i], 1
        while i + run < size and words[i + run] == char:
            run += 1
        for k in range(i, i + run):
            if j + k - i >= len(chars) or chars[j + k - i] != char:
                return -1
            if (k and j + k - i in cuts and k not in allowed
                    and (k < PIECE_MIN or size - k < PIECE_MIN)):
                return -1
        j += run
        if "a" <= char <= "z" or char in DIGITS and run > 1:
            while j < len(chars) and chars[j] == char and j not in cuts:
                j += 1
        i += run
    return j


def _whole(chars, cuts, start, end):
    """Whether chars[start:end] isn't part of a longer word in letters or digits."""
    if (LATIN.match(chars[start]) and start > 0 and start not in cuts
            and LATIN.match(chars[start - 1])):
        return False
    return not (LATIN.match(chars[end - 1]) and end < len(chars) and end not in cuts
                and LATIN.match(chars[end]))


def _part_ends(chars, cuts, end):
    """Whether a part of the line ends at end, but for mood words (了 吧 啊 ...)."""
    stop = min([cut for cut in cuts if cut >= end] + [len(chars)])
    return all(char in PARTICLES for char in chars[end:stop])


def _template(template):
    """A use's template (「XX出」, X出) as a skeleton is written: XX for the X's."""
    parts = meanings.PLACEHOLDER.split(unicodedata.normalize("NFKC", template or ""))
    return SLOTS[0].join(parts) if len(parts) == 2 else ""


def of(phrase, entry):
    """A learned meme's skeletons (see the top of this file): its phrase and its variants as
    they are, and its own skeletons, or else its use's template when one of those fits it.
    A phrase or a variant on a skeleton with slots knows what it puts in them (puts: wei in
    wei出 on 「XX出」)."""
    forms = [phrase, *(entry.get("variants") or [])]
    found = [Skeleton(form) for form in forms]
    written = [(skeleton, skeleton, "") for skeleton in entry.get("skeletons") or []]
    slots = (Slot(entry.get("slot") or WORD, entry.get("fills") or []),
             Slot(entry.get("slot2") or WORD, entry.get("fills2") or []))
    if not written:
        use = entry.get("use") or {}
        template = _template(use.get("template"))
        if template:
            written = [(template, use["template"], use.get("who") or "")]
            slots = (Slot(FROM_USE.get(use.get("who"), WORD)), Slot())
    for text, shown, who in written:
        skeleton = Skeleton(text, slots, shown, who)
        if not skeleton.slots and skeleton.text() in {s.text() for s in found}:
            continue
        fit = False
        for form in found[:len(forms)]:  # what its phrase and variants put in its slots
            chars, cuts = prepare(form.written)
            fills = next((fills for end, fills in skeleton.ends(chars, cuts, 0)
                          if end == len(chars)), None)
            if fills is not None:
                fit = True
                form.puts = form.puts or fills
                for n, fill in fills:
                    skeleton.slots[n].fills.add(squeezed(fill))
        if fit or entry.get("skeletons"):
            found.append(skeleton)
    return [skeleton for skeleton in found if skeleton.parts]


def _learned_names(skeletons):
    """The names the bot knows, as squeezed() writes them: the nickname table's, and those
    two learned memes or more put in a slot that takes someone (多兰: 相信多兰, 多兰同意了),
    of NAME_MIN characters or more. skeletons: [(phrase, Skeleton)]."""
    seen = {}
    for phrase, skeleton in skeletons:
        for slot in skeleton.slots.values():
            if slot.kind == WHO:
                for fill in slot.fills:
                    seen.setdefault(fill, set()).add(phrase)
    names = {fill for fill, its in seen.items() if len(its) > 1 and len(fill) >= NAME_MIN}
    for player, its in nicknames.load().items():
        names.update(squeezed(prepare(name)[0]) for name in [player, *its])
    return names - {""}


def learned_names(memes):
    """The names the bot knows (see _learned_names()) for memes ({phrase: entry})."""
    return _learned_names([(phrase, skeleton) for phrase, entry in memes.items()
                           for skeleton in of(phrase, entry)])


class Matcher:
    """The learned memes of memes ({phrase: entry}, as memes.json has them), ready to be
    found in lines: Matcher(memes).match(line). names: the names the bot knows (default:
    the nickname table's, and the ones learned memes put in their slots); rejected: the
    phrases you turned down (memes.json's), which are no meme's part of a line though a
    template fits them (恭喜blg on 「恭喜XX」)."""

    def __init__(self, memes, names=None, rejected=()):
        self.memes = memes
        self.keep = {store.normal(form) for form in store.owners(memes)}
        self.rejected = {prepare(phrase)[0] for phrase in rejected
                         if not store.is_pattern(phrase)}  # XX加油: no line's text
        self.skeletons = [(phrase, skeleton) for phrase, entry in memes.items()
                          for skeleton in of(phrase, entry)]
        self.names = (_learned_names(self.skeletons) if names is None else
                      {squeezed(prepare(name)[0]) for name in names} - {""})
        self.apart = {phrase: {prepare(other)[0] for other in entry.get("apart") or []}
                      for phrase, entry in memes.items()}
        self.firsts = {}  # by the first character of a skeleton that starts with words
        self.loose = []  # ... and those that start with a slot or a gap
        for phrase, skeleton in self.skeletons:
            kind, value = skeleton.parts[0]
            if kind == "words":
                self.firsts.setdefault(value[0][0], []).append((phrase, skeleton))
            else:
                self.loose.append((phrase, skeleton))

    def _found(self, chars, cuts):
        """Every match in a prepared line: [(start, end, phrase, skeleton, fills, how)]."""
        found = []
        for start in range(len(chars)):
            for phrase, skeleton in self.firsts.get(chars[start], []) + self.loose:
                for end, fills in skeleton.ends(chars, cuts, start, names=self.names):
                    if end > start:
                        found.append(self._judged(chars, cuts, start, end, phrase, skeleton,
                                                  fills))
        for phrase, skeleton in self.skeletons:  # copies with a few characters changed
            if skeleton.copypasta:
                copy = _copy(skeleton.text(), chars)
                if copy:
                    found.append((*copy, phrase, skeleton, (), COPYPASTA))
        line = _without_mood(chars)
        return [one for one in found if one and chars[one[0]:one[1]] not in self.rejected
                and not {chars[one[0]:one[1]], line} & self.apart[one[2]]]

    def _judged(self, chars, cuts, start, end, phrase, skeleton, fills):
        """A match with how sure it is (HOW), or None when it isn't one."""
        if (not _whole(chars, cuts, start, end)
                or skeleton.edges[0] and not (start == 0 or start in cuts)
                or skeleton.edges[1] and not _part_ends(chars, cuts, end)):
            return None
        if fills and not all(skeleton.slots[n].takes(fill, self.names) for n, fill in fills):
            how = CONTEXT
        elif start == 0 and all(char in PARTICLES for char in chars[end:]):
            how = WHOLE
        elif fills:
            how = PATTERN
        elif skeleton.copypasta:
            how = COPYPASTA
        elif store.is_wordlike(self.memes[phrase]):
            how = CONTEXT
        else:
            how = INSIDE
        return (start, end, phrase, skeleton, fills, how)

    def same(self, text):
        """The learned memes a whole line is (mood words at its end aside), each once, the
        surest first: [phrase]. The meme as it is, or on a skeleton filled the way it takes
        (chovy这把同意了 is 超威同意了), a copy of a long one with a few characters changed,
        or a skeleton of its own in memes.json (a template learned whole: review.py) whose
        slot for a word (词) holds one it wasn't seen with (水杯翻了 on 「XX翻了」, learned
        with 桌子 and 椅子): a new fill, for you to say. Not a meme only inside the line, nor
        one whose slot for someone holds what isn't a name, nor a use's template (我们是区's
        「我们是XX」 takes no new word: 我们是路边 is another meme)."""
        chars, cuts = prepare(text, self.keep)
        found = []
        for start, end, phrase, skeleton, fills, how in self._found(chars, cuts):
            if how == COPYPASTA:
                whole = end - start >= COPY_SHARE * len(chars)
            else:
                whole = start == 0 and all(char in PARTICLES for char in chars[end:])
            new = [n for n, fill in fills if not skeleton.slots[n].takes(fill, self.names)]
            if whole and (how in (WHOLE, COPYPASTA) or how == CONTEXT and new and
                          self.memes[phrase].get("skeletons") and
                          all(skeleton.slots[n].kind == WORD for n in new)):
                found.append((RANK[how], phrase))
        return list(dict.fromkeys(phrase for _, phrase in sorted(found, key=lambda f: f[0])))

    def every(self, text):
        """Every match in a line, overlapping ones too, in the order they start (the longest
        first): [{"phrase", "how", "fills": [(slot number, fill), ...], "piece": the part of
        the line it is, as prepare() writes it, "skeleton": the Skeleton}]. For checking
        what a line says (saying.says())."""
        chars, cuts = prepare(text, self.keep)
        return [{"phrase": phrase, "how": how, "fills": list(fills), "piece": chars[start:end],
                 "skeleton": skeleton}
                for start, end, phrase, skeleton, fills, how in
                sorted(self._found(chars, cuts), key=lambda one: (one[0], -one[1]))]

    def match(self, text, unsure=False):
        """The learned memes in a line, in the order they come, each once: [{"phrase", "how"
        (a key of HOW), "fills": [what went in its slots, in order, each once, squeezed()],
        "pieces": [the parts of the line that are it, as prepare() writes them], "skeleton":
        the one it was found by, as memes.json writes it}]. A meme only found as context is
        left out unless unsure."""
        chars, cuts = prepare(text, self.keep)
        kept = _best(self._found(chars, cuts), len(chars))
        result = {}
        for start, end, phrase, skeleton, fills, how in kept:
            meme = result.setdefault(phrase, {"phrase": phrase, "how": how, "fills": [],
                                              "pieces": [], "skeleton": skeleton.shown,
                                              "_fills": []})
            if RANK[how] < RANK[meme["how"]]:
                meme["how"], meme["skeleton"] = how, skeleton.shown
            meme["pieces"].append(chars[start:end])
            meme["_fills"].append((how, [squeezed(fill) for _, fill in fills or skeleton.puts]))
        line = _without_mood(chars)
        for meme in result.values():
            found = meme.pop("_fills")
            # a meme said again and again is the whole line (警钟长鸣警钟长鸣, 读书读书,
            # 41中，41上，41教): sure, or an everyday word, at least once
            again = (len(found) > 1 and _without_mood("".join(meme["pieces"])) == line
                     and any(how != CONTEXT or not fills for how, fills in found))
            if again:
                meme["how"] = WHOLE
            # what went in its slots: where it was sure of it, unless it never was
            sure = [fills for how, fills in found if how != CONTEXT or again]
            for fills in sure or [fills for _, fills in found]:
                meme["fills"] += [fill for fill in fills if fill not in meme["fills"]]
        return [meme for meme in result.values() if unsure or meme["how"] in SURE]


def _best(found, length):
    """The matches to keep of found (Matcher._found()), in order: the set that doesn't
    overlap and covers most of the line with sure matches, then most of it, then with the
    fewest, then the surest; on a tie, the one that comes first as sorted here: a meme as it
    is before one with a slot, a slot filled as it was seen before one filled anew, the
    skeleton with more of its own characters (ggg before gg in gggg)."""
    def order(one):
        start, end, phrase, skeleton, fills, how = one
        filled = 0 if not fills else 1 if all(skeleton.slots[n].seen(fill)
                                               for n, fill in fills) else 2
        return start, end, RANK[how], filled, -skeleton.length, phrase

    ending = {}
    for one in sorted(found, key=order):
        ending.setdefault(one[1], []).append(one)
    best = [((0, 0, 0, 0), None, None)] * (length + 1)  # (score, previous end, match)
    for end in range(1, length + 1):
        best[end] = (best[end - 1][0], end - 1, None)  # this character in no meme
        for one in ending.get(end, []):
            score, start = best[one[0]][0], one[0]
            covered = end - start
            mine = (score[0] + (covered if one[5] != CONTEXT else 0), score[1] + covered,
                    score[2] - 1, score[3] - RANK[one[5]])
            if mine > best[end][0]:
                best[end] = (mine, start, one)
    kept, at = [], length
    while at > 0:
        _, previous, one = best[at]
        if one:
            kept.append(one)
        at = previous
    return kept[::-1]


def _without_mood(chars):
    while chars and chars[-1] in PARTICLES:
        chars = chars[:-1]
    return chars


def _copy(words, chars):
    """Where a line has COPY_SHARE of a long meme's characters in order: (start, end), or
    None."""
    if (len(chars) < len(words) * COPY_SHARE or
            len(set(words) & set(chars)) < len(set(words)) * COPY_SHARE):
        return None
    blocks = [b for b in difflib.SequenceMatcher(None, words, chars, autojunk=False)
              .get_matching_blocks() if b.size]
    if sum(b.size for b in blocks) < len(words) * COPY_SHARE:
        return None
    return blocks[0].b, blocks[-1].b + blocks[-1].size


_made = {}  # the last Matcher of memes.json: {"key": what it was made from, "matcher"}


def _digest(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()
    except OSError:
        return None


def matcher():
    """A Matcher of the learned memes (data/memes.json) and the nickname table, made again
    only when one of those files changed."""
    key = (store.MEMES_FILE, _digest(store.MEMES_FILE), nicknames.NICKNAMES_FILE,
           _digest(nicknames.NICKNAMES_FILE))
    if _made.get("key") != key:
        data = store.load()
        _made.update(key=key, matcher=Matcher(data["memes"], rejected=data["rejected"]))
    return _made["matcher"]
