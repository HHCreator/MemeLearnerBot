"""Offline test of the meme collector (tools/collect.py): how it takes encyclopedias' pages
apart, finds memes in what forums say, and checks the explanations. No site is asked, and
aiotieba isn't needed."""

import importlib.util
import json
import os
import tarfile
import tempfile
import unittest

from memelearner import store
from tests import test_judge

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location("collect",
                                              os.path.join(HERE, "tools", "collect.py"))
collect = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collect)

LIST_PAGE = """{{英雄联盟}}
'''英雄联盟赛事梗'''是玩家们的梗。
== 选手 ==
=== 挖掘机 ===
指选手{{黑幕|某某}}，因为他总是[[打野|在野区]]挖来挖去。<ref>出处</ref>
=== 外号 ===
* '''送得大'''/多/快：形容送人头又多又快。
** '''送得好'''：反过来夸人。
* '''oo多如狗，xx满地走'''：形容很多。
* 这一行没有解释
== 参见 ==
* [[别的页面]]
[[分类:梗列表]]"""
SAYING_PAGE = """{{梗
|名称=真香
|其他表述=我真香了、<br>王境泽
}}
'''真香'''是一句网络流行语。
== 出处 ==
出自节目《变形计》。
== 用法 ==
说了不要又要的时候用。
[[分类:中国网络流行语句]]"""
PLAYER_PAGE = """'''某选手'''，前英雄联盟职业选手。
== 经历 ==
* '''2018年'''：加入战队，这里不是梗。
== 梗 ==
=== 雅座一位 ===
粉丝说要把乱说话的人请去湖底坐坐。
== 荣誉 ==
* '''冠军'''：拿过一次冠军，也不是梗。
[[分类:英雄联盟职业选手]]"""


class Pages(unittest.TestCase):
    def test_a_name_is_kept_the_way_it_is_looked_for(self):
        self.assertEqual(collect.key_of("oo多如狗，xx满地走"), "XX多如狗YY满地走")
        self.assertEqual(collect.key_of("进行一个o的x"), "进行一个XX的YY")
        self.assertEqual(collect.key_of("一直被○○，从未被××"), "一直被XX从未被YY")
        self.assertEqual(collect.key_of("真香（网络用语）"), "真香")
        self.assertEqual(collect.key_of("ooo"), "")  # nothing of its own to look for
        self.assertEqual(collect.key_of("GG WP!"), "ggwp")

    def test_one_heading_can_hold_several_names(self):
        self.assertEqual(collect.names_of("中国电竞/德国队"), ["中国电竞", "德国队"])
        self.assertEqual(collect.names_of("送得大/多/快"), ["送得大", "送得多", "送得快"])
        self.assertEqual(collect.names_of("大/中/小明星"), ["大明星", "中明星", "小明星"])

    def test_a_list_page_gives_its_headings_and_the_lines_that_explain_something(self):
        found = {name: (section, says) for name, section, says in collect.listed(LIST_PAGE)}
        self.assertEqual(found["挖掘机"], ("选手", "指选手，因为他总是在野区挖来挖去。"))
        self.assertEqual(found["送得大"][0], "选手 > 外号")
        self.assertIn("送得好", found)
        self.assertTrue(found["oo多如狗，xx满地走"][1].startswith("形容很多。"))
        self.assertNotIn("这一行没有解释", found)
        self.assertNotIn("别的页面", found)

    def test_each_kind_of_wiki_page(self):
        memes = collect._wiki_page("英雄联盟／赛事梗", LIST_PAGE)
        self.assertIn("挖掘机", [meme[0] for meme in memes])
        self.assertEqual({meme[1] for meme in memes}, {"lol"})
        (name, home, _, says, aliases), = collect._wiki_page("真香", SAYING_PAGE)
        self.assertEqual((name, home, aliases), ("真香", collect.NET, ["我真香了", "王境泽"]))
        self.assertIn("【出处】出自节目《变形计》。", says)
        memes = collect._wiki_page("某选手", PLAYER_PAGE)  # only its meme section
        self.assertEqual([(meme[0], meme[1]) for meme in memes], [("雅座一位", "lol")])
        self.assertEqual(collect._wiki_page("普通页面", PLAYER_PAGE.split("[[分类")[0]), [])

    def test_a_list_page_of_gengbaike(self):
        page = """<dl class="col-dl"><dt><a href="doc-view-12.html" title="x">绿\u200b钢针</a></dt>
            <dd>创建时间: 2026-10-07</dd><p>摘要: 指一款&ldquo;手表&rdquo;。
            <a href="doc-view-12.html">[阅读全文]</a></p></dl>
            <a href="category-view-13-249.html">末页</a>"""
        self.assertEqual(collect.geng_list(page), (
            [("doc-view-12.html", "绿钢针", "2026-10-07", "指一款“手表”。")], 249))

    def test_what_a_line_of_tieba_says_without_who(self):
        self.assertEqual(collect.said('回复 <a href="/home">某某</a> :这也能送？'), "这也能送？")
        self.assertEqual(collect.said("回复 某某 ：笑死"), "笑死")
        self.assertEqual(collect.said("回复 : 笑死"), "笑死")
        self.assertEqual(collect.said("@某个-人 你说 <b>什么</b>\n呢"), "@某人 你说 什么 呢")

    def test_what_a_thread_asks_about(self):
        for title, name in (("喂他真是我兄弟是什么梗 有没有出处", "喂他真是我兄弟"),
                            ("请问“绿钢针”是啥梗？", "绿钢针"), ("雅木茶到底是个什么梗啊", "雅木茶"),
                            ("get right 的家是什么梗", "get right 的家"),
                            ("《离开牛仔》是啥梗？怎么那么火 ?", ""), ("求教 的家什么梗", ""),
                            ("这是什么梗", ""), ("有没有什么梗", ""), ("今天吃什么", "")):
            self.assertEqual(collect.asked_about(title), name, title)

    def test_a_heading_about_memes_is_none(self):
        for name in ("ID来源", "名字由来", "相关梗", "梗&轶事"):
            self.assertTrue(collect.NO_NAME.match(name), name)
        self.assertFalse(collect.NO_NAME.match("名场面"))


