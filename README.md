# MemeLearnerBot
A bot that reads Bilibili by itself for the newest gaming memes (CS2, League of Legends,
Valorant, Dota 2), has an AI model tell the memes from names and explain them, and
gives other apps an entry point to learn the memes you approve. The first
app meant to use it is [StupidTransilator](https://github.com/HHCreator/StupidTransilator),
the stupid English-Chinese translator; the bot started there and moved here so the two can
be developed separately.

## Usage

Needs Python 3.8 or newer and an internet connection. No extra packages.

```
py surf.py                        # read Bilibili for every game, then list the phrases (~20 min)
py surf.py --games lol valorant   # only some games (cs2, lol, valorant, dota2)
py surf.py --videos 3             # 3 videos per game: a quick test
py surf.py --days 3               # "new" means the last 3 days instead of 7
py surf.py --no-fetch             # don't visit Bilibili; list again from what was read
```

`py surf.py` is short for `py -m memelearner learn`. What it lists are candidates: short
danmu that many people send on their own. Most memes are like that, but so are cheers
(ig加油) and everyday words (笑死), and the bot can't tell them apart by itself. It also
lists sentence templates, lines with a space people put different words in (我们是冠军,
我们是区 and 我们是路边 are 「我们是XX」), and copypasta, long texts many people copy. An AI
model can judge them first (see [The judge](#the-judge)), and you decide:

```
py -m memelearner judge                             # the model judges what the last run found
py -m memelearner explain                           # read videos that explain those memes
py -m memelearner candidates                        # what the last run found, with verdicts
py -m memelearner accept 阿一古                       # learn it as a meme, with the judge's meaning
py -m memelearner accept 阿一古 --meaning "..."      # ... or with your own
py -m memelearner accept 下雨了 --note "..."         # ... or merged with your own note
py -m memelearner reject 笑死 --reason "everyday"    # not a meme: never list it again
py -m memelearner forget 笑死                        # undo accept or reject
py -m memelearner memes                             # the memes learned so far
py -m memelearner report                            # or mark, decide and learn in your browser
py -m memelearner skill                             # the rules the judge goes by, checked on a page
py -m memelearner sure                              # which rows the bot may decide by itself
py -m memelearner uses                              # when and how each learned meme is said
py -m memelearner regroup                           # put the old memes together, on a page
py -m memelearner say "TheShy 一级被抓送了两个"        # the bot says memes that fit, by itself
py -m memelearner live-say https://live.bilibili.com/6   # ... and as a live room goes on
```

`accept` takes the games, a few example lines and their videos from the last run, and the
judge's meaning and English gloss when it found the phrase a meme, unless that meaning is
only the model's guess; `--meaning` and `--english` give your own instead. The learned memes are kept in
`memelearner/data/memes.json`, which is committed: push it, and every app that uses the bot
gets them.

`--note` is for what you'd add to a meaning rather than a whole one: "这个梗一般只用在theshy
选手的比赛", or "chovy就是超威，和超威同意了是同一个梗". The model merges it with the meaning
(yours, the one learned before, or the judge's) into one whole meaning that someone who
doesn't know the meme understands, and where they disagree, your note wins. When your note
says the phrase is the same meme as a learned one (和X是同一个梗, 来源同"X"), or a variant of a
pattern of them ("XX同意了"的变体), their meaning is what it means. Every name and quoted word
of your note must be in the merged meaning: the model is asked again when one isn't, and
`accept` says what it still leaves out. With nothing to merge it with, your note is the
meaning, word for word. Your notes are kept as you wrote them, as `notes` in `memes.json`;
the merging is in `memelearner/meanings.py`.

## Using it from another app

Three ways, from the most code to none:

**Python.** Install it with `pip install git+https://github.com/HHCreator/MemeLearnerBot`
(the memes learned up to then come with it), or with `pip install -e G:\MemeLearnerBot` to
use your own copy: the memes you accept, and the candidates of your own runs, right away.
Then:

```python
import memelearner

memelearner.memes()                     # the memes learned so far, newest first
memelearner.memes(game="lol")           # only one game's
memelearner.lookup("绷不住了")            # one learned meme, or None (any case or width)
memelearner.find("这下真的绷不住了")       # the learned memes in a text, in order, and how
memelearner.find("多读书", unsure=True)  # ... also the ones that may be (an everyday word)
memelearner.candidates()                # what the last run found, not looked at yet
memelearner.learn(games=["lol"], known=my_words)  # read Bilibili now: takes minutes
memelearner.judge()                     # a model judges the candidates: minutes too
memelearner.explain()                   # read videos that explain those memes: minutes
memelearner.watching()                  # what the model wasn't sure of yet
memelearner.accept("绷不住了", meaning="笑得忍不住了")   # a candidate becomes a meme
memelearner.reject("下路")              # not a meme: never list it again
said = memelearner.say("TheShy 一级被抓送了两个")   # a few danmu lines with the memes that fit
memelearner.rate(said, 0, "funny")      # its first line was funny: say more like it
```

A meme is a dict:

```json
{"phrase": "绷不住了",
 "meaning": "笑得忍不住了",
 "english": "can't keep a straight face",
 "games": ["lol"],
 "added": "2026-11-01",
 "examples": ["这下真的绷不住了"],
 "sources": ["https://www.bilibili.com/video/BV17XxP6CE7n"],
 "variants": []}
```

`phrase` is lowercase and half-width, the way the bot finds it; `meaning` (Chinese) and
`english` are "" until someone fills them in, and so is `meme_when`, when it is the meme
and when only its words, by the judge; `plain_share` is how often its words are only
words (see Everyday words that are memes too, below), and `wordlike` whether it is an
everyday word, which `find()` doesn't take in a longer line. `variants` are the other ways the same meme
is written (超威同意了 has chovy同意了, 大超同意了 and 三叔不同意: see Variants of one meme
below); `lookup()` and `find()` find a meme by any of them, and `find()` by its template
too (see Finding a learned meme in a line below), giving each meme it finds with `match`:
`{"how", "fills", "pieces", "skeleton"}`. A meme made from another one
also has a `source`: `{"phrase": "我们是冠军", "how": "learned"}`, where it comes from and
how it is known (`video`, `explanation`, `learned`, or `guess`, see The judge; `note`
when your note in the report says so). A candidate has the phrase, its game, how new
it is (`new`, `rising`, `steady`, `older`, or a `first look` when there's too little to
compare with yet), how many `people` send it on its own and in how many `videos`, the share of the
people using it who send it on its own (`alone`), its `variants` with how many send each,
its `pattern` (`XX同意了`), the `names` in it and who they are, and example lines (see
`find_candidates()` in `memelearner/surf.py`; a danmu from a video has `at`, the second of
the video it shows at). A candidate with a `kind` is another kind of meme: a `template`,
whose `phrase` is the line with XX where its space is (`我们是XX`) and whose `fills` say
what people put there (`{"fill": "冠军", "phrase": "我们是冠军", "people": 9, "known": false}`;
`known` when it is a meme learned or turned down already), or `copypasta`, whose
`variants` are the other versions of the text and whose `alone` is `null` (see Sentence
templates and copypasta below). Once judged it also has `judge`: the
`verdict` (`meme`, `untested`, `not a meme` or `watching`), what `kind` of phrase the model
said it is, its `meaning`, `english` and `literal` meaning, whether that meaning is only a
`guess`, the `explanations` it was shown, what the `videos` explaining it said, `why`, the
blind `test`, `when` it is the meme, the `labels` of its lines (the meme or only its
words) with `plain_share` and `wordlike`, and the `model` that judged it; see `judge()` in
`memelearner/judging.py`.
When the online model can't be reached, qwen3:14b on this computer judges instead (see
Which model below), and sums up the videos for `explain()`; both raise
`memelearner.ModelUnavailable` only when no model can be asked (Ollama isn't running or
doesn't have it either).

**Any language: the command line.** `memes`, `lookup`, `find`, `candidates`, `watching`
and `say` take `--json` and print what the Python functions return, in UTF-8. `lookup` exits with 1 when
the phrase isn't a learned meme.

```
py -m memelearner memes --json
py -m memelearner find "这下真的绷不住了" --json
```

**No code: the file.** `memelearner/data/memes.json` holds the learned memes by phrase
(`{"version": 1, "memes": {"绷不住了": {...}}, "rejected": {...}}`, the same fields as
above). An app can read it straight from GitHub:
https://raw.githubusercontent.com/HHCreator/MemeLearnerBot/main/memelearner/data/memes.json

`version` in the file, and `memelearner.API_VERSION`, only change when a field changes
meaning or goes away. New fields can appear any time, so ignore the ones you don't know.
`API_VERSION` 2 (November 2026): candidates are the phrases people send on their own, new or
not, and their `people` counts the people who send them on their own. 3 (November 2026): a
meme written in more than one way is one meme, with its `variants`. 4 (December 2026):
`find()` finds memes by their skeletons, each with `match`, and leaves an everyday word in a
longer line out unless `unsure=True`; a candidate can be a sentence template (`我们是XX`, with
its `fills`) or copypasta: its `kind`.

**Telling the bot what your app knows.** Phrases your app knows already aren't news to it.
Pass them to `learn(known=...)`, or name your app's word files:
`py surf.py --known G:\SBtranslator\sbtranslator\data` (a .json file: every key and value;
a .txt file: every line; a folder: the .json and .txt files right in it). To use the same
files on every run, put them in the `MEMELEARNER_KNOWN` environment variable, separated by
`;` on Windows.

## How it finds memes

Wikipedia is slow to pick up memes, and live chat only covers the room you listen to, so
the bot reads Bilibili by itself. For each game it finds the busiest videos posted in the
last 7 days, reads their danmu, hot comments and the replies under the comments that have the
most (楼中楼: long sentences that don't fit a danmu are written there; a visitor only gets
the first page of each, about 100 comments and replies a video), and lists the phrases that
many people send on their own. It only reads, like a visitor who isn't logged in: it never posts, likes or
replies, it waits 5 to 7 seconds between requests (ask faster and Bilibili stops answering
for an hour), and it keeps what it read in `memelearner/.cache/surf/` with every sender
replaced by a short hash, and each danmu with the second of the video it shows at (what was
going on; a danmu read before the bot kept that gets it when the video is read again). That
folder is never committed; set `MEMELEARNER_HOME` to keep it somewhere else.

**What counts.** Memes are sent on their own. On the first real run (about 100,000 danmu
from LoL and Valorant videos), ig牛逼, 正义必胜, 阿一古 and 屏蔽w were the whole danmu for 95
to 100% of the people who sent them, while champions, teams and game words (奥拉夫, blg,
号种子) almost never were: they sit inside longer lines, which is discussion. So a phrase
is a whole danmu of up to 12 characters that at least 3 different people send, in at least
2 videos, and that at least half of the people who use it at all send on its own (a danmu
that many send on their own, like 这怎么翻的, doesn't count as using 怎么翻的). A danmu
that repeats itself counts once (正义必胜正义必胜 is 正义必胜, 阿一古！！！ is 阿一古), and so
does a piece said three times or more in a row inside it (blg加油加油加油 is blg加油,
4848484848 is 48), and one with a mood word at its end (怎么翻的 and 怎么翻). Digits only (666), English words
(nice) and single characters don't count. Variants of one pattern, like 千言万语感谢现役 and
千言万语赶紧退役, or 我们是冠军 and 我们是路边, are listed together under the one most
people send. A slang word people only ever write inside longer lines isn't found this way.

**Sentence templates and copypasta.** Many memes aren't one phrase. A sentence template is
a line with a space people put different words in: 我们是冠军, 我们是区 and 我们是路边 are
「我们是XX」, and 高手不赢第一把, 高手不赢前三把 and 高手不赢第一局 are 「高手不赢XX」. The bot
grows templates from the phrases it lists and the memes it knows: XX is a name or a word of
letters anywhere in a line, or 1 to 4 characters at its start or its end. A template needs
at least 3 fills that 2 people or more send each, at least 2 of them new (not learned,
turned down or everyday), sent by at least 3 people and 30% of its people, and by more
people than its lines you turned down (bin哥加油 and 李哥加油 make 「XX哥加油」 a template
you'd turn down too). Its most sent line must have under 60% of its people (保持质疑 next to
保持警惕 and 保持冷静 is one meme next to everyday Chinese), fills of one character under
half (老霸道了 and 老霸到了 is one meme written with another character), and names under
half (超威同意了 and chovy同意了 are one meme, listed with its variants). A character that
75% of its people have next to XX goes into the template, unless that leaves most of them a
single character (今天也要赢, 明天也要赢, 后天也要赢 and 一起赢 make 「XX也要赢」, not 「XX赢」
or 「XX天也要赢」); when one of its lines is then the template alone, it is a phrase with
words added (塞拉斯, ban塞拉斯, 小心塞拉斯). Last, at least 35% of the people who write its own words at
all must send them as a whole line on it: 这么XX and 还是XX are just Chinese, written in all
sorts of lines. A template learned already (the template of a meme's use, or a learned
line with a name in it as XX: 三叔不同意 is 「XX不同意」) or turned down as a whole isn't
listed, and the lines on a template are listed with it (its `fills`), not on their own.
Copypasta is a long text, 13 characters or more, that at least 5 people send word for word
or a little changed (翻过这座山，他们就会听到你的故事; 斩断昔日旧枷锁 and 抛开昔日旧枷锁), in
at least 2 videos, with its most sent version sent by 2 people or more (lines that only
look alike, like a date and a time, aren't copied); or that 2 people write in comments, in
any video and not word for word, since long sentences are copied and changed there (就怕ig来个大的……
and 就怕tes来个大的……), up to 5 a game. On the Worlds weeks of danmu (879,067
lines from LoL and Valorant videos and live rooms) the bot listed 4 LoL templates (「刚来XX」:
刚来几比几了, 刚来哪边是好的, 刚来谁是好人 ...), 3 Valorant ones (「惊天XX」) and 10 LoL
copypasta (每一把都当最后一把，然后就也不要怕输: 77 people, 8 videos), next to the phrases, in
117 seconds instead of 101.

**How new.** Each phrase's share of the people writing in the last 7 days is compared with
its share before that: `new` (nobody sent it before), `rising` (at least 3 times as common),
`older` (3 times rarer now) or `steady`, and only by more than chance. `steady` also needs
enough lines on both sides to show a change: when too few people would have sent it on one
side, had it been as common there, it is a `first look` (a phrase only a handful of people
send yet), or `older` when it was more common before (most of a game's danmu are old). The first run has nothing to compare
with, so it also reads as many older videos (posted 30 to 90 days ago) to learn what
people were already saying; after that, each run's lines become the next runs' "before".
Phrases already learned or turned down, everyday ones in
`memelearner/data/surf_common.txt`, your app's words (`--known`) and players' nicknames on
their own (chooovy, see below) are left out.

**Players' nicknames.** Danmu call players by nicknames the model often doesn't know:
Chovy is 超威, 大超 or chooovy, Canyon is 三叔. `memelearner/data/nicknames.txt` says who
each one is, and you can edit it in Notepad, one player a line:

```
Chovy = 超威, 大超, chooovy
Canyon = 三叔, 三姆斯
```

The player is on the left of `=`, the nicknames on the right, apart by commas (`,` `，` `、`
or spaces); the player's own ID counts as one, and `#` starts a note. Case and width don't
matter, nor how many times a letter is written (chooooovy is chovy). A team works the same
way (`IG = 埃及`). A line the bot can't read, or a nickname given to two players, stops it
with the line's number.

**Variants of one meme.** 超威同意了, chovy同意了, 大超同意了 and 三叔不同意 are one meme,
「XX同意了」, and 超威今年真不一样了 and 真不一样了 another, 「XX今年真不一样了」.
`memelearner/variants.py` tells them: two phrases are the same meme when they are the same
once these differences are taken away:

- **who**: a name from the nickname table, or any word in letters (ruler, kiin), is just
  someone, XX. So is a Chinese name of two or three characters that isn't in the table
  (兰子同意了), where at least two other names go in the same place, unless far more
  people send it than any of those (正义必胜 is a meme of its own, not ig必胜 with 正义).
  A phrase has one such name, in the place the most names go: 多兰同意了 is 多兰 in
  XX同意了, so it isn't 同意 in 多兰XX (多兰mvp, 多兰nb) as well.
- **left out**: one or two parts of one are left out (真不一样了 is 超威今年真不一样了
  without 超威今年), keeping at least 2 characters that aren't names and leaving out at
  most 2 others besides names (感谢多兰 isn't 千言万语感谢多兰). Two characters alone need
  a name with them for that: wei发狂了 is 发狂了, but 退役 isn't 感谢退役.
- **turned around**: 不 or 没 added (三叔不同意).
- **written longer**: a character written more than once in a row (同意意意了, chooooovy,
  ggg and gg), and mood words at the end. 啊 anywhere else is 阿 (啊一占 is 阿一占).
- **other order**: the same characters in another order, at least 4 of them besides names
  (我先来怎么翻的 is 我先翻怎么来的, 关闭得分通道 is 得分通道关闭).
- **same word**: 不要 is 别 (不要狐狸 is 别狐狸).
- **traditional characters**: 領會員 is 领会员 (`memelearner/data/t2s.txt`, from OpenCC).
- **a typo**: one character for another that sounds the same, in phrases with at least 3
  characters besides names (零会员 is 领会员; `memelearner/data/pinyin.txt`, from
  pinyin-data, today's readings). Tones don't count.
- **you said so**: the ways of writing one meme on one line of
  `memelearner/data/same_memes.txt` (below).

Anything else keeps them apart: 我们是冠军 and 我们是路边, or 目前不知道怎么赢 and
目前不知道怎么输, mean different things (赢 and 输 don't sound the same, and 路边 is two
characters for two others). A phrase that is only a name or a word in letters
(ggg) is nobody's variant. Every phrase in a group shares at least 2 characters that
aren't names with its most sent one: a phrase with two memes in it (阿一古加油, ig加油必胜)
doesn't make them one. Ways of writing you list in `same_memes.txt` go together anyway
(大的要来了 = 要来力 puts 大的来了 with 要来力 too). Each group is named by its most sent phrase that has a name, with
the name as XX, when at least half as many send it as the most sent one
(「XX今年真不一样了」); else by the most sent one (让二追三).

Some ways of writing one meme follow no rule: 41翻 and 41上 (41 sounds like 世一), or
好多区 and 区区. `memelearner/data/same_memes.txt` lists them, and you can edit it in
Notepad, one meme a line, its ways of writing apart by `=`:

```
41翻 = 41上 = 41中
大的要来了 = 要来力
```

`#` starts a note. Lines with a phrase in common are one meme (`41上 = 41中` on another
line puts 41中 with 41翻 too), and a name in a line stands for anyone, as in the rules
above (`超威同意了 = 超威点头了` puts 三叔同意了 with 三叔点头了). A line with only one
phrase on it stops the bot with the line's number.

The bot finds, judges and learns a meme as one group: the candidate is its most sent
phrase, with the others as its `variants`; the judge sees them all, with who the names in
them are; the report shows it as one row, so you decide once; and `memes.json` keeps it as
one entry with its `variants`. A new variant of a learned meme (ruler同意了, once
超威同意了 is learned; chovy这把同意了 on its skeleton; 水杯翻了 on a template learned with
other words in XX, 「XX翻了」) says so in the report, and Add puts it into that meme. A meme found
as more than one candidate is still one row: the same phrase in two games' danmu (笑嘻了
in LoL's and in Valorant's, which says so under it), two new variants of one learned meme
(多兰好兄弟 and 兰子好兄弟 of 好兄弟), or two candidates the rules above put together; the
likeliest one shows it, and the others are its variants.

**Finding a learned meme in a line.** A meme is more than its phrase: people fill it in
(千言万语，感谢兰子), say it with a name of their own (chovy这把同意了), write it five ways
in one line (41中，41上，41教，41翻，41评), or put an everyday word that is a meme into an
everyday sentence (所以还是要多读书). `memelearner/skeletons.py` finds a learned meme in a
whole line by its **skeletons**: the words that stay the same, in order, with XX where
something goes. A meme's skeletons are its phrase and variants as they are, and the
template of its use (「千言万语感谢XX」, see When and how memes are said) when they fit it;
`memes.json` may give them itself (`"skeletons": ["XX同意了", "XX不同意"]`, with what the
slot takes: `"slot": "谁"`, a player, team or champion; `位置`, a position; `按键`, a key;
`词`, only the words it was seen with). Each meme found says how sure that is:

| `how` | 中文 | when |
|---|---|---|
| `whole` | 整句 | the line is the meme, or the meme again and again: 千言万语，感谢兰子, 警钟长鸣警钟长鸣 |
| `pattern` | 句式 | on its template, with what the slot takes: chovy这把同意了, 让我们把光借给IG吧 |
| `inside` | 句中 | in a longer line: 下雨了阿一古 |
| `copypasta` | 长文案 | most of a long meme (13 characters or more) in order, a few characters changed |
| `context` | 要看上下文 | an everyday word in a longer line (`"wordlike": true` in memes.json: 读书; or, when you didn't say, a `plain_share` of 0.25 or more from the judge), or a template filled with what it doesn't take (好吃 on 「好XX」): `find()` leaves these out unless `unsure=True` |

Where memes overlap, the longest wins: 千言万语，感谢退役 is 千言万语感谢退役, not 千言万语 and
退役 too. Case, width, traditional characters, stickers ([doge]) and a letter typed more
times (chooooovy, gggggg) don't matter. Spaces and punctuation may come between a meme's
parts (千言万语，感谢现役), and inside its words only where both sides keep 2 characters:
早上好，兄弟们 isn't 好兄弟. A meme in letters is a whole word (yyds isn't in yydsx). A
template with a single character of its own (「XX出」, 「好XX」) must have it where a part of
the line starts or ends: 这把TheShy出了 is 「XX出」, bin出装了 isn't. Nothing in a slot ends
with 不 or 没 (三叔不同意 is 「XX同意了」 turned around), and a word or two may come after a
name only before two characters or more of the meme, in one part of the line
(chovy这把同意了, not 多兰0输出). A mood word at a meme's end may be left out where another
comes or the part ends (超威同意吗), and a phrase you turned down is never a meme's part of
a line though a template fits it (恭喜blg on 「恭喜XX」). `py -m memelearner find "..."`
shows how each meme was found; `--unsure` adds the ones that may be.

**Putting the old memes together.** The memes learned before skeletons were learned one
phrase at a time, so `memes.json` may hold one meme as several (wei出, 兰出 and 尺出 are all
「XX出」), a meme made from another doesn't say which (我们是路边, from 我们是冠军), a
template may take what you turned down (「恭喜XX」, though 恭喜blg isn't a meme), phrases
turned down one by one share a pattern (ig加油, blg加油 ...), and nothing says which memes
are everyday words. `py -m memelearner regroup` (or `合并旧梗.bat`) finds these, asks the
model what it proposes for each, then opens a page with every proposal, its reasons and an
empty choice:

| Proposal | Found by | Your choices, and what 完成 writes |
|---|---|---|
| memes that may go together, under the one the others come from (the head) | the same template, one on another's template, learned as made from another (`source`), the same with words added or a few characters changed, a meaning that names another | **并进 X**: one meme (its variants, notes and examples join X's); **分支**: another meme in the head's family (`"family"`); **不相干**: `"apart"` on both, so they aren't proposed together again |
| a template too wide | phrases you turned down fit it with a name in XX | **只认学过的写法**: the use has no template any more; **XX 放谁都算**: those phrases are its variants now |
| a pattern turned down | 3 phrases or more you turned down, one pattern with a name in XX | **整个句式都不要**: `"XX加油"` in `"rejected"`, and the bot lists no phrase on it again; **只拒这几个**: nothing, and it isn't proposed again |
| an everyday word | the model says so | **是日常词** / **不是**: `"wordlike"`: in a longer line it only counts with `unsure=True` |

Nothing is chosen for you; every choice is saved as you make it, and what you leave is
proposed again next time. The model groups each set by meaning (one meme, a branch with
another meaning, or unrelated), with judge's model (`--model`); without one (`--no-model`,
or none can be reached) the bot proposes from the reasons alone, and asks nothing about
everyday words. Its answers are kept in the cache folder, so the page opens again without
asking. `--json` prints the proposals instead. The code is in `memelearner/regroup.py`.

**Finding videos.** Bilibili asks a visitor's search for a captcha more often than not,
and the bot never solves captchas, so it finds videos the way a viewer does: in the related
videos shown beside a video. For each game it starts from a few seed videos, follows the
related videos to the newest busy ones whose titles name the game, and next time carries on
from what it read, so seeds are only needed to get going. It still tries the search once a
run and uses it when Bilibili answers. Each game's title words and seed links are in
`memelearner/data/surf_sources.json`: add teams, players or tournaments to the words to
catch more videos, and a link to a recent video (a BV link or a b23.tv share link) to the
seeds when a game runs dry. The bot says when it found nothing for a game.

The 30 phrases with the most people for each game, with up to 8 example lines each (lines
that use it inside something longer first) and the videos they came from, are saved to
`memelearner/.cache/surf/candidates.json` for `py -m memelearner candidates`.

## Live rooms

A live stream's danmu show new memes as they start, before they reach the replays. The bot
can record a live room the way a viewer who isn't logged in sees it, for hours, on its own:

```
py -m memelearner live https://live.bilibili.com/6 --until 22:55   # record until 10:55 pm
py -m memelearner live 6 --hours 3                                 # ... or for 3 hours
py -m memelearner live-phrases                 # the phrases in the last day's recording, new first
py -m memelearner live-phrases --all           # every recording together
py -m memelearner live-report                  # live-phrases, judge, explain, then the report
```

`live` never logs in and never sends anything. It joins the room's danmu feed like the
live page does (a WebSocket, a heartbeat every 30 seconds), joins again by itself when the
connection drops, keeps Windows awake, and stops at `--until` (this computer's clock), after
`--hours` or on Ctrl+C. Each danmu goes to `memelearner/.cache/surf/live/ROOM-DATE-TIME.jsonl`
as it comes, and the room, the counts and the first messages as Bilibili sent them (with who
sent them blanked) to a `.json` beside it. It prints a status line a minute.

**Who sent it.** On the first real run (room 6, 7 November 2026) a visitor got each sender's
account number and name in full. The bot keeps neither: as for a replay, it keeps a short hash
of the crc32 of the account number (the code a replay's danmu carry), so people are counted
the same way in both. If Bilibili hides them from visitors again (张***, account 0), each
danmu still carries that crc32. After 100 danmu it says whether the codes came; without them,
senders are guessed from the hidden name, fan medal and level, and the people counts are
rough. Danmu Bilibili sends for gifts and lotteries, and stickers,
are marked and not counted; combos (他们都在说 正义必胜 x120) are kept beside them.

**What counts as a video.** A phrase must be sent in at least 2 videos, so one moment's
spam doesn't count. In a recording each hour counts as a video (about a game and its break;
`--slice 30` for half hours), so a phrase has to come back in a later hour.

`live-phrases` takes the last day's recording (all of it, if the recorder was started
again) and compares it with everything read before it began: the replays of
the same game and earlier recordings. `new` means nobody sent it there. It lists the new,
rising and first-look phrases (at least 5 people each, `--people`), then the 10 most sent old
ones, and saves them as the candidates, so `judge` and `compare` work on them; `learn
--no-fetch` lists the usual ones again. The recordings are part of what the bot has read
from then on, so the judge sees their lines too, and `learn` counts them with the last 7 days.

`live-report` does the rest of a recording in one go: `live-phrases` (with the same
options), `judge`, `explain` for the memes that need it most, and then the report in your
browser (see [The report](#the-report)).

## The judge

The bot only counts, so it lists cheers (ig加油) and everyday words (笑死) beside the memes.
An AI model looks through the candidates first: is each a meme, a name (a team, a
player, a champion), a game word (a role, a seed) or an everyday word, and what does a
meme mean?

```
py -m memelearner judge             # judge what the last run found (seconds per phrase)
py surf.py --judge                  # read Bilibili, then judge what it found
py -m memelearner watching          # what the model wasn't sure of yet
py -m memelearner judge --again     # judge everything again, say with another model
```

A sentence template (「我们是XX」) is judged whole: the model is shown the lines on it, what
people put where XX is and how many send each (`fills`), and says what the template means
and what goes in it. Copypasta is judged from its copies, and an ad, a time or a text copied
from the news isn't a meme. For every meme the model also says `when` it is the meme and
when it is only its words (「恭喜XX」 sent before a team has won is mocking; after, it is
just congratulations), or "" when it always is.

**Everyday words that are memes too.** 读书 is a meme in 建议主播多读书 and only a word in
所以还是要多读书. So once the model has written a meme's meaning, every longer line it was
judged on gets a label, from the blind test's question (asked apart for the lines the
meaning was written from, so the test stays blind): the line uses the meme (`meme`), its
words (`plain`; a name, when it has no literal meaning) or the model can't tell (`unsure`).
`plain_share` is the share of the lines labeled either way that use its words, with at
least 4 of them and a literal meaning. From 0.25 on, it is an everyday word too
(`wordlike`): the lines that use its words then don't count against its meaning in the
blind test, which must fit the others. The model writes the meaning only from the lines
that use the meme. `accept` and the report keep only those lines as its examples (and the
lines that are just the meme), and put `meme_when` and `plain_share` into memes.json, where
a `plain_share` of 0.25 or more makes `find()` take it as an everyday word, unless you said
it isn't (`"wordlike": false`).

Each line the model is shown, in both questions, comes with its moment (当时) when the bot
knows where in a video or a live recording it was sent: how many people sent the meme as a
whole line within 30 seconds of it, and how many a minute usually do there
(前后30秒有146个人整句发它；这段直播里平时每分钟25.4个人). People send a meme in waves when
something happens; a line in a wave far bigger than usual uses the meme even when it says
more (下雨了 among many 下雨了 and 阿一古), and everyday Chinese doesn't come in waves. A
comment has no moment, nor does a video's danmu read before the bot kept its second.

**Which model.** By default it asks deepseek-flash (DeepSeek-V4.1-Flash), one of DeepSeek's
online models, which are far bigger than a model that fits on a graphics card. Of five
models compared on the 60 phrases of a real run, it scored best (see Picking a model
below). It needs an API key:

1. Make an account on [DeepSeek's platform](https://platform.deepseek.com), top it up (a few
   dollars go a long way, see below) and create an API key.
2. Put the key in an environment variable on your computer, never in a file in this folder,
   which could end up on GitHub: run `setx DEEPSEEK_API_KEY sk-...` once, then open a new
   terminal.

When DeepSeek can't be reached (no internet, no key, a key it refuses, or no balance left),
the judge switches by itself to qwen3:14b, the best of the compared models that runs on this
computer, and says so: the run ends with which model judged, and `candidates` marks the
verdicts a model other than the default gave ("judged by qwen3:14b"). Once DeepSeek can be
reached again, it judges those phrases again. For that, have
[Ollama](https://ollama.com) running and run `ollama pull qwen3:14b` once; without it, a
judge run that can't reach DeepSeek stops and says why.

Another model: add `--model deepseek/deepseek-v4-pro` (DeepSeek-V4-Pro: bigger, about 4 times
the price), or a model on this computer through Ollama, like `--model qwen3:14b`. A local
model is free and works offline, but it knows far less slang. The `MEMELEARNER_MODEL`
environment variable changes the default.

The judge sends DeepSeek the lines and video titles it shows the model, never who sent
them, and asks without DeepSeek's "thinking", which is slower and costs more. `explain`
sends it what it read of each explainer video: the title, description, tags, subtitles or
what Whisper heard, and some hot comments and danmu, again never who wrote them. Judging the
60 phrases of a run takes about 100 answers and 60,000 tokens: about 1.3 US cents with
Flash and 5 with Pro at full price (2026-11-02). The prices are on DeepSeek's site, and they
halve outside 9:00-12:00 and 14:00-18:00 Beijing time on weekdays. The judge says how many
tokens it used.

**Picking a model.** `compare` judges the same phrases with several models, from the same
lines, and writes each phrase with every model's verdict to
`memelearner/.cache/surf/compare.md`, to read side by side. The verdicts `judge` keeps don't
change. The models are asked one after another, so Ollama loads each once. While it runs
(and while `judge` runs) Windows doesn't go to sleep, and it saves after every phrase: if a
comparison stops anyway, run the same command with `--add` and it carries on where it stopped.

```
py -m memelearner compare deepseek-r1:14b qwen3:14b qwen3.5:9b
py -m memelearner compare deepseek/deepseek-flash --add   # add a model to the last comparison
py -m memelearner compare qwen3:14b deepseek/deepseek-flash --top 10   # each game's 10 best
```

The comparison behind the default (2026-11-02): five models judged the 60 phrases of a run
(LoL and Valorant), and each answer was marked by hand on 59 of them (nobody was sure what
屏蔽w is): right (1 point: the right kind of phrase, and for a meme the right meaning), half
right (½: the right kind, the meaning partly wrong), a meme without a meaning (½: called a
meme, but with no meaning, or one the blind test threw out), no point (0: it couldn't tell
the kind) and wrong (−1: the wrong kind, or a wrong meaning).

| Model | Points | Without the ½ for a meme without a meaning | Right | Wrong |
|---|--:|--:|--:|--:|
| deepseek-flash | 49 | 46.5 | 43 | 1 |
| deepseek-v4-pro | 44.5 | 39 | 36 | 1 |
| qwen3:14b | 22.5 | 8 | 14 | 9 |
| qwen3.5:9b | 21 | −2 | 3 | 5 |
| deepseek-r1:14b | 3.5 | −3.5 | 12 | 21 |

The local models filed memes like 阿一古 and 得分通道关闭 as names or game words, and
qwen3.5:9b said "meaning unknown" for 45 of the 60 phrases.

**Why trust it.** A model only knows the memes from before it was trained, and memes change
faster than that, so the judge never goes by what the model remembers:

- It takes up to 16 different lines that use the phrase from what the bot read: first up
  to 4 where people explain it (出自…, 谐音…, 阿一古的意思是…; questions like 是什么梗 and
  opinions like 我的意思是 don't count), then the others that say more than the phrase
  (主播又在阿一古了), then a few that are just the phrase. The model gets the explaining
  lines, half of the other longer lines (all of them when there are too few to test on), a
  few short ones, how many people send it on its own, its variants with how many send each,
  its pattern (XX同意了), the names in it with who they are by the nickname table (三叔 =
  Canyon), and the titles of its videos. It says what kind of phrase it is and, for a meme,
  writes what it means there, only from what it got, or no meaning when it can't tell; for
  a meme with variants, what the meme means, not one player's version of it.
- It also gets what you taught the bot before: up to 5 learned memes that look like the
  phrase, with their meanings and your notes, and up to 3 phrases you turned down that look
  like it, with your reasons. Two phrases look alike when a pattern in your notes fits the
  phrase (your note on wei出 has "X出", which kanavi出 fits), or when they share a piece
  (同意了, 加油), the longest first (`related()` in meanings.py); a learned meme it is a
  variant of comes first, marked `same`. So a variant of a learned meme is explained the
  way your notes say, and a cheer like the ones you turned down (blg加油, after ig加油) is
  likely no meme either: you don't correct the same mistake twice. When that changes (a
  meme like it learned, a meaning or note of yours changed, a phrase like it turned down,
  or a nickname in it added to the table), the next `judge` judges the phrase again.
- For a meme made from another one (我们是路边 from 我们是冠军, 千言万语感谢多兰 from
  千言万语感谢现役), it says which one: its **source**, from what it was shown (the learned
  memes, the videos, the lines, and up to 3 phrases of the same run on its template that
  are another meme, `alike`), never one it makes up; a variant of the meme itself is no
  source. It also says how it knows, and the bot checks that: `video`, `explanation` or
  `learned` only when a video, a line, or a learned meme's meaning or your notes name that
  source (your note on 我们是冠军 saying 我们是路边 comes from it counts too); else it is a
  `guess`. When you write in the report where it comes from, that is its source (`note`).
- Then a blind test: a second question, which never saw those lines, gets the other longer
  lines and two meanings, the model's and the literal one, and says which one each line
  means. The meaning passes when at least 2 lines, and three quarters of the lines that
  picked a meaning, pick it (for an everyday word, of the lines that don't use its words:
  see Everyday words that are memes too above). The test only runs with at least 4 lines
  to test on: on the real run, tests on 2 or 3 lines threw out more right meanings than
  wrong ones.
- Many memes are only ever sent on their own, so few lines show what they mean. When fewer
  than 8 lines say more than the phrase (so fewer than 4 would be left to test on), its
  meaning isn't tested: the verdict is "untested". If some lines explain it, or a video
  does (see Videos that explain memes), the meaning comes from them, and `candidates`
  shows one of them. If none does, the meaning is only the
  model's guess: it is shown as one, and `accept` doesn't take it, so give the meaning
  yourself with `--meaning`.
- What the model can't tell, or a meaning that doesn't pass, goes on the watching list.
  Untested and watching phrases are judged again once 50% more people send them.

So "meme" means the meaning fits real lines it wasn't written from. Names, game words and
everyday words come out as "not a meme". The judge never learns or turns down anything
itself: you do, with `accept` and `reject`. Verdicts are kept in
`memelearner/.cache/surf/judge.json`, so a phrase is only asked about again when there's
more to go on.

It doesn't look phrases up in online encyclopedias. The first version did, but on a real
run 萌娘百科 refused programs that aren't logged in, and 维基百科's search found unrelated
pages (奥拉夫 led to Olaf Scholz), which misled the model more than they helped. Videos made
to explain a meme work better: see the next part.

## Videos and web pages that explain memes

Bilibili is full of videos made to explain new memes (阿一古是什么梗？), and wikis and Q&A
sites have pages that do. They say what a meme means and where it comes from, which the
danmu rarely do: most memes are sent on their own. So the bot reads them for the memes the
judge found, and the judge goes by what they say:

```
py -m memelearner explain                    # the 10 memes whose meaning is least sure
py -m memelearner explain 阿一古 怎么翻的      # only these
py -m memelearner explain 阿一古 --video https://b23.tv/xxxx   # this video explains it
py surf.py --explain                         # read Bilibili, judge, read explainers, judge again
```

A sentence template (人类XX) isn't looked up: no title names it the way it is written, so
the judge goes by its lines and by what people put in XX instead.

For each phrase it:

1. **Finds** videos whose titles name the phrase (or a variant). They come from the links
   you give, from the explainer videos (是什么梗, 什么意思, 出处, 由来 ...) the bot saw in
   related-video lists and collections (合集): the collector's lists, and the ones beside
   every explainer it reads, which a visitor gets without a captcha; an uploader who
   explains memes often keeps hundreds of them in one collection. They also come from
   Bilibili's own search for "阿一古是什么梗", asked at its old address, which answered a
   visitor without a captcha for 26 phrases of 26 in the explain test on Hao's PC
   (2026-11-23), where the newer, signed one wanted a captcha every time; after a captcha
   it isn't asked again in that run (the bot never solves captchas). And from a search
   engine's results for "阿一古是什么梗 site:bilibili.com" (Bing, or DuckDuckGo or Baidu
   when Bing doesn't answer: `memelearner/web.py`; only Bilibili's pages, as many memes
   come from there and pages elsewhere were often about something else of the same name,
   like 汽车人 in the manga 刃牙). Both searches happen for each phrase at most once a
   week. Titles made to explain one phrase are read first, then titles with a game word
   (for a search result, its zone and tags count too), then the rest. When no video names
   a meme the judge says comes from another one (see Where a meme comes from), it looks
   the same way for videos about that one: 千言万语感谢现役是什么梗 for 千言万语感谢多兰,
   超威同意了 for the pattern XX同意了.
2. **Reads** them, each video once, as any visitor who isn't logged in sees them: the page
   (title, description, tags, zone, the subtitles a visitor gets, related videos), the hot
   comments and the danmu. That is 3 or 4 requests, 5 to 7 seconds apart. A video that
   isn't about games or esports is skipped: none of its title, description, tags, zone or
   what it says has a game word (游戏, 电竞, 英雄联盟, LPL, 打野 ..., or a player in the
   nickname table; the phrase itself doesn't count). It is written down with why, and not
   read again. It goes on until 2 videos about games are summed up, reading 6 at most. A
   video from a link you give is always summed up.
3. **Hears** a video when it has no subtitles, if Whisper is installed (see below): it saves
   the smallest audio stream (about half a megabyte a minute, only for videos up to 10
   minutes), a Whisper model on this computer writes down what is said, and the audio is
   deleted. Nothing is uploaded anywhere.
4. **Sums up** each video with the judge's model (qwen3:14b when DeepSeek can't be
   reached, as for the judge): does it explain the phrase, what does it say the phrase
   means and where it comes from, and a line quoted from it (a quote that isn't in the
   video is dropped). The model is told to write only what the video says.
5. **Reads Bilibili's other pages** when no video explains the phrase: up to 3 of the
   articles and posts the search engine found on Bilibili whose titles name it, the ones
   asking what it means (是什么梗) first; for the rest, the search results' snippets. Only
   the lines around the phrase go to the model, which sums them up as it does a video, names
   the page it went by and quotes it (a quote that page doesn't contain is dropped). A page
   that isn't about games is skipped and written down, as a video is.
6. **Reads the wikis** only when nothing on Bilibili explains it either: 萌娘百科's entry
   for it (the page its mobile site's search goes to; its API wants a login since November
   2026), 百度百科's and what 小鸡词典's search page shows, each only when its title names
   the phrase and it is about games (百度百科's 汽车人 is the Transformers). They are summed
   up the same way. A page may still be about something else of the same name, so the
   model is told which game the phrase is from. 小鸡词典's own API wants an encrypted header
   that only its page makes; the bot doesn't make one, so it only reads what anyone sees
   there.
7. **Judges again** the phrases a video or a page explains: the model gets their summaries
   beside the danmu, and a meaning a video or a page backs isn't only a guess any more, so
   `accept` takes it. `candidates` shows which video or page it came from, and the report
   links every video and page that explains it, to check it by. A video about where a meme
   comes from shows the model that source, marked as such, but doesn't back the meme's own
   meaning.

What it read stays in `memelearner/.cache/surf/explainers.json` and `explainers/`. A phrase
nothing explains is looked up again after a week, or at the next run when its search was
made before the bot searched only Bilibili; `--again` looks up everything again. A site
that wants a captcha, refuses the bot (HTTP 403, 412, 429) or can't be reached twice is left
alone for the rest of the run; there are a few seconds between two requests to the same site.

Which search engines and wikis answer depends on where your computer is, so you can try them:

```
py -m memelearner sources 阿一古 正义必胜 --explain   # look them up as explain does, then ask each one
py -m memelearner sources --file phrases.txt --raw   # phrases one a line; keep every page as it came
```

With `--explain` they are looked up first, so that the search engines' patience goes to
explain: asking every place about 18 phrases first, Baidu wanted a captcha after 11 of them
(2026-11-23), and explain then got nothing from it.

It writes what each place found to `.cache/surf/sources/` (`--out` for another folder):
`sources.md` to read, beside what `memes.json` says the learned ones mean, with a link to
every video and page used and every one skipped (and why), and how each video was found
(Bilibili's search, a search engine, the videos beside another one, a collection),
`sources.json`, and `links.json`, the Bilibili videos found for each phrase.

**Hearing the videos (optional).** Most explainer videos are spoken, and Bilibili only gives
its AI subtitles to logged-in viewers, which the bot never is. To hear them, install Whisper:

```
py -m pip install faster-whisper
py -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12   # to use the graphics card
```

The first video heard downloads the Whisper model, `large-v3-turbo` (about 1.6 GB), into
`memelearner/.cache/whisper`. It uses the graphics card when it can, else the processor (a
few times slower). Set `MEMELEARNER_WHISPER` for another model (`medium`, `small`), or add
`--no-audio` to read only the pages, comments and danmu. Without Whisper, that's all it does.

**Why not BiliNote or SummifyAI.** Both (MIT) turn one video you give them into notes, and
neither finds the videos for a phrase. BiliNote is a whole app (web pages, a database, a
desktop client) that reads Bilibili's subtitles with a logged-in viewer's cookie and
downloads with yt-dlp and ffmpeg; SummifyAI needs PyTorch and an online model. The bot does
what they do for audio, with the same Whisper engine as BiliNote, and stays free of extra
packages unless you want it to hear.

## The report

`report` shows the last run's phrases and the judge's answers as one table in your browser,
like the meme reports in Claude Docs, and learns what you decide there:

```
py -m memelearner report          # the last run's phrases (learn or live-phrases), judged
py -m memelearner live-report     # the last live recording: live-phrases, judge, explain, report
```

One row per meme, the likeliest memes first (a meaning that passed its blind test, then
one that lines, videos or web pages explain, the other memes, what the model couldn't tell, and last
names, game words and everyday words): its pattern and the way most people write it
(「XX同意了」, 超威同意了), how many people sent that on its own, two lines that use it, and
the model's answer (its kind and meaning, marked when it is only a guess or failed its
test). Under it are its variants, with how many people sent each, and who the names in
them are (Chovy = 超威、chovy、大超); click a variant that isn't this meme to keep it out
of it (click again to take that back). A row that is a new variant of a learned meme says
which one, and a meme made from another one says where it comes from (来源：「我们是冠军」),
found (a video, a web page, a line or a learned meme says so) or only guessed. Under each
meme's meaning, 解释来源 says where it comes from: the video or web page that explains it
(with its link), a line explaining it (观众弹幕里的解释), the learned meme it is, or else the
model (模型猜的, or 模型猜的，盲测通过 when it passed its blind test); 没查到解释 marks a
meme the bot looked up and found nothing that explains.

A sentence template the bot found (「我们是XX」) is one row too: under it, as buttons, what
people put in XX, with how many sent each (冠军 9, 路边 6, 马桶 4), and what you learned or
turned down on it before (以前定过的：谁（拒过）); click off what isn't this meme. A template
with a learned meme on it (「高手不赢XX」 with 高手不赢第一把) says so: Add learns it as a meme
of its own, and if it is the same meme, `regroup` proposes putting the two together.
Copypasta (a long line many people send) is one row with its other versions under it. You
fill in, once for the whole meme:

- **Mark**: how right the answer is: Correct, Half correct, Correct, no meaning, No point,
  Wrong, or I don't know.
- **Decision**: Add (learn it), Not a meme (never list it again) or Not sure yet (next time).
- **My meaning**: what the model's meaning leaves out or gets wrong, a whole meaning,
  that it is the same meme as a learned one (和超威同意了是同一个梗), or where it comes from
  (”阿一古“的变体).

Every choice is saved as you make it, in `memelearner/.cache/surf/review.json`: close the
page or the window, and `report` opens it again as you left it. A Mark goes with the answer
it is on: when the phrase is judged again and the model says something else, its Mark is
empty again. Click **完成** when you're done. The bot then:

- learns the memes marked Add, each as one entry with its variants (not the ones you
  clicked out: those are kept as `apart`, so they aren't taken for it again), with the
  judge's meaning; with My meaning, the model merges the two into one whole meaning in
  which yours wins, as `accept --note` does. A meaning you marked Wrong isn't used, nor a
  guess unless you marked it Correct or Half correct. Where it comes from is kept as its
  `source`: the one My meaning names (”阿一古“的变体, 来源于“搏至无憾”; not a pattern like
  “XX翻了”, nor another way of writing the meme), else one that was found, unless you
  marked the answer Wrong, or a guessed one when you marked it Correct or Half correct.
  Two memes never come from each other: of two guesses that would, neither is kept. A new
  variant of a learned meme goes into that meme, which keeps its meaning (merged with My
  meaning, if you wrote one).
- learns a template marked Add as one meme: under the line most people send of the ones
  you left on (我们是冠军), with the others as its variants, the template as its
  `skeletons` and what was put in XX as its `fills`; its `slot` is 谁 (anyone the bot knows
  by name goes in) when names are half of its people, else 词 (only the words it was seen
  with). The lines you clicked off go in its `apart`. A line on it later with a word it
  wasn't seen with (我们是饭桶) is a new variant of it in the report, for you to say.
- turns down the ones marked Not a meme, with their variants, and My meaning as the reason.
  The judge is shown it for phrases that look alike, so a cheer like ig加油 isn't taken for
  a meme again. A template marked Not a meme is turned down whole, as a pattern
  (`"rejected": {"我们是XX": {...}}`), so no line on it is listed again (ig加油 once is
  enough for blg加油 and 加油啊ig); if you clicked some of its lines off, only the others
  are turned down, one by one.
- leaves Not sure yet and the rest for the next report.
- scores the model from your Marks, as on the first scorecard: Correct 1, Half correct and
  Correct, no meaning ½, No point 0, Wrong −1, I don't know not counted; an answer counts
  once. It shows what it learned and the score on the page and in the window, and stops.
- keeps every row you decided or marked in the decision log, with what the model was asked
  and answered, and learns again which rows it may decide by itself (see
  [Learning how you decide](#learning-how-you-decide)).

Once it has learned from enough of your decisions, the bot decides the rows it is sure of
by itself: they are apart, folded under the table (机器人自己定了的 N 个), each with what it
decided and how likely it thinks you would decide the same. It goes by what the model said
about the phrase, also by the words of its reason: which of them come with what you add, and
which with what you turn down. Leave one and 完成 learns it as the bot decided, marked as the
bot's; choose a Decision and yours goes. A tenth of the rows it is sure of stay in the table
as spot checks, without what it would decide.

When no model can merge your notes (no internet and no Ollama), it learns nothing and says
so; your choices stay saved, so click 完成 again later. The page is served by the bot on this
computer only (127.0.0.1), through a link with a random token, so no other web page can
change your choices; `--port` picks the port, and `--no-browser` only prints the link.

`live-report` runs `live-phrases` (with its options), `judge`, `explain` for the 10 memes
that need it most (`--explain-top`, `--no-explain`, `--no-audio`) and then `report`; `--model`
is the model for all of it (deepseek-flash, with qwen3:14b standing in when it can't be
reached).

## Learning how you decide

Deciding every row yourself grows with every game the bot learns, so the bot learns from
your decisions (2026-12-19): the rules you judge by, and which rows it may decide by itself.

```
py -m memelearner exam              # what the judge said when you decided, beside your decisions
py -m memelearner exam build        # the exam: each phrase you decided, asked again
py -m memelearner exam run --model deepseek/deepseek-flash   # ask a model the exam
py -m memelearner exam compare      # the runs side by side, on the exam's test part
py -m memelearner exam data         # the exam's train part as lessons, to fine-tune a model
py -m memelearner skill             # the rules the judge goes by: check them on a page
py -m memelearner skill draft       # a model drafts more rules from your decisions
py -m memelearner sure              # which rows the bot may decide by itself, and how well
```

- **The decision log** (`memelearner/data/decisions.jsonl`, next to memes.json): every row
  you decided or marked in a report, with what the model was asked and answered, your
  Mark, Decision and note, and the meme as it was learned. Only the lines, never who sent
  them.
- **The exam**: each phrase you decided, asked again the way the judge asks now, without
  your decision in the question (not shown the meme it is). A fixed 30% of the phrases are
  its test part: the rules are learned from the others only, and scored on these.
  `exam run` asks a model twice, without the rules and with all of them (`--skill none`,
  `checked` or `all` for one; `--part test` for the test part only: the local models are
  slow). `--from DIR` takes verdicts from other cache folders too.
- **The skill**: rules in Chinese, each with phrases you added and turned down, drafted from
  your decisions and notes (`memelearner/data/skill.json`, and `skill.md` to read). On the
  page you say ok, change or drop to each, and add your own; the judge goes only by the ones
  you said ok to or changed.
- **The bot deciding**: a small model learned from your decisions (pure Python, nothing to
  install) says how likely you are to add a phrase. How far it may go is checked on your
  decisions too, each one by what the others teach, and in each game apart: it adds (only a
  meme whose meaning passed its test or is explained) or turns down by itself only where it
  decided as you did on 93% of 20 or more phrases of that game, so in a game you have
  decided little in yet, it asks you about everything. Templates, copypasta and phrases not
  judged yet always go to you. What it decides is marked in memes.json (`"by": "bot"`, or
  `"bot_variants"` for new ways of writing a meme you learned) and in the decision log, and
  is never learned from. When its recent spot checks are too often wrong, it gives you all
  the rows again as spot checks until they are right often enough.
- **Tieba**: `tools/tieba_test.py` (not part of the bot, not installed with it) reads a
  little of four LoL and Valorant forums without logging in, with aiotieba, to see what can
  be read and how many learned memes are in it.
- **Thousands of memes at once**: `tools/collect.py` (not part of the bot) collects memes
  from two encyclopedias and from what 18 Tieba forums say, so that there are enough to
  sort memes into kinds again and to teach a model once more. The plan, and how many are
  enough, is in [docs/COLLECT.md](docs/COLLECT.md) (Chinese).
- **A model of your own**: `exam data` writes the exam's train part as lessons
  (`surf/exam/train.jsonl`): each question as the judge asks it (with the rules you
  checked), and as its answer your decision in the judge's words, with your learned meaning
  for a meme. `tools/finetune.py` (not part of the bot: it needs PyTorch for CUDA and
  Unsloth, in a Python of its own) teaches them to Qwen3.5 4B or 9B with LoRA, makes a
  GGUF file with llama.cpp's converter and puts it into Ollama as `memejudge-4b` or
  `memejudge-9b`, so `exam run --model memejudge-9b --part test` scores it like any model.
  A 9B model in 16 bits needs about 22 GB: on a 16 GB card Unsloth's Block Swap keeps the
  layers that don't fit in system memory. `finetune-test.bat` does it all on Windows. It
  rehearses every step with a small untrained model first (a few minutes), and a run that
  stopped goes on from there the next time. The first round (2026-12-23) learned to say
  "meme" more often, not to tell memes apart better than deepseek-flash, so the bot doesn't
  use these models.

## When and how memes are said

The translator turns what you type into memes. The next step is a bot that says memes by
itself, from what is going on in a match, without being told what to say. For that it
must know more than what a meme means: in which moments people say it, in what tone, and
where a name goes in it. `uses` has the model write that for each learned meme, its
**use**, and opens a page to look through them:

```
py -m memelearner uses                # write the uses the memes need, then open the page
py -m memelearner uses --again        # write again every use the model wrote
py -m memelearner uses wei出 阿一古    # only these memes', written again
py -m memelearner uses --no-model     # only the page
py -m memelearner uses --no-page      # only the model
```

`梗的用法.bat` runs `uses`, to double-click. A use is kept in `memes.json` with the meme:

```json
"use": {"when": ["打得烂", "要输了"], "tone": "骂",
        "how": "选手打得很烂、一直送的时候，刷他的名字或外号加“出”骂他。",
        "template": "XX出", "who": "选手",
        "by": "deepseek/deepseek-flash", "of": "9c1d2e3f4a", "checked": false}
```

- `when`: the moments of a match it fits, the best first, from
  `memelearner/data/occasions.txt`: 秀了, 打得烂, 翻盘, 要输了, BP, 回看 (people who know
  the result watching again) and more. That table is yours to edit in Notepad, like the
  nickname table: one occasion a line, `打得烂 = 选手或战队失误、送人头`; the model goes by
  what the right side says.
- `tone`: 夸, 加油, 骂, 嘲讽, 反讽, 调侃, 惊叹, 无奈 or 起哄.
- `how`: when, about whom and how it's said, in one Chinese sentence.
- `template` and `who`: where a name goes (XX出, XX同意了, 把光借给XX), and what goes there:
  a player, a team, a champion, a position (41XX) or something else. Empty when no other
  name goes in it. A template learned whole in the report (`skeletons`: XX翻了) is its
  template, whatever the model writes, and `who` follows what its slot takes (a word: 别的).

The model gets the meme's meaning, English gloss, your notes, its variants, where it comes
from, a few of its lines, and the names in it with who they are (by the nickname table),
when it is the meme and when only its words (`meme_when`, the judge's: it picks the
occasions and writes how by it), whether it is an everyday word too, and its own skeleton
with what went in XX, and writes the use from those only, as the judge writes meanings. The bot keeps only what
fits: occasions of the table (at most 3), a tone and a who of the lists, a template that
is the meme, or one of its variants, with a name for XX (XX出 is wei出; XX进 isn't). A
use without an occasion or a sentence in Chinese is asked for once more, then left for the
next run. Only the memes that need a use are asked: the ones without one, and the ones
whose meaning, English gloss, notes, variants, source, `meme_when` or skeletons changed
since theirs was written (after `accept --note`, say), or none of whose occasions is in the
table any more. That is
about 200 answers for the 205 memes learned by 2026-11-24, a few cents with deepseek-flash;
the model and the fallback to qwen3:14b are the judge's (`--model` picks another).

The page lists every meme with its meaning (and when it is the meme) and use, the ones you
haven't looked at first.
Click an occasion to take it out, add one with + 场面, change the tone, how or the template
(XX 是… says what goes there), or tick 对 when it's right. Each change is saved in
`memes.json` at once, and makes the use **checked**: the model never writes a checked use
again, not even with `--again`, so what you fixed stays fixed. 只看没打勾的 hides the ones
you checked. Click 完成 when you're done, or close the window: nothing is lost. Like the
report, the page is only served to this computer, through a link with a random token.

Apps get the use with each meme (`memelearner.memes()`, `lookup()`, the `--json` output and
`memes.json`; `None` before it is written), and `memelearner.write_uses()` writes them from
Python.

## Saying memes by itself

With the uses written, the bot can say memes without being told what to say: you say what
is going on in a match, and it answers the way someone in the danmu who knows the memes
would, with the memes it learned only:

```
py -m memelearner say "TheShy 一级被抓，送了两个"         # a few lines that fit it
py -m memelearner say Chovy 又被单杀了 -n 3              # at most 3 (no quotes needed)
py -m memelearner say "EDG 残局一打三" --game valorant   # the game, when it isn't plain
py -m memelearner say "..." --json                      # for another program
py -m memelearner say                                   # the page: say and rate, many times
```

```
TheShy 一级被抓，送了两个  ->  打得烂、要输了 · 英雄联盟（LOL） · TheShy（选手）
  1. theshy出    （wei出，XX出）
  2. 阿一古，一级就送两个    （阿一古）
```

`说梗.bat` opens the page, to double-click. It takes a few seconds each time:

1. **Judge.** The model gets what you wrote and the occasions of `data/occasions.txt`, and
   says which occasions it is (up to 3), which game, and the players, teams, champions and
   positions in it. A name must be in what you wrote, and the nickname table adds the
   ones it knows there (大超 is Chovy) with their other nicknames.
2. **Pick.** The learned memes whose use has those occasions fit. Twelve of them are drawn
   by weight, so the same moment gets other memes next time: the best-fitting occasions
   weigh most, and a meme weighs more when it is about someone in the moment (阿一占 for
   TheShy: its meaning or how names him; such a meme may come even when its occasions
   don't fit), when its template takes a player or team and one is in it, and when you
   rated its lines funny in such moments; less when it was only seen in another game, when
   its template wants a name and nobody is in the moment, and when you said its lines were
   wrong in such moments.
3. **Write.** The model gets the moment, the names and their nicknames, and the memes
   drawn, each with its meaning, use, example lines, when it is the meme (`meme_when`), what
   went in XX of a template learned whole (`fills`), and the lines you rated (the funny ones
   to go by, the wrong ones not to). It writes short lines, each with another meme: as it
   is, or on its template with a name from the moment (theshy出 from wei出), or a word for a
   template that takes words: one it was seen with, or one of the moment. It may leave
   memes out that don't fit, so there may be fewer lines than you asked for.
4. **Check.** A line must say its meme: its phrase or a variant, or its template with a
   name for XX, found the way `find()` finds memes (spaces between its parts and a word or
   two after the name don't matter; an everyday word only counts as the whole line or on
   its template). When someone is in the moment, the name for a player, team or champion must
   be one of them or one of their nicknames (wei出 isn't about TheShy); else one the meme
   has itself. The same goes for a name where XX goes next to a meme said as it is: when
   Chovy is in the moment, 多兰好兄弟 doesn't pass for 好兄弟 (XX好兄弟). The bot knows a
   name there by the nickname table and by the names two learned memes or more put in
   their XX. A letter typed more times is the same meme (gggggg says ggg). At most 30
   characters, and each line another meme. The model is asked once
   more for the lines that don't pass, told why, and what still doesn't pass is left out
   (`rejected`, with why). So a line never has a meme the bot didn't learn.

On the page, type what's going on and click 出梗 as often as you like; each line shows the
meme it says and what that means. Rate a line **好笑** (funny) or **用错了** (wrong), click
again to take it back: it is kept at once in `memelearner/data/said.json`, with the moment
it was said in, and steps 2 and 3 go by your ratings from then on. Like the report, the page
is only served to this computer, through a link with a random token, and it only shows
lines: it never sends danmu.

`memelearner.say()` returns `{"situation", "when", "game", "names", "lines": [{"line",
"meme", "template", "name"}], "rejected", "drawn", "model", "spent", "why"}` (`why` says
why there are no lines, when there are none), and `memelearner.rate(said, index, rating)`
rates line `index` of it. The model and the fallback to qwen3:14b are the judge's; it writes
the lines a little more freely (temperature 1.0) than it judges, so they vary.

### While a live room is on

`live-say` does that by itself while you watch a match: it listens to a Bilibili live room's
danmu and, every 30 seconds, tells what is going on from them and says a few lines. The
translator's overlay window ([StupidTransilator](https://github.com/HHCreator/StupidTransilator))
shows the lines in its 梗 panel; click one to copy it, then send it yourself:

```
py -m memelearner live-say https://live.bilibili.com/6      # until you press Ctrl+C
py -m memelearner live-say 6 -n 5 --every 45 --until 22:55   # 5 lines every 45 seconds
py -m memelearner live-say 6 --game lol --port 8766          # the game, and where the lines go
```

`看直播出梗.bat` asks for the room, to double-click. Like `live`, it only reads (a visitor:
no login, nothing is sent), and the room's danmu are recorded in `surf/live/` as they come,
for finding phrases later. Every 30 seconds, when at least 8 danmu came from people since it
last looked (gifts and stickers don't count):

1. **Judge.** The model gets the room's title and the danmu of the last 45 seconds: each line
   once, with how many people sent it (下雨了 ×12), the most sent first; and the learned
   memes people are sending, found by their skeletons the way `find()` finds them, each with
   how many sent it (2 or more), what it means and when it is the meme (警钟长鸣 ×85 in one
   window of the 2026-11-08 recording). An everyday word in a longer line only counts there
   while 3 people or more send it as the whole line: a wave of it (合影 合影 BLG牛逼 while
   everyone sends 合影). It says in a sentence what is going on in the match, which
   occasions that is, the game and the names (a name must be in the danmu or the title). When the danmu don't tell (people say hello,
   talk about something else, send gifts), it says nothing that time.
2. **Steps 2 to 4 above,** for that sentence: 3 lines at most, checked the same way. Memes it
   said in the last 5 minutes are drawn less, and the ones of its last 2 looks are left out
   while 3 others fit, so the lines change (on two recorded matches without that, 把光借给ig
   came in 5 of 12 looks, and in a long BP 全放 in 5 looks in a row).

```
22:31:05  TheShy 一级被抓，送了两个  ->  打得烂、要输了 · 英雄联盟（LOL） · TheShy（选手）
  1. theshy出    （wei出，XX出）
  2. 阿一古，一级就送两个    （阿一古）
```

Other programs on this computer get the lines from `http://127.0.0.1:8766/lines?after=N`:
`{"room": {"name", "title", "link"}, "started", "every", "heard": danmu from people in the
last minute, "rounds": [...]}` (a new `started` counts rounds from 1 again), each round after round N being `{"id", "at", "situation", "when", "game",
"names", "lines": [{"line", "meme", "meaning", "template", "name"}], "why", "model",
"spent"}`. Each look asks the model twice, about as much as one `say`; with DeepSeek that is
a few thousand tokens every 30 seconds while the room is busy, and nothing while it is quiet.

## Running by itself for days

On Windows, the bot can run by itself for some days with Task Scheduler while you're away,
and you look at what it found at the end. Double-click, in the bot's folder:

| | |
|---|---|
| `开始自动跑.bat` | `py -m memelearner auto start`: makes the scheduled tasks that run it for 3 days |
| `看看进度.bat` | `py -m memelearner auto status`: the tasks, each run's summary line and the end of the log |
| `打开报告.bat` | `py -m memelearner auto report`: what every run found, as the report |
| `停止自动跑.bat` | `py -m memelearner auto stop`: ends and deletes the tasks (what was found stays) |

To have it run longer, `py -m memelearner auto extend --days 4` makes the tasks again so that
they stop 4 days after the start instead (no extra run starts: the next daily run is at the
usual time, never a second one on the day it started, and none when the end comes first;
`--every 10` changes how often the live rooms are looked at).

`auto start` makes these tasks for you, which run while you're logged on (the screen may be
locked), in the background without a window:

- **MemeLearnerBot daily** reads the newest LoL and Valorant videos once a day, as `learn`
  does: at 12:00 (`--at 09:30`), the first time at once (`--games` picks the games).
- **MemeLearnerBot live 6**, one for each live room, looks at its room every 10 minutes
  (`--every`). When it's live, it records its danmu until it goes offline, or for 6 hours
  (`--hours`), as `live` does, then finds its phrases as `live-phrases` does. The rooms are
  given as `--rooms 6 21144080:valorant`: a room's number or link, and the game after a
  colon (lol when there's none); room 6, the LPL's, by default. Two rooms live at the same
  time are both recorded. A look starts on time even while the last one still runs, and a
  run whose recording stopped after 6 hours (the room still live) has its task look again at
  once, so while it looks up what it recorded, the next part is already being recorded,
  seconds later (a room whose recording is still being written is left to the run writing
  it): a long match isn't missed in between.

After reading, each run judges the phrases, looks up every meme found (`explain`: the videos
and web pages that explain it, then it is judged again) and keeps them in the pool,
`memelearner/.cache/surf/auto/pool.json`, so the report has what every run found, each
phrase with its newest verdict. A run missed while the computer was off or asleep runs as
soon as it's back; two runs take turns judging and looking up; and the tasks stop by
themselves after 3 days (`--days`). With `--pull`, each daily run first pulls the newest code
of the folder's branch (`git pull --ff-only`), so a fix pushed meanwhile is used from then on.

What the runs print goes to `memelearner/.cache/surf/auto/log.txt`. Each run ends there with
a summary line, `== 总结：…`: what it read and found, how many memes it found explained,
the ones nothing explains, and the problems it ran into: Bilibili's rate limit (412) or
captcha, Bilibili out of reach, the online model out of reach (DeepSeek with no key or no
balance) so that qwen3:14b stood in, no model at all, sites that refused the bot, or an
error (logged with its traceback; the next run goes on). A look at rooms that aren't live
isn't logged, only kept in `rooms.json`, which `auto status` shows. A live run's lines start
with `[直播 6]`, as they come between a daily run's while it records, and its status line
comes every half hour.

`auto report` opens [the report](#the-report) with every phrase the runs found that isn't
learned or turned down yet; its first line sums the days up: the runs, the phrases and memes
found, how many memes were explained, and the problems.

## Files

| File | What it is |
|---|---|
| `memelearner/__init__.py` | the entry point other apps use |
| `memelearner/cli.py` | the command line (`py -m memelearner`) |
| `memelearner/surf.py` | the bot: find videos, read them, find the phrases people send on their own, the sentence templates and the copypasta |
| `memelearner/judging.py` | the judge: a model tells memes from names and explains them; compare |
| `memelearner/explainers.py` | finds, reads and sums up the videos and web pages that explain memes |
| `memelearner/web.py` | search engines (Bilibili's pages only) and wikis, for what explains a meme (read only) |
| `memelearner/live.py` | records a live room's danmu, and finds its phrases |
| `memelearner/auto.py` | runs by itself for days with Windows Task Scheduler (`auto`) |
| `memelearner/meanings.py` | merges your notes with the model's meanings |
| `memelearner/review.py` | the report in your browser: your marks and decisions, and what 完成 learns |
| `memelearner/decisions.py` | the decision log: every row you decided in a report (`data/decisions.jsonl`) |
| `memelearner/exam.py` | the exam: how often a model's answer would have been your decision (`exam`) |
| `memelearner/skill.py` | the rules the judge goes by, drafted from your decisions, and their page (`skill`, `data/skill.json`) |
| `memelearner/sure.py` | which rows the bot may decide by itself, and its spot checks (`sure`) |
| `memelearner/uses.py` | when and how each learned meme is said: the model writes it, you check it on a page |
| `memelearner/data/occasions.txt` | the moments of a match a meme can be said in, which you edit (`uses.py` reads it) |
| `memelearner/saying.py` | says memes by itself from what is going on in a match, and the page to rate its lines (`say`) |
| `memelearner/data/said.json` | the lines you rated on that page (`saying.py` writes it; not there before your first rating) |
| `memelearner/livesay.py` | says memes by itself as a live room goes on, for the translator's overlay (`live-say`) |
| `memelearner/bilibili.py` | reads Bilibili, read only and anonymous |
| `memelearner/store.py` | the learned and turned-down phrases in `data/memes.json` |
| `memelearner/data/surf_sources.json` | each game's title words and seed videos |
| `memelearner/data/surf_common.txt` | everyday phrases the bot never lists |
| `memelearner/data/nicknames.txt` | players' nicknames, which you edit (`nicknames.py` reads it) |
| `memelearner/variants.py` | tells the variants of one meme (XX同意了) |
| `memelearner/skeletons.py` | finds learned memes in a line by their skeletons (`find()`) |
| `memelearner/regroup.py` | puts the old memes together: what the bot proposes, the page, and what 完成 writes (`regroup`) |
| `memelearner/data/same_memes.txt` | ways of writing one meme no rule tells, which you edit |
| `memelearner/data/t2s.txt`, `pinyin.txt` | traditional to simplified characters, and how characters sound, for `variants.py` |
| `surf.py` | `py surf.py`, short for `py -m memelearner learn` |
| `tools/tieba_test.py` | Tieba's small test: read a little without logging in (not part of the bot) |
| `tools/collect.py` | collects memes by the thousand from encyclopedias and Tieba (not part of the bot; plan in `docs/COLLECT.md`) |
| `开始自动跑.bat` and the three beside it | `auto start`, `stop`, `status` and `report`, to double-click |
| `梗的用法.bat` | `uses`, to double-click |
| `合并旧梗.bat` | `regroup`, to double-click |
| `说梗.bat` | `say`, to double-click: opens the page |
| `看直播出梗.bat` | `live-say`, to double-click: asks for the room |

The design notes, in Chinese like the translator's, are in [docs/DESIGN.md](docs/DESIGN.md).

## Tests

`py -m unittest` runs the offline tests; they never visit Bilibili nor ask a real model
(fakes of Ollama and of DeepSeek's API answer instead).
GitHub runs them on each push and pull request, on Windows and Linux.