class Finding(unittest.TestCase):
    def test_names_are_found_whole_and_patterns_need_something_in_their_slot(self):
        finder = collect.Finder({name: name for name in
                                 ("ig", "真香", "XX翻了", "XX多如狗YY满地走", "急", "XX神")})
        for line, found in (("ig牛逼", {"ig"}), ("big胆", set()), ("真香啊", {"真香"}),
                            ("ig翻了", {"ig", "XX翻了"}), ("翻了", set()),
                            ("今天真的是ig翻了好多次", {"ig"}),
                            ("冠军多如狗亚军满地走", {"XX多如狗YY满地走"}),
                            ("急", {"急"}), ("急急急", {"急"}), ("急什么", set())):
            self.assertEqual(finder.find(line), found, line)


class Collection(unittest.TestCase):
    def setUp(self):
        test_judge.JudgeTest.setUp(self)  # a memes.json of its own
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work, self.keep = os.path.join(folder.name, "work"), os.path.join(folder.name, "keep")
        self.db = collect.open_db(self.work)
        self.addCleanup(lambda: self.db.close())
        self.said = []

    def log(self, text):
        self.said.append(text)

    def lines(self, forum, tid, *texts, found="read"):
        return collect.keep_lines(self.db, forum, tid, [(0, text) for text in texts], found)

    def entry(self, name, home="lol", text="百科里的介绍，说了它是什么意思。", **more):
        return collect.add(self.db, "moegirl", "页面#1", "https://zh.moegirl.org.cn/页面", name,
                           home, "", text, **more)

    def test_the_dump_is_read_once_per_page(self):
        path = os.path.join(self.work, "dump.tar.gz")
        with tarfile.open(path, "w:gz") as tar:
            for name, text in (("[7]英雄联盟／赛事梗", LIST_PAGE), ("[7]英雄联盟赛事梗", "旧的"),
                               ("[8]真香", SAYING_PAGE), ("[9]香", "#重定向 [[真香]]")):
                member = os.path.join(self.work, "page.txt")
                with open(member, "w", encoding="utf-8") as f:
                    f.write(text)
                tar.add(member, f"archive0/{name}.txt")
        new = collect.wiki(self.db, path, self.log)
        self.assertEqual(new, self.db.execute("select count(*) from entry").fetchone()[0])
        self.assertEqual(collect.wiki(self.db, path, self.log), 0)  # nothing new in it
        names = [row[0] for row in self.db.execute("select name from entry")]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("真香", names)

    def test_a_forum_line_is_kept_once_and_adverts_are_not(self):
        self.assertEqual(self.lines("抗压背锅", 1, "真香", "真香", "", "!!!", "加群领网盘"), 1)
        self.assertEqual(self.lines("抗压背锅", 2, "真香"), 1)

    def test_from_lines_to_an_explained_meme(self):
        self.entry("挖掘机", aliases=["挖机"])
        self.entry("没人用的梗")
        self.entry("挖掘机技术", home=collect.NET)
        self.lines("抗压背锅", 1, "这挖掘机又在野区刷了二十分钟", "挖机")
        self.lines("抗压背锅", 2, "挖掘机今天状态不错啊兄弟们")
        self.lines("cs赛事", 3, "他打得像挖掘机一样到处刨")
        self.lines("cs赛事", 4, "挖掘机是什么梗")
        collect.count(self.db, self.log)
        page = collect.batch(self.db, 5, work=self.work)
        first = page.split("#2")[0]
        self.assertIn("#1 挖掘机 [lol] 又作 挖机 | 英雄联盟3 CS2 单独发1", first)
        self.assertIn("CS：他打得像挖掘机一样到处刨", first)
        self.assertIn("没人用的梗 [lol] | 没读到", page)
        answers = os.path.join(self.work, "answers.txt")
        with open(answers, "w", encoding="utf-8") as f:
            f.write("1|梗||挖机|外号|调侃|选手|lol||总在野区刷野的打野选手|||1,2,3|\n"
                    "2|梗|没有讲意思\n3|不收\n9|不收\n")
        wrong, kept = collect.take(self.db, answers, work=self.work, log=self.log)
        self.assertEqual((len(wrong), kept), (2, 2))
        told = {row["name"]: row for row in collect.rows(self.db)}
        meme = told["挖掘机"]
        self.assertEqual((meme["made"], meme["tone"], meme["aliases"]), (["外号"], ["调侃"], ["挖机"]))
        self.assertEqual(meme["seen"], {"lol": 3, "cs2": 2})
        self.assertEqual(sorted(place for place, _ in meme["good"]), ["cs2", "lol", "lol"])
        self.assertEqual(meme["about"], ["选手"])
        self.assertEqual(meme["sources"], ["https://zh.moegirl.org.cn/页面"])
        self.assertTrue(collect.in_use(meme))
        have, more = collect.progress(self.db)
        self.assertEqual((have["all"][0], have["lol"][0], more["across"]), (1, 1, 1))
        self.assertNotIn("挖掘机", collect.ranked(self.db))
        collect.export(self.db, os.path.join(self.work, "memes.jsonl"), self.log)
        with open(os.path.join(self.work, "memes.jsonl"), encoding="utf-8") as f:
            self.assertEqual(len([json.loads(line) for line in f]), 2)

    def test_a_job_for_a_local_model_asks_without_the_answers(self):
        self.entry("挖掘机", text="指总在野区刷野的选手")
        self.entry("挖掘机技术哪家强", home=collect.NET, text="出自一所技校的广告")
        for tid in range(4):
            self.lines("抗压背锅", tid, f"第{tid}个说他是挖掘机的人")
            self.lines("cs赛事", 10 + tid, f"问第{tid}遍挖掘机技术哪家强")
        collect.count(self.db, self.log)
        os.makedirs(self.keep)
        with open(os.path.join(self.keep, collect.SOLVED), "w", encoding="utf-8") as f:
            json.dump([{"question": {"name": "真香"}, "answer": {"verdict": "梗"}}], f)
        path = os.path.join(self.work, "job.json")

        def made(make, **more):
            make(self.db, path, keep=self.keep, log=self.log, **more)
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        job = made(collect.job, n=5, models=("一号", "二号"))
        self.assertEqual([run["as"] + run["model"] for run in job["runs"]], ["a一号", "b二号"])
        self.assertEqual(job["examples"][0]["question"]["name"], "真香")
        self.assertEqual(set(job["fields"]["verdict"]["one"]), set(collect.VERDICTS))
        items = {item["id"]: item for item in job["items"]}
        self.assertEqual(set(items), {"挖掘机", "挖掘机技术哪家强"})
        asked = items["挖掘机"]["question"]
        self.assertEqual((asked["home"], asked["seen"], asked["told"]),
                         ("英雄联盟", "英雄联盟 4 句，CS 4 句", []))
        self.assertIn("指总在野区刷野的选手", asked["encyclopedia"][0])
        self.assertEqual(len(asked["lines"]), len(items["挖掘机"]["lines"]))
        self.assertTrue(asked["lines"][0].startswith("1. "))

        collect.batch(self.db, 5, work=self.work)
        answers = os.path.join(self.work, "answers.txt")
        with open(answers, "w", encoding="utf-8") as f:
            f.write("1|梗|||外号|调侃|选手|||总在野区刷野的打野|||1,2|3\n")
        self.assertEqual(collect.take(self.db, answers, work=self.work, log=self.log)[0], [])
        name, = [row["name"] for row in collect.rows(self.db)]
        exam = made(collect.exam)
        item, = exam["items"]
        self.assertEqual(item["id"], name)
        self.assertEqual(item["key"]["meaning"], "总在野区刷野的打野")
        self.assertEqual(sorted(map(str, item["key"]["uses"][:3])).count("用了") +
                         sorted(map(str, item["key"]["uses"][3:])).count("用了"), 2)
        self.assertNotIn("总在野区刷野的打野", json.dumps(item["question"], ensure_ascii=False))
        other, = made(collect.job, n=5)["items"]  # what is explained is shown with names like it
        self.assertEqual(other["question"]["told"], [
            {"name": name, "meaning": "总在野区刷野的打野"}])

    def test_only_what_the_models_disagree_on_and_a_sample_is_looked_at(self):
        names = [f"说法{chr(0x5000 + number)}" for number in range(24)]
        for number, name in enumerate(names):
            self.entry(name, text=f"第{number}条介绍{chr(0x6000 + number)}")
            for tid in range(4):
                self.lines("抗压背锅", 100 * number + tid, f"{chr(0x7000 + 30 * tid + number)}了{name}啊")
        self.entry("说法")
        self.db.execute("insert into told(key, verdict, name, aliases, made, tone, about, good, "
                        "literal, by) values('说法','梗','说法','[]','','','','[]','[]','claude')")
        collect.count(self.db, self.log)
        job, answers, fixes = (os.path.join(self.work, name) for name in (
            "job.json", "job.jsonl", "fixes.txt"))
        collect.job(self.db, job, n=50, keep=self.keep, log=self.log)

        def answer(verdict="梗", **changes):
            return dict({"look": "看了", "verdict": verdict, "same": "", "meaning": "说人打得差",
                         "uses": ["用了", "用了", "字面", "看不出"], "made": ["外号"], "tone": ["骂"],
                         "about": ["选手"], "source": "", "origin": ""}, **changes)
        with open(job, encoding="utf-8") as f:
            ids = [item["id"] for item in json.load(f)["items"]]
        self.assertEqual(len(ids), 24)
        plain = {"made": [], "tone": [], "about": []}
        said = {(name, run): answer() for name in ids for run in "ab"}
        said[ids[0], "b"] = answer("日常", **plain)
        said[ids[1], "b"] = answer("名字", **plain)
        said[ids[2], "a"], said[ids[2], "b"] = answer("术语", **plain), answer("日常", **plain)
        said[ids[3], "a"] = said[ids[3], "b"] = answer("不收", same="说法", meaning="", **plain)
        with open(answers, "w", encoding="utf-8") as f:
            for (name, run), one in said.items():
                f.write(json.dumps({"id": name, "run": run, "answer": one,
                                    "wrong": ["x"] if (name, run) == (ids[4], "b") else []}) + "\n")
            f.write('{"id": "cut off')
        page = collect.check(job, answers)
        self.assertIn("24 个：3 个拿不准，全看；另外 21 个拿得准，抽 10 个看", page)
        unsure, sample = page.split("== 抽查")
        numbers = {name: unsure.split(f" {name} [")[0].rsplit("#", 1)[1] for name in ids
                   if f" {name} [" in unsure}
        self.assertEqual(set(numbers), {ids[0], ids[1], ids[4]})
        self.assertIn("a 梗 [外号 骂 选手] 说人打得差", unsure)
        self.assertIn("b 日常 说人打得差", unsure)

        def taken(*lines):
            with open(fixes, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            right = collect.accept(self.db, job, answers, fixes, log=self.log)
            return right, {row["key"]: row for row in collect.rows(self.db) if row["key"] != "说法"}
        self.assertEqual(taken(f"{numbers[ids[0]]}|b"), (1, {}))  # two others have no answer
        looked = [f"{numbers[ids[0]]}|b", f"{numbers[ids[1]]}|a|另一个意思",
                  f"{numbers[ids[4]]}|梗|||谐音|夸|选手|||新的讲法|||1|2"]
        right, found = taken(*looked, "4|日常", "5|日常")
        self.assertEqual((right, len(found)), (0.8, 13))  # too many wrong: only what was seen
        self.db.execute("delete from told where key!='说法'")
        right, found = taken(*looked, "4|日常|平常话")
        self.assertEqual((right, len(found)), (0.9, 24))
        self.assertEqual((found[ids[0]]["verdict"], found[ids[0]]["by"]), ("日常", "claude"))
        self.assertEqual((found[ids[1]]["meaning"], found[ids[1]]["made"]), ("另一个意思", ["外号"]))
        self.assertEqual((found[ids[4]]["meaning"], len(found[ids[4]]["good"])), ("新的讲法", 1))
        unseen = [row for row in found.values() if row["by"] == collect.RUNS[0]]
        self.assertEqual(len(unseen), 11)
        meme = next(row for row in unseen if row["verdict"] == "梗")
        self.assertEqual((len(meme["good"]), len(meme["literal"]), collect.in_use(meme)), (2, 1, True))
        aliases, = self.db.execute("select aliases from told where key='说法'").fetchone()
        self.assertEqual(json.loads(aliases), [ids[3]])

    def test_what_kind_a_meme_is_is_what_the_models_and_the_notes_come_to(self):
        def some(first, many, *how):  # many made-up memes, all explained and labelled alike
            return {f"说法{chr(first + number)}": how for number in range(many)}
        by_hand = {**some(0x5000, 8, "谐音", "选手小明的外号", "声音 叫法", "改字 叫法"),
                   **some(0x5100, 8, "", "打得差", "换意思 评价", "换意思 评价")}
        memes = {  # how each was explained, and what two models say of its kind
            "肉鸡": ("谐音", "选手Rookie的外号", "声音 叫法", "改字 叫法"),
            "厂长": ("典故", "选手Clearlove的外号", "改字 叫法", "改字 叫法"),
            "图书馆": ("句式", "主场输了以后没有声音", "换意思 评价", "真事 评价"),
            "破防": ("转用", "被说到痛处", "换意思 说自己", "换意思 评价"),
            **some(0x5200, 12, "", "打得好", "换意思 评价", "换意思 评价"), **by_hand}
        for key, (made, meaning, *_) in memes.items():
            self.db.execute("insert into told values(?,'梗',?,'[]',?,'调侃','选手','lol','',?,'',"
                            "'',?,'[]','claude','')", (key, key, made, meaning, json.dumps(
                                [["lol", f"他真是{key}"]])))
            self.db.execute("insert into used values(?,'{}',0,5,'[]','','')", (key,))
        os.makedirs(self.keep)
        with open(os.path.join(self.keep, collect.BY_HAND), "w", encoding="utf-8") as f:
            f.writelines(f"{key}|{said.replace(' ', '|')}\n"
                         for key, (_, _, said, _) in by_hand.items())
        job, answers, fixes = (os.path.join(self.work, name) for name in (
            "sort.json", "sort.jsonl", "fixes.txt"))
        collect.sort(self.db, job, keep=self.keep, log=self.log)
        with open(job, encoding="utf-8") as f:
            made = json.load(f)
        items = {item["id"]: item for item in made["items"]}
        self.assertEqual(set(items), set(memes))
        self.assertEqual({item["id"] for item in made["items"][:16]}, set(by_hand))
        self.assertEqual(sum("key" in item for item in made["items"]), 16)
        self.assertEqual(items["肉鸡"]["noted"], {"way": ["声音"], "does": ["叫法"]})
        self.assertEqual(items["图书馆"]["noted"], {"way": [], "does": []})
        self.assertEqual(items["破防"]["question"]["lines"], ["他真是破防"])
        self.assertNotIn("谐音", json.dumps(items["肉鸡"]["question"], ensure_ascii=False))

        with open(answers, "w", encoding="utf-8") as f:
            for key, (_, _, *said) in memes.items():
                for run, kind in zip("abc", [*said, "查不到 起哄"]):
                    way, does = kind.split()
                    f.write(json.dumps({"id": key, "run": run, "wrong": [], "answer": {
                        "why": "想过", "way": way, "does": does}}) + "\n")
        page = collect.check(job, answers, runs="ab")  # the third model is no good
        self.assertIn("32 个：3 个拿不准，全看；另外 13 个拿得准，抽 10 个看", page)
        unsure, sample = page.split("== 抽查")
        numbers = {key: unsure.split(f" {key}｜")[0].rsplit("#", 1)[1] for key in memes
                   if f" {key}｜" in unsure}
        self.assertEqual(set(numbers), {"厂长", "图书馆", "破防"})
        self.assertIn("外号 → 改字?真事 叫法", unsure)  # two models, but it was noted otherwise
        self.assertIn("没有声音 → 换意思?真事 评价", unsure)
        self.assertIn("打得好 → 换意思 评价", sample)

        def taken(*lines, homes=None):
            with open(fixes, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            collect.accept(self.db, job, answers, fixes, homes, "ab", self.log)
            return {row["key"]: (row["way"], row["does"], row["guess"])
                    for row in collect.rows(self.db) if row["way"]}
        self.assertEqual(taken(f"{numbers['厂长']}|真相|"), {})  # no such label
        self.assertEqual(taken("=没有这个|真事|"), {})
        found = taken("=厂长|真事|", homes=["cs2"])  # nothing else of lol's was looked at
        self.assertEqual(len(found), len(memes))
        self.assertEqual([found[key] for key in list(memes)[:5]], [
            ("声音", "叫法", []), ("真事", "叫法", []), ("换意思", "评价", ["way"]),
            ("换意思", "说自己", ["way", "does"]), ("换意思", "评价", [])])
        self.assertEqual(collect.progress(self.db)[1]["guessed"], 2)
        found = taken(f"{numbers['破防']}||评价")  # the page was read: what has no line is right
        self.assertEqual([found[key] for key in list(memes)[1:4]], [
            ("改字", "叫法", []), ("换意思", "评价", []), ("换意思", "评价", [])])
        self.assertEqual(collect.progress(self.db)[1]["sorted"], len(memes))
        collect.sort(self.db, job, keep=self.keep, log=self.log)  # only the key is asked again
        with open(job, encoding="utf-8") as f:
            self.assertEqual({item["id"] for item in json.load(f)["items"]}, set(by_hand))

    def test_a_plain_word_needs_only_its_verdict_and_maybe_a_meaning(self):
        shown = {"1": {"no": 1, "key": "拿下", "examples": [["lol", "这局拿下"]]}}
        self.assertEqual(collect._answer("1|日常", shown)["meaning"], "")
        self.assertEqual(collect._answer("1|术语|赢下一局", shown)["meaning"], "赢下一局")
        with self.assertRaises(ValueError):  # a | too few: the meaning is where the source goes
            collect._answer("1|日常|||||||赢下一局", shown)

    def test_a_meme_nobody_was_seen_using_gets_a_second_look_at_its_other_lines(self):
        self.entry("挖掘机")
        for tid in range(collect.EXAMPLES):
            self.lines("抗压背锅", tid, f"第{tid}台挖掘机停在工地上没有人来开")
        collect.count(self.db, self.log)
        collect.batch(self.db, 5, work=self.work)
        answers = os.path.join(self.work, "answers.txt")
        for page, answer, in_use in (
                ("", "1|梗|||外号|调侃|选手|||总在野区刷野的打野||||1,2,3,4\n", False),
                (collect.again, "1|1,2|3\n", True)):
            if page:
                text = page(self.db, 5, self.work)
                self.assertIn("#1 挖掘机 [lol] 总在野区刷野的打野", text)
                self.assertEqual(text.count("工地"), collect.EXAMPLES - collect.SHOWN)
            with open(answers, "w", encoding="utf-8") as f:
                f.write(answer)
            self.assertEqual(collect.take(self.db, answers, work=self.work, log=self.log), ([], 1))
            row, = collect.rows(self.db)
            self.assertEqual(collect.in_use(row), in_use)
        self.assertEqual((len(row["good"]), len(row["literal"])), (2, 5))
        self.assertEqual(collect.again(self.db, 5, self.work), "")

    def test_what_a_batch_shows_of_a_text_is_its_start_and_where_it_comes_from(self):
        text = "摆烂是什么梗：摆烂，指不再努力" + "，" * 20 + "最早出自篮球比赛里故意输球的球队。"
        self.assertEqual(collect.gist(text, "摆烂", 8), "指不再努力，，，…最早出自篮球比赛")
        self.assertEqual(collect.gist("一句话", "摆烂", 8), "一句话")

    def test_what_looks_like_the_memes_so_far_is_explained_first(self):
        texts = {True: "出自主播的一句口误，网友用来调侃", False: "形容词，指某种状态的普通说法"}
        for number in range(collect.ENOUGH_ANSWERS):
            for is_meme, text in texts.items():
                name = f"{'梗' if is_meme else '词'}{chr(0x5000 + number)}"
                self.entry(name, home=collect.NET, text=text)
                self.db.execute("insert into told(key, verdict, aliases, by) "
                                "values(?,?,'[]','claude')", (name, "梗" if is_meme else "日常"))
        self.entry("一种状态", home=collect.NET, text=texts[False])
        self.entry("主播口误", home=collect.NET, text=texts[True])
        self.assertEqual(collect.ranked(self.db), ["主播口误", "一种状态"])
        self.db.execute("delete from told where key='梗倀'")  # too few to tell by
        self.assertEqual(set(collect.likely(self.db, collect.pool(self.db)).values()), {0.0})

    def test_what_a_forum_repeats_is_looked_at_even_when_no_list_has_it(self):
        for tid in range(120):
            sure = ["确实"] if tid % 9 == 0 else []
            first, last = chr(0x5000 + tid), chr(0x6000 + tid)  # something else each time
            self.lines("dota2", tid, f"{first}{'的' * (tid % 2)}冷神{last}", *sure)
            for number, forum in enumerate(("抗压背锅", "cs赛事", "孙笑川"), 1):
                self.lines(forum, number * 1000 + tid, f"{first}他{last}", *sure)
        listed = collect.heard(self.db, self.log)
        found = dict(self.db.execute("select key, home from entry where source='heard'"))
        self.assertEqual(found, {"确实": collect.NET})  # sent alone everywhere
        self.assertEqual(sorted(listed.splitlines()), ["CS: ", "Dota2: 冷神120", "英雄联盟: "])

    def test_names_found_elsewhere_are_looked_up_like_the_others(self):
        path = os.path.join(self.work, "names.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# CS\ncs2|尼公子|老尼,泥头车|NiKo的外号|https://example.com/\n\n"
                    "dota2|胖头鱼\n没有名字\ncs2|尼公子|老尼\n")
        self.assertEqual(collect.names(self.db, path, self.log), 2)
        self.assertEqual(self.said[1:], ["not taken: line 5: 没有名字"])
        self.assertEqual(self.db.execute("select name, home, aliases, text, url from entry "
                                         "where source='named'").fetchall(),
                         [("尼公子", "cs2", '["老尼", "泥头车"]', "NiKo的外号", "https://example.com/"),
                          ("胖头鱼", "dota2", "[]", "", "")])
        self.assertEqual(collect.ranked(self.db), ["尼公子", "胖头鱼"])

    def test_the_learned_memes_count_without_another_explanation(self):
        store.accept("阿一古", test_judge.AYIGU)
        collect.learned(self.db, self.log)
        have, _ = collect.progress(self.db)
        self.assertEqual(have["all"][0], 1)
        self.assertEqual(collect.ranked(self.db), [])

    def test_a_new_machine_goes_on_from_the_packed_copy(self):
        self.entry("挖掘机")
        self.db.commit()
        for _ in range(2):  # the second time, the first copy stays as the one before
            self.assertGreater(collect.pack(self.db, self.work, self.keep), 0)
        self.assertEqual(sorted(os.listdir(self.keep)),
                         ["collect.sqlite.gz", "collect.sqlite.old.gz"])
        other = collect.open_db(os.path.join(self.work, "new"), self.keep)
        self.addCleanup(other.close)
        self.assertEqual(other.execute("select name from entry").fetchall(), [("挖掘机",)])


if __name__ == "__main__":
    unittest.main()
