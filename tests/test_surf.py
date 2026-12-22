"""Offline tests for the meme bot (bilibili.py and surf.py). Run them with: py -m unittest

They never visit Bilibili. The inputs are made-up danmu, comments and search results in the
shapes Bilibili's API sends, so these check the signing, the parsing and the phrase finding.
Whether Bilibili still answers the way they assume is only shown by a real run of surf.py.
"""

import json
import os
import tempfile
import unittest
import urllib.parse
import zlib
from unittest import mock

from memelearner import bilibili, nicknames, store, surf, variants

NOW = 1_800_000_000
DAY = 86400


class FakeBilibili:
    """Stands in for bilibili._fetch: answers each API path with a canned body."""

    def __init__(self, answers):
        self.answers = answers  # {path: body}
        self.calls = []

    def __call__(self, url, post=False, cookies=None):
        parsed = urllib.parse.urlsplit(url)
        self.calls.append((parsed.path, dict(urllib.parse.parse_qsl(parsed.query)), cookies))
        answer = self.answers[parsed.path]
        if callable(answer):  # answers that depend on the query
            answer = answer(dict(urllib.parse.parse_qsl(parsed.query)))
        if isinstance(answer, bytes):
            return answer, "deflate"
        return json.dumps(answer).encode("utf-8"), ""


VISITOR = {
    "/x/frontend/finger/spi": {"code": 0, "data": {"b_3": "BUVID3", "b_4": "BUVID4"}},
    "/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket":
        {"code": 0, "data": {"ticket": "TICKET", "created_at": NOW, "ttl": 259200}},
    "/x/web-interface/nav": {"code": -101, "message": "账号未登录", "data": {"wbi_img": {
        "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
        "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png"}}},
}


class BilibiliTest(unittest.TestCase):
    def setUp(self):
        bilibili._cookies = None
        bilibili._wbi = None
        for name in ("REQUEST_DELAY", "REQUEST_JITTER"):
            patcher = mock.patch.object(bilibili, name, 0)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake(self, answers):
        fake = FakeBilibili({**VISITOR, **answers})
        patcher = mock.patch.object(bilibili, "_fetch", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_signature_matches_the_documented_example(self):
        # The worked example in the community docs of Bilibili's web API (bilibili-API-collect)
        key = bilibili.mixin_key("7cd084941338484aae1ad9425b84077c",
                                 "4932caff0ff746eab6f01bf08b70ac45")
        self.assertEqual(key, "ea1db124af3c7062474693fa704f4ff8")
        signed = bilibili.sign({"foo": "114", "bar": "514", "zab": 1919810}, key, now=1702204169)
        self.assertEqual(signed["w_rid"], "8f6f2b5b3d485fe1886cec6a0be8c5d4")
        self.assertEqual(signed["wts"], "1702204169")

    def test_signature_ignores_the_characters_the_page_removes(self):
        a = bilibili.sign({"keyword": "it's (cs2)!"}, "k" * 32, now=1)
        b = bilibili.sign({"keyword": "its cs2"}, "k" * 32, now=1)
        self.assertEqual(a["w_rid"], b["w_rid"])

    def test_danmu_are_read_from_the_deflated_xml(self):
        xml = ('<?xml version="1.0" encoding="UTF-8"?><i><chatserver>chat.bilibili.com'
               '</chatserver><maxlimit>3000</maxlimit>'
               '<d p="12.5,1,25,16777215,1761800000,0,1a2b3c4d,111,10">绷不住了</d>'
               '<d p="30.0,1,25,16777215,1761800100,0,5e6f7a8b,222,10">a &amp; b\x01</d>'
               '<d p="broken">skipped</d></i>')
        deflate = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        self.fake({"/x/v1/dm/list.so": deflate.compress(xml.encode()) + deflate.flush()})
        found = bilibili.danmu(123)
        self.assertEqual([m["text"] for m in found], ["绷不住了", "a & b\x01"])
        self.assertEqual(found[0]["id"], "d111")
        self.assertEqual(found[0]["sent"], 1761800000)
        self.assertEqual([m["at"] for m in found], [12.5, 30.0])  # the second of the video
        self.assertEqual(found[0]["who"], bilibili.user_hash("1a2b3c4d"))
        self.assertNotIn("1a2b3c4d", json.dumps(found))  # the sender hash itself isn't kept

    def test_comments_include_replies_and_the_same_hash_as_danmu(self):
        fake = self.fake({"/x/v2/reply/wbi/main": {"code": 0, "data": {
            "cursor": {"is_end": True, "pagination_reply": {}},
            "replies": [{"rpid": 1, "mid": 42, "ctime": 1761800000, "like": 9,
                         "content": {"message": "绷不住了[doge]"},
                         "replies": [{"rpid": 2, "mid": 43, "ctime": 1761800050, "like": 1,
                                      "content": {"message": "确实绷不住了"}}]}]}}})
        found = bilibili.comments(456)
        self.assertEqual([m["id"] for m in found], ["c1", "c2"])
        self.assertEqual(found[0]["who"], bilibili.user_hash(bilibili.mid_hash(42)))
        path, query, cookies = fake.calls[-1]
        self.assertIn("w_rid", query)  # the comment list is a signed request
        self.assertEqual(cookies["buvid3"], "BUVID3")
        self.assertEqual(cookies["bili_ticket"], "TICKET")

    def test_comments_with_threads_read_every_list_and_the_busiest_replies(self):
        def item(rpid, text, rcount=0, root=0, parent=0, replies=(), members=()):
            return {"rpid": rpid, "mid": rpid * 10, "ctime": NOW, "like": 1, "rcount": rcount,
                    "root": root, "parent": parent, "replies": list(replies),
                    "content": {"message": text, "members": list(members)}}

        def lists(query):
            if query["mode"] == "3":  # hot: a busy comment and a quiet one
                found = [item(1, "绷不住了", rcount=25, replies=[item(11, "确实", root=1, parent=1)]),
                         item(2, "下路", rcount=2)]
            else:  # newest: one more, and the busy one again
                found = [item(3, "加油", rcount=10), item(1, "绷不住了", rcount=25)]
            return {"code": 0, "data": {"cursor": {"is_end": True}, "replies": found}}

        def thread(query):
            if query["root"] == "3":
                return {"code": 12022, "message": "已经被删除了"}
            return {"code": 0, "data": {"page": {"count": 2}, "replies": [
                item(41, "就怕ig来个大的", root=4, parent=4),
                item(42, "回复 @王五 :就怕tes来个大的", root=4, parent=41)]}}

        fake = self.fake({
            "/x/v2/reply/wbi/main": lists,
            "/x/v2/reply/main": {"code": 0, "data": {"cursor": {"is_end": True}, "replies": [
                item(4, "@李四 你说得对", rcount=30, members=[{"uname": "李四"}])]}},
            "/x/v2/reply/reply": thread})
        found = bilibili.comments(456, threads=2, skip={"c1"})
        self.assertEqual([m["id"] for m in found], ["c1", "c11", "c2", "c3", "c4", "c41", "c42"])
        by_id = {m["id"]: m for m in found}
        self.assertEqual(by_id["c4"]["text"], "@某人 你说得对")  # no user names are kept
        self.assertEqual(by_id["c42"]["text"], "就怕tes来个大的")
        self.assertEqual((by_id["c42"]["root"], by_id["c42"]["parent"]), ("c4", "c41"))
        self.assertEqual(by_id["c41"]["root"], "c4")
        self.assertNotIn("parent", by_id["c41"])  # it answers the comment itself
        self.assertNotIn("root", by_id["c1"])
        self.assertTrue(by_id["c4"].get("thread"))
        self.assertNotIn("thread", by_id["c3"])  # deleted: no replies read
        roots = [query["root"] for path, query, _ in fake.calls if path == "/x/v2/reply/reply"]
        self.assertEqual(roots, ["4", "3"])  # the busiest first; c1 was read before, c2 is quiet

    def test_the_oldest_comment_list_is_only_asked_when_no_list_answers(self):
        fake = self.fake({"/x/v2/reply/wbi/main": {"code": 0, "data": {
            "cursor": {"is_end": True}, "replies": []}}})
        self.assertEqual(bilibili.comments(456), [])
        self.assertNotIn("/x/v2/reply", [path for path, _, _ in fake.calls])
        fake = self.fake({
            "/x/v2/reply/wbi/main": {"code": 12002, "message": "评论区已关闭"},
            "/x/v2/reply": lambda query: {"code": 0, "data": {"replies": [
                {"rpid": 7, "mid": 1, "ctime": NOW, "content": {"message": "page " + query["pn"]}}
            ] if query["pn"] == "1" else []}}})
        self.assertEqual([m["text"] for m in bilibili.comments(456)], ["page 1"])

    def test_search_cleans_titles_reads_counts_and_keeps_the_time_range(self):
        self.fake({"/x/web-interface/wbi/search/type": {"code": 0, "data": {"result": [
            {"type": "video", "bvid": "BV1aaaaaaaaa", "aid": 1, "pubdate": NOW - DAY,
             "title": '<em class="keyword">CS2</em> 名场面 &amp; 集锦', "author": "up",
             "play": 12000, "video_review": "1.2万", "review": 35},
            {"type": "video", "bvid": "BV1bbbbbbbbb", "aid": 2, "pubdate": NOW - 40 * DAY,
             "title": "too old", "video_review": 99999},
            {"type": "ketang", "bvid": "BV1cccccccccc"}]}}})
        videos = bilibili.search_videos("CS2", NOW - 7 * DAY, NOW)
        self.assertEqual([v["bvid"] for v in videos], ["BV1aaaaaaaaa"])
        self.assertEqual(videos[0]["title"], "CS2 名场面 & 集锦")
        self.assertEqual(videos[0]["danmu"], 12000)

    def test_related_videos_are_read_like_search_results(self):
        self.fake({"/x/web-interface/archive/related": {"code": 0, "data": [
            {"bvid": "BV1aaaaaaaaa", "aid": 1, "title": "CS2 &amp; 名场面", "pubdate": NOW - DAY,
             "owner": {"mid": 9, "name": "up"}, "stat": {"view": 5000, "danmaku": 321}},
            {"aid": 2, "title": "a bangumi episode, which has no bvid"}]}})
        videos = bilibili.related_videos("BV1sssssssss")
        self.assertEqual([v["title"] for v in videos], ["CS2 & 名场面"])
        self.assertEqual((videos[0]["danmu"], videos[0]["author"], videos[0]["pubdate"]),
                         (321, "up", NOW - DAY))

    def test_a_link_gives_its_bvid_and_a_short_link_is_followed(self):
        self.assertEqual(bilibili.bvid_of("https://www.bilibili.com/video/BV1xx411c7mD/?p=2"),
                         "BV1xx411c7mD")
        self.assertEqual(bilibili.bvid_of("BV1xx411c7mD"), "BV1xx411c7mD")
        self.assertIsNone(bilibili.bvid_of("not a link"))
        response = mock.MagicMock()
        response.__enter__.return_value.geturl.return_value = \
            "https://m.bilibili.com/video/BV1yy411c7mE?share_source=copy"
        with mock.patch.object(bilibili.urllib.request, "urlopen",
                               return_value=response) as urlopen:
            self.assertEqual(bilibili.bvid_of("【CS2 名场面-哔哩哔哩】 https://b23.tv/AbC1234"),
                             "BV1yy411c7mE")
        self.assertEqual(urlopen.call_args.args[0].full_url, "https://b23.tv/AbC1234")

    def test_risk_control_waits_retries_then_gives_up(self):
        self.fake({"/x/web-interface/view": {"code": -352, "message": "风控校验失败"}})
        with mock.patch.object(bilibili.time, "sleep") as sleep, \
                mock.patch("builtins.print"):
            with self.assertRaises(bilibili.Blocked):
                bilibili.video_info("BV1aaaaaaaaa")
        waits = [call.args[0] for call in sleep.call_args_list if call.args[0] >= 1]
        self.assertEqual(waits, [bilibili.RETRY_WAIT, bilibili.RETRY_WAIT * 2])


    def test_a_captcha_is_never_retried(self):
        fake = self.fake({"/x/web-interface/wbi/search/type":
                          {"code": 0, "data": {"v_voucher": "v"}}})
        with mock.patch.object(bilibili.time, "sleep") as sleep:
            with self.assertRaises(bilibili.Captcha):  # a kind of Blocked
                bilibili.search_videos("CS2", NOW - DAY, NOW)
        self.assertFalse([call for call in sleep.call_args_list if call.args[0] >= 1])
        searches = [call for call in fake.calls if call[0].endswith("/search/type")]
        self.assertEqual(len(searches), 1)

    def test_an_answer_that_isnt_json_is_an_error(self):
        self.fake({"/x/web-interface/view": b"<html>busy</html>"})
        with self.assertRaises(bilibili.Error):
            bilibili.video_info("BV1aaaaaaaaa")

def message(who, text, sent, n=[0]):
    n[0] += 1
    return {"id": f"d{n[0]}", "kind": "danmu", "who": who, "text": text, "sent": sent}


TABLE = "Chovy = 超威, 大超, chooovy\nCanyon = 三叔, 三姆斯\n"  # the nicknames tests go by


def use_table(test, folder, text=TABLE):
    """A nickname table of its own for one test, in folder (TABLE unless text says
    otherwise), so the players you add to data/nicknames.txt don't change the results: its
    path. The table of ways of writing one meme (data/same_memes.txt) is folder's
    same_memes.txt, none until a test writes it."""
    path = os.path.join(folder, "nicknames.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    for patcher in (mock.patch.object(nicknames, "NICKNAMES_FILE", path),
                    mock.patch.object(variants, "SAME_FILE",
                                      os.path.join(folder, "same_memes.txt"))):
        patcher.start()
        test.addCleanup(patcher.stop)
    return path


def use_folder(test):
    """A new empty folder for one test: no learned memes and no MEMELEARNER_KNOWN files
    count as known, and the nickname table is TABLE, so the real ones don't change the
    results."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    for patcher in (mock.patch.object(store, "MEMES_FILE", os.path.join(folder.name, "memes.json")),
                    mock.patch.dict(os.environ, {surf.KNOWN_ENV: ""})):
        patcher.start()
        test.addCleanup(patcher.stop)
    use_table(test, folder.name)
    return folder.name


class PhraseTest(unittest.TestCase):
    def setUp(self):
        self.folder = use_folder(self)

    def test_learned_turned_down_and_another_apps_phrases_count_as_known(self):
        store.accept("绷不住了")
        store.reject("下路")
        tables = os.path.join(self.folder, "tables")
        os.makedirs(os.path.join(tables, "opencc"))
        with open(os.path.join(tables, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"rarity": 1.2, "words": {"memes": {"g2": "鸡兔"}}}, f)  # the translator's
        with open(os.path.join(tables, "players.txt"), "w", encoding="utf-8") as f:
            f.write("# notes don't count\nZywoo\n")
        with open(os.path.join(tables, "opencc", "phrases.txt"), "w", encoding="utf-8") as f:
            f.write("繁體字\n")  # a subfolder isn't read
        known = surf.known_phrases(["Ｇ２ 战队"], files=[tables])
        for phrase in ["绷不住了", "下路", "鸡兔", "g2", "zywoo", "g2战队", "哈哈哈"]:
            self.assertIn(phrase, known)
        for phrase in ["繁體字", "notesdontcount", "12"]:  # 12: the rarity 1.2 is a number
            self.assertNotIn(phrase, known)
        with mock.patch.dict(os.environ, {surf.KNOWN_ENV: os.path.join(tables, "players.txt")}):
            self.assertIn("zywoo", surf.known_phrases())

    def test_clean(self):
        self.assertEqual(surf.clean("回复 @某人 :绷不住了[doge]"), "绷不住了")
        self.assertEqual(surf.clean("[RNG·2022LPL出征_优秀]那我也是"), "那我也是")  # a long sticker
        self.assertEqual(surf.clean("ＹＹＤＳ"), "yyds")
        self.assertEqual(surf.clean("哈哈哈哈哈哈哈"), "哈哈哈")
        self.assertEqual(surf.clean("看 https://b23.tv/abc @小明 好"), "看 好")

    def test_a_danmu_counts_the_way_people_mean_it(self):
        key = surf.key_of
        self.assertEqual(key("阿一古！！！"), "阿一古")
        self.assertEqual(key("阿一古 阿一古 阿一古"), "阿一古")  # a repeat is said once
        self.assertEqual(key("正义必胜正义必胜正义"), "正义必胜")
        self.assertEqual(key("IG牛逼！！！"), "ig牛逼")
        self.assertEqual(key("怎么翻的"), key("怎么翻"))  # a mood word at the end doesn't count
        self.assertEqual(key("哈哈哈哈哈"), "哈哈哈")  # one character repeated stays
        for nothing in ["666666", "6", "了", "?？", "这一句话太长了不是一个说法吧兄弟们"]:
            self.assertIsNone(key(nothing), nothing)
        self.assertEqual(surf.phrase_of(["nice"], {"nice"}), ("nice", None))  # just English
        self.assertEqual(surf.phrase_of(["yyds"], {"nice"}), ("yyds", ["yyds"]))
        self.assertTrue(surf.contains(surf.units("ig 赢了"), ["ig"]))
        self.assertFalse(surf.contains(surf.units("big win"), ["ig"]))  # whole words only

    def test_variants_share_most_of_their_start_and_end(self):
        units = lambda text: surf.units(surf.clean(text))
        for a, b in [("千言万语感谢现役", "千言万语赶紧退役"), ("我们是冠军", "我们是路边"),
                     ("怎么翻", "怎么输"), ("IG牛逼", "BLG牛逼"), ("我们是区", "我们是冠军")]:
            self.assertTrue(surf.variant(units(a), units(b)), (a, b))
        for a, b in [("怎么翻", "怎么回事"), ("退役", "赶紧退役"), ("吓哭了", "发狂了"),
                     ("中国牛逼", "ig牛逼")]:
            self.assertFalse(surf.variant(units(a), units(b)), (a, b))

    def test_phrases_people_send_on_their_own_are_found_and_discussion_is_not(self):
        recent, before = NOW - DAY, NOW - 20 * DAY
        lines = []
        # Before: 300 people. 老马又来了 was as common then; 千言万语感谢现役 was a thing then
        for i in range(300):
            text = ("老马又来了" if i < 40 else "千言万语感谢现役" if i < 80
                    else f"这一把第{i}回合打得真不错")
            lines.append(("cs2", f"BV1old{i % 3}", message(f"b{i}", text, before)))
        # Recent: 300 people in 4 videos
        context = ["主播又在阿一古了", "又是阿一古哈哈哈", "阿一古是什么意思啊", "听到阿一古就想笑",
                   "这波阿一古了兄弟们", "阿一古永远的神"]
        for i in range(300):
            video = f"BV1new{i % 4}"
            if i < 30:
                text = ["阿一古", "阿一古！！！", "阿一古阿一古"][i % 3]  # new, sent on its own
            elif i < 36:
                text = context[i - 30]  # ... and inside a few longer lines
            elif i < 96:
                text = f"donk第{i}枪也太准了吧"  # a player, written inside longer lines
            elif i < 100:
                text = "donk"  # ... and by a few on its own
            elif i < 125:
                text = "正义必胜正义必胜"  # a chant
            elif i < 145:
                text = "怎么翻的"
            elif i < 150:
                text = "怎么翻"  # the same as 怎么翻的
            elif i < 160:
                text = "怎么输的"  # a twist of it: another meme
            elif i < 190:
                # Danmu that contain it: more send them than it, but on their own, so they
                # aren't discussion that uses it
                text = "这怎么翻的" if i < 180 else "我先来怎么翻的"
            elif i < 210:
                text, video = "这个视频第一", "BV1new0"  # one video's own thing
            elif i < 225:
                text = "老马又来了"  # as common as before
            elif i < 245:
                text = "nice"  # an English word
            elif i < 265:
                text = "哈哈哈哈"  # everyday (data/surf_common.txt)
            elif i < 275:
                text = "千言万语赶紧退役"  # a twist of 千言万语感谢现役, which faded
            else:
                text = f"第{i}个回合这个闪光弹给得好"
            lines.append(("cs2", video, message(f"r{i}", text, recent)))

        found, summary = surf.find_candidates(lines, days=7, now=NOW, min_before=50,
                                              known=surf.known_phrases(), english_words={"nice"})
        by_phrase = {c["phrase"]: c for c in found}
        self.assertEqual(set(by_phrase), {"阿一古", "正义必胜", "怎么翻的", "我先来怎么翻的",
                                          "怎么输的", "老马又来了", "千言万语感谢现役",
                                          "千言万语赶紧退役"})
        ayigu = by_phrase["阿一古"]
        self.assertEqual((ayigu["status"], ayigu["people"], ayigu["people_before"]),
                         ("new", 30, 0))
        self.assertEqual((ayigu["alone"], ayigu["videos"]), (round(30 / 36, 2), 4))
        self.assertIn(ayigu["examples"][0]["text"], context)  # lines with context first
        self.assertGreater(len({e["video"] for e in ayigu["examples"]}), 1)  # several videos
        bare = [e["text"] for e in ayigu["examples"] if e["text"] not in context]
        self.assertEqual(len(bare), surf.ALONE_EXAMPLES)  # then the phrase on its own
        self.assertEqual(by_phrase["正义必胜"]["status"], "new")
        fan = by_phrase["怎么翻的"]  # the way most write it
        self.assertEqual((fan["people"], fan["alone"]), (25, 1.0))
        self.assertEqual(fan["variants"], [{"phrase": "这怎么翻的", "people": 20}])
        self.assertEqual((fan["pattern"], fan["names"]), ("怎么翻的", []))
        self.assertEqual(by_phrase["老马又来了"]["status"], "steady")
        faded = by_phrase["千言万语感谢现役"]
        self.assertEqual((faded["status"], faded["people_recent"], faded["people_before"]),
                         ("older", 0, 40))
        self.assertEqual(faded["variants"], [])
        self.assertEqual(by_phrase["千言万语赶紧退役"]["status"], "new")
        self.assertEqual(found[0]["phrase"], "老马又来了")  # the most people, in most videos
        self.assertTrue(summary["cs2"]["baseline"])
        self.assertEqual((summary["cs2"]["recent"], summary["cs2"]["before"]), (300, 300))

    def test_the_variants_of_a_meme_are_listed_with_it_and_twists_on_their_own(self):
        lines = []
        for i in range(51):
            text = ("超威同意了" if i < 15 else "chovy同意了" if i < 24 else "三叔不同意" if i < 30
                    else "我们是冠军" if i < 39 else "我们是路边" if i < 45 else "主播好帅")
            # 三叔不同意 and 主播好帅 are sent in one video only: one video's catchphrase
            video = "BV1three" if text in ("三叔不同意", "主播好帅") else f"BV1v{i % 3}"
            lines.append(("lol", video, message(f"p{i}", text, NOW - DAY)))
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=set(), english_words=set())
        self.assertEqual([(c["phrase"], c["pattern"], c["variants"]) for c in found], [
            ("超威同意了", "XX同意了", [{"phrase": "chovy同意了", "people": 9},
                                   {"phrase": "三叔不同意", "people": 6}]),
            ("我们是冠军", "我们是冠军", []), ("我们是路边", "我们是路边", [])])
        self.assertEqual(found[0]["names"], [{"name": "超威", "player": "Chovy"},
                                             {"name": "chovy", "player": "Chovy"},
                                             {"name": "三叔", "player": "Canyon"}])

    def test_lines_on_one_template_are_listed_as_one(self):
        lines, n = [], [0]

        def send(text, people, videos=("BV1a", "BV1b", "BV1c"), when=NOW - DAY):
            for i in range(people):
                n[0] += 1
                lines.append(("lol", videos[i % len(videos)], message(f"p{n[0]}", text, when)))

        # Three twists on 「我们是XX」 (我们是区 in one video only), each sent by too few to
        # be much on its own
        send("我们是冠军！", 9)
        send("我们是路边", 6)
        send("我们是区", 6, videos=("BV1three",))
        # 这么稳, 这么帅, 这么快: everyday Chinese, 这么 is in lots of other lines
        for text in ("这么稳", "这么帅", "这么快"):
            send(text, 3)
        for i in range(40):
            send(f"第{i}波怎么打得这么{'好坏多少'[i % 4]}啊兄弟们", 1)
        # 神bin天降 written in other ways: one phrase, not a template
        send("神bin天降", 30)
        send("神兵天降", 2)
        send("神斌天降", 2)
        # On a learned meme's template, and on a pattern turned down
        store.accept("恭喜发财")
        data = store.load()
        data["memes"]["恭喜发财"]["use"] = {"template": "恭喜XX", "who": "别的"}
        store.save(data)
        store.reject_pattern("XX加油", ["中国加油"])
        for text in ("恭喜晋级", "恭喜夺冠", "恭喜拿下", "中国加油", "主播加油", "大家加油"):
            send(text, 3)
        # A learned line with a name in it is on its meme's template: 三叔不同意 on 「XX不同意」
        store.accept("超威同意了")
        data = store.load()
        data["memes"]["超威同意了"]["variants"] = ["三叔不同意"]
        store.save(data)
        for text, people in (("大超不同意", 4), ("我不同意", 3), ("队友不同意", 3)):
            send(text, people)
        # Mostly a learned meme: 那边是好人 and 右边是好人 are few next to 哪边是好人
        store.accept("哪边是好人")
        for text, people in (("哪边是好人", 12), ("那边是好人", 3), ("右边是好人", 2)):
            send(text, people)
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                        english_words=set())
        by_phrase = {c["phrase"]: c for c in found}
        template = by_phrase.pop("我们是XX")
        self.assertEqual((template["kind"], template["people"], template["videos"],
                          template["alone"], template["pattern"]), ("template", 21, 4, 1.0, "我们是XX"))
        self.assertEqual(template["fills"], [
            {"fill": "冠军", "phrase": "我们是冠军", "people": 9, "known": False},
            {"fill": "区", "phrase": "我们是区", "people": 6, "known": False},
            {"fill": "路边", "phrase": "我们是路边", "people": 6, "known": False}])
        self.assertEqual([v["phrase"] for v in template["variants"]],
                         ["我们是冠军", "我们是区", "我们是路边"])
        self.assertEqual({e["text"] for e in template["examples"]},
                         {"我们是冠军！", "我们是区", "我们是路边"})  # one of each
        self.assertNotIn("我们是冠军", {c["phrase"] for c in found})  # listed on the template
        # The rest are phrases on their own (no 「XX不同意」, no 「XX边是好人」)
        self.assertEqual(sorted(by_phrase), [
            "大超不同意", "恭喜夺冠", "恭喜拿下", "恭喜晋级", "我不同意", "神bin天降", "这么帅",
            "这么快", "这么稳", "那边是好人", "队友不同意"])
        self.assertTrue(all("kind" not in c for c in by_phrase.values()))

    def test_lines_that_only_look_like_a_template_are_phrases(self):
        lines, n = [], [0]

        def send(text, people, videos=("BV1a", "BV1b", "BV1c")):
            for i in range(people):
                n[0] += 1
                lines.append(("lol", videos[i % len(videos)],
                              message(f"p{n[0]}", text, NOW - DAY)))

        send("塞拉斯", 4)  # a word with words added, not 「XX拉斯」 or 「XX塞拉斯」
        send("ban塞拉斯", 4)
        send("小心塞拉斯", 4)
        send("加里奥塞拉斯", 3)
        send("泽拉斯", 2)
        for i in range(20):
            send(f"第{i}把塞拉斯怎么又出来了啊兄弟们", 1)
        send("老霸道了", 10)  # a character changed, not 「老霸XX了」
        send("老霸到了", 4)
        send("老霸倒了", 3)
        send("超威生气了", 6)  # names: one meme, as 超威同意了 is
        send("三叔生气了", 4)
        send("多兰生气了", 3)
        send("队友生气了", 3)
        send("保持质疑", 14)  # one phrase next to everyday ones with its words
        send("保持警惕", 3)
        send("保持冷静", 3)
        send("保持专注", 2)
        store.reject("上路加油")  # mostly lines turned down
        store.reject("下路加油")
        send("上路加油", 6)
        send("下路加油", 5)
        send("中路加油", 3)
        send("打野加油", 3)

        def templates():
            found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                            english_words=set())
            return {c["phrase"] for c in found if c.get("kind") == "template"}

        self.assertEqual(templates(), set())
        for rule, value, template in (
                ("TEMPLATE_EDGE", 1.01, "XX拉斯"), ("TEMPLATE_ONE_CHAR", 1.01, "老霸XX"),
                ("TEMPLATE_NAMES", 1.01, "XX生气了"), ("TEMPLATE_ONE", 1.01, "保持XX"),
                ("TEMPLATE_DULL", 0, "XX加油")):
            with mock.patch.object(surf, rule, value):  # each is what leaves its one out
                self.assertEqual(templates(), {template}, rule)

    def test_lines_on_a_template_with_more_words_in_common(self):
        lines, n = [], [0]

        def send(text, people, videos=("BV1a", "BV1b", "BV1c")):
            for i in range(people):
                n[0] += 1
                lines.append(("lol", videos[i % len(videos)],
                              message(f"p{n[0]}", text, NOW - DAY)))

        # 也要 is the template's (most of its lines have it); 天 is 今天's, 明天's, 后天's
        send("今天也要赢", 5)
        send("明天也要赢", 4)
        send("后天也要赢", 3)
        send("一起赢", 3)
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                        english_words=set())
        templates = [c for c in found if c.get("kind") == "template"]
        self.assertEqual([(c["phrase"], [fill["fill"] for fill in c["fills"]]) for c in templates],
                         [("XX也要赢", ["今天", "明天", "后天"])])
        self.assertIn("一起赢", {c["phrase"] for c in found})  # not on it: a phrase of its own

    def test_long_lines_many_copy_are_copypasta(self):
        lines, n = [], [0]

        def send(text, people, videos=("BV1a", "BV1b")):
            for i in range(people):
                n[0] += 1
                lines.append(("lol", videos[i % len(videos)],
                              message(f"p{n[0]}", text, NOW - DAY)))

        send("每一把都当最后一把，然后就也不要怕输", 3)
        send("每一把都当最后一把 然后就也不要怕输！", 1)  # the same, written another way
        send("每一把都当最后一把然后也不要怕输", 2)  # nearly the same
        send("每一把都当最后一把打，然后就也不要怕输", 1)
        send("阿一古阿一古阿一古阿一古阿一古", 5)  # a phrase said again and again: 阿一古
        for i in range(6):
            send(f"2026年10月{20 + i}日19:2{i}:37，到此一游", 1)  # alike, but nobody copies
        send("翻过这座山，他们就会听到你的故事", 6, videos=("BV1a",))  # one video's
        send("春风若有怜花意，可否许我再少年", 6)
        store.reject("春风若有怜花意，可否许我再少年")  # turned down already
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                        english_words=set())
        self.assertEqual([(c["phrase"], c.get("kind")) for c in found], [
            ("每一把都当最后一把，然后就也不要怕输", "copypasta"), ("阿一古", None)])
        copypasta = found[0]
        self.assertEqual((copypasta["people"], copypasta["videos"], copypasta["alone"]),
                         (7, 2, None))
        self.assertEqual(copypasta["variants"], [
            {"phrase": "每一把都当最后一把然后也不要怕输", "people": 2},
            {"phrase": "每一把都当最后一把打，然后就也不要怕输", "people": 1}])
        self.assertEqual(len(copypasta["examples"]), 3)  # one of each version

    def test_long_comments_two_people_copy_are_copypasta(self):
        lines, n = [], [0]

        def write(text, who, bvid="BV1a", kind="comment"):
            n[0] += 1
            lines.append(("lol", bvid, {"id": f"c{n[0]}", "kind": kind, "who": who,
                                        "text": text, "sent": NOW - DAY}))

        # two people in one video's comments, the second changing the team: a sentence copied
        write("就怕ig来个大的，内战幻神把自家队伍送走，反手送给对面一个3:0横扫进决赛", "a")
        write("就怕tes来个大的，内战幻神把自家队伍送走，然后反手送给对面一个3:0横扫进决赛", "b")
        write("这把比赛真的是太精彩了，感谢两支队伍带来的精彩对决", "c")  # nobody copies it
        write("这把比赛真的是太精彩了，感谢两支队伍带来的精彩对决", "c", "BV1b")  # one person
        write("今晚的比赛谁赢了谁就是冠军，咱们走着瞧吧兄弟们", "d", kind="danmu")  # danmu, by
        write("今晚的比赛谁赢了谁就是冠军，咱们走着瞧吧兄弟们", "e", kind="danmu")  # two only
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                        english_words=set())
        self.assertEqual([(c["phrase"], c.get("kind")) for c in found], [
            ("就怕ig来个大的，内战幻神把自家队伍送走，反手送给对面一个3:0横扫进决赛", "copypasta")])
        self.assertEqual((found[0]["people"], found[0]["videos"], found[0]["commenters"]),
                         (2, 1, 2))
        self.assertEqual([v["phrase"] for v in found[0]["variants"]],
                         ["就怕tes来个大的，内战幻神把自家队伍送走，然后反手送给对面一个3:0横扫进决赛"])
        with mock.patch.object(surf, "TOP_COMMENT_COPYPASTA", 0):
            found, _ = surf.find_candidates(lines, days=7, now=NOW,
                                            known=surf.known_phrases(), english_words=set())
            self.assertEqual(found, [])

    def test_a_line_said_again_and_again_counts_once(self):
        key = surf.key_of
        self.assertEqual(key("BLG加油加油加油加油加油！"), "blg加油")
        self.assertEqual(key("blg加油加油"), "blg加油加油")  # twice is how some write it
        self.assertEqual(key("igigigigig"), "ig")
        self.assertEqual(key("s8shys8shys8shy！！！"), "s8shy")
        self.assertEqual(key("ggg"), "ggg")  # one letter again and again stays
        self.assertEqual(key("冲冲冲"), "冲冲冲")
        self.assertEqual(surf.said_once(surf.units("上转转二手放心买上转转二手放心买上转转")),
                         surf.units("上转转二手放心买"))

    def test_a_pattern_turned_down_as_a_whole_lists_no_phrase_on_it(self):
        lines = []
        for i in range(60):
            text = ("t1加油" if i < 20 else "ig加油吧" if i < 30 else "阿一古" if i < 45
                    else "加油t1")  # 加油t1 is on 「加油XX」, which isn't turned down
            lines.append(("lol", f"BV1v{i % 3}", message(f"p{i}", text, NOW - DAY)))
        store.reject("blg加油")
        self.assertEqual(store.reject_pattern("xx 加油！", ["ig加油", "BLG加油"], "not a meme"),
                         "XX加油")
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                        english_words=set())
        self.assertEqual(sorted(c["phrase"] for c in found), ["加油t1", "阿一古"])
        self.assertEqual(store.load()["rejected"]["XX加油"]["phrases"], ["blg加油", "ig加油"])
        with self.assertRaises(ValueError):
            store.reject_pattern("加油")  # no XX: a phrase, for reject()
        self.assertTrue(store.forget("xx加油"))
        self.assertNotIn("XX加油", store.load()["rejected"])
        self.assertIn("blg加油", store.load()["rejected"])  # turned down on its own still
        found, _ = surf.find_candidates(lines, days=7, now=NOW, known=surf.known_phrases(),
                                        english_words=set())
        self.assertEqual(sorted(c["phrase"] for c in found), ["t1加油", "加油t1", "阿一古"])

    def test_a_handful_of_new_users_is_not_enough_to_call_it_new(self):
        lines = [("cs2", "BV1old", message(f"b{i}", "好家伙", NOW - 20 * DAY)) for i in range(300)]
        lines += [("cs2", f"BV1new{i % 2}", message(f"r{i}", "好家伙" if i > 3 else "神中神",
                                                    NOW - DAY)) for i in range(300)]
        found, _ = surf.find_candidates(lines, days=7, now=NOW, min_before=50)
        # 4 people: listed, but too few to tell whether nobody sent it before
        self.assertEqual([(c["phrase"], c["status"]) for c in found], [("神中神", "first look")])

    def test_too_few_recent_lines_dont_make_an_older_phrase_steady(self):
        # Lots from before, little from the last days: 40 of 3000 people said 我们是路边
        # before, so about one of 60 would have now, had it stayed as common
        lines = [("valorant", f"BV1old{i % 4}", message(
            f"b{i}", "我们是路边" if i < 40 else "退役" if i < 640 else f"第{i}局这个烟给得真好",
            NOW - 20 * DAY)) for i in range(3000)]
        lines += [("valorant", f"BV1new{i % 2}", message(
            f"r{i}", "退役" if i < 12 else f"第{i}局这个闪给得真好", NOW - DAY)) for i in range(60)]
        found, _ = surf.find_candidates(lines, days=7, now=NOW, min_before=50, known=set(),
                                        english_words=set())
        status = {c["phrase"]: c["status"] for c in found}
        self.assertEqual(status["我们是路边"], "older")  # none now: too few to say steady
        self.assertEqual(status["退役"], "steady")  # 20% of the people, then and now

    def test_surprise(self):
        self.assertAlmostEqual(surf.surprise(10, 0, 100, 100), 10 * 0.30103, places=3)
        self.assertLess(surf.surprise(10, 10, 100, 100), 1)  # just as common before

    def test_without_earlier_lines_everything_is_a_first_look(self):
        lines = [("lol", f"BV1v{i % 2}", message(f"p{i}", "绷不住了", NOW - DAY))
                 for i in range(4)]
        found, summary = surf.find_candidates(lines, days=7, now=NOW)
        self.assertEqual([(c["phrase"], c["status"]) for c in found], [("绷不住了", "first look")])
        self.assertFalse(summary["lol"]["baseline"])


class FindVideosTest(unittest.TestCase):
    """Finding a game's videos without the search: by following related videos."""

    SOURCE = {"words": ["CS2", "CSGO"], "seeds": ["https://www.bilibili.com/video/BV1seed00001"]}

    def video(self, bvid, title, days_ago, danmu):
        return {"bvid": bvid, "aid": 1, "title": title, "author": "up",
                "pubdate": NOW - days_ago * DAY, "plays": 0, "danmu": danmu, "comments": 0}

    def test_it_follows_related_videos_from_the_seeds_to_the_newest_ones(self):
        related = {
            "BV1seed00001": [self.video("BV1new000001", "CS2 major 决赛", 1, 500),
                             self.video("BV1old000001", "CSGO 回忆", 60, 9000),
                             self.video("BV1lol000001", "英雄联盟 S16", 1, 99999)],
            "BV1new000001": [self.video("BV1new000002", "cs2 名场面", 2, 800),
                             self.video("BV1mid000001", "CS2 老比赛", 20, 300)]}
        followed = []

        def related_videos(bvid):
            followed.append(bvid)
            return related.get(bvid, [])

        search = {}
        with mock.patch.object(bilibili, "search_videos",
                               side_effect=bilibili.Captcha("captcha")) as searched, \
                mock.patch.object(bilibili, "related_videos", side_effect=related_videos), \
                mock.patch("builtins.print"):
            recent, older, seeds = surf.find_videos("cs2", self.SOURCE, {}, NOW, 7, 3, search)
            surf.find_videos("valorant", {"words": ["无畏契约"], "seeds": []}, {}, NOW, 7, 3,
                             search)
        self.assertEqual(searched.call_count, 1)  # after a captcha the search is skipped
        self.assertEqual(followed, ["BV1seed00001", "BV1new000001", "BV1new000002"])
        # The week's busiest first, topped up from the last 30 days; other games are left out
        self.assertEqual([v["bvid"] for v in recent],
                         ["BV1new000002", "BV1new000001", "BV1mid000001"])
        self.assertEqual([v["bvid"] for v in older], ["BV1old000001"])
        self.assertEqual(seeds, ["BV1seed00001"])

    def test_without_seeds_it_starts_from_the_games_videos_read_before(self):
        videos = {"BV1read00001": {"game": "cs2", "pubdate": NOW - 9 * DAY},
                  "BV1read00002": {"game": "cs2", "pubdate": NOW - 3 * DAY},
                  "BV1read00003": {"game": "lol", "pubdate": NOW - DAY}}
        followed = []
        with mock.patch.object(bilibili, "search_videos", return_value=[]), \
                mock.patch.object(bilibili, "related_videos",
                                  side_effect=lambda bvid: followed.append(bvid) or []), \
                mock.patch("builtins.print"):
            surf.find_videos("cs2", {"words": ["CS2"], "seeds": []}, videos, NOW, 7, 3)
        self.assertEqual(followed, ["BV1read00002", "BV1read00001"])  # newest first

    def test_fetch_reads_the_week_some_older_videos_and_new_seeds(self):
        recent = [self.video("BV1new000001", "CS2", 1, 500)]
        older = [self.video("BV1old000001", "CS2", 60, 900)]
        read = []

        def read_video(video, game, videos):
            read.append((video["bvid"], video.get("baseline", False)))
            videos[video["bvid"]] = {"game": game, "title": "t", "read": []}
            return 1, 0

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(surf, "VIDEOS_FILE", os.path.join(folder, "videos.json")), \
                mock.patch.object(surf, "find_videos",
                                  return_value=(recent, older, ["BV1seed00001"])), \
                mock.patch.object(surf, "read_video", side_effect=read_video), \
                mock.patch("builtins.print"):
            surf.fetch(["cs2"], {"cs2": self.SOURCE}, 7, 3, NOW)
        self.assertEqual(read, [("BV1new000001", False), ("BV1old000001", True),
                                ("BV1seed00001", False)])

    def test_the_first_version_of_the_sources_file_still_works(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sources.json")
            with open(path, "w", encoding="utf-8") as f:
                lol = {"words": ["LPL"], "seeds": ["BV1xx411c7mD"]}
                json.dump({"bilibili": {"_comment": "", "cs2": ["CS2"], "lol": lol}}, f)
            with mock.patch.object(surf, "SOURCES_FILE", path):
                self.assertEqual(surf.sources(), {
                    "cs2": {"words": ["CS2"], "seeds": []},
                    "lol": {"words": ["LPL"], "seeds": ["BV1xx411c7mD"]}})


class ReadVideoTest(unittest.TestCase):
    def test_reading_a_video_twice_only_adds_new_messages(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(surf, "SURF_DIR", folder), \
                mock.patch.object(bilibili, "video_info", return_value={
                    "bvid": "BV1x", "aid": 1, "title": "t", "author": "a", "pubdate": NOW,
                    "danmu": 2, "comments": 1, "parts": [10, 11]}), \
                mock.patch.object(bilibili, "danmu", side_effect=lambda cid: [
                    {"id": f"d{cid}", "kind": "danmu", "who": "w", "text": "x", "sent": NOW}]), \
                mock.patch.object(bilibili, "comments", side_effect=bilibili.Error("closed")):
            videos = {}
            self.assertEqual(surf.read_video({"bvid": "BV1x"}, "cs2", videos), (2, 0))
            self.assertEqual(surf.read_video({"bvid": "BV1x"}, "cs2", videos), (0, 0))
            self.assertEqual(len(list(surf.load_messages(videos))), 2)
            self.assertEqual(videos["BV1x"]["game"], "cs2")
            self.assertEqual(len(videos["BV1x"]["read"]), 2)

    def test_the_replies_under_a_comment_are_read_once(self):
        asked = []

        def comments(aid, pages, threads, skip=()):
            asked.append((threads, set(skip)))
            return [{"id": "c1", "kind": "comment", "who": "a", "text": "t", "sent": NOW,
                     **({} if skip else {"thread": True})},
                    {"id": "c2", "kind": "comment", "who": "b", "text": "r", "sent": NOW,
                     "root": "c1"}]
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(surf, "SURF_DIR", folder), \
                mock.patch.object(bilibili, "video_info", return_value={
                    "bvid": "BV1x", "aid": 1, "title": "t", "author": "a", "pubdate": NOW,
                    "danmu": 0, "comments": 2, "parts": [10]}), \
                mock.patch.object(bilibili, "danmu", return_value=[]), \
                mock.patch.object(bilibili, "comments", side_effect=comments):
            videos = {}
            self.assertEqual(surf.read_video({"bvid": "BV1x"}, "lol", videos), (0, 2))
            self.assertEqual(videos["BV1x"]["threads"], ["c1"])
            self.assertEqual(surf.read_video({"bvid": "BV1x"}, "lol", videos), (0, 0))
            self.assertEqual(asked, [(surf.COMMENT_THREADS, set()),
                                     (surf.COMMENT_THREADS, {"c1"})])
            self.assertEqual(videos["BV1x"]["threads"], ["c1"])

    def test_danmu_keep_their_part_and_old_ones_get_their_second(self):
        def danmu(at, more=0):
            return lambda cid: [
                {"id": f"d{cid}-{n}", "kind": "danmu", "who": "w", "text": "x", "sent": NOW,
                 **({"at": at} if at else {})} for n in range(1 + more)]
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(surf, "SURF_DIR", folder), \
                mock.patch.object(bilibili, "video_info", return_value={
                    "bvid": "BV1x", "aid": 1, "title": "t", "author": "a", "pubdate": NOW,
                    "danmu": 2, "comments": 1, "parts": [10, 11]}), \
                mock.patch.object(bilibili, "comments", side_effect=bilibili.Error("closed")):
            videos = {}
            path = surf.messages_path("BV1x")
            with mock.patch.object(bilibili, "danmu", side_effect=danmu(None)):
                surf.read_video({"bvid": "BV1x"}, "cs2", videos)  # read before "at" was kept
            with mock.patch.object(bilibili, "danmu", side_effect=danmu(12.5)):
                self.assertEqual(surf.read_video({"bvid": "BV1x"}, "cs2", videos), (0, 0))
            found = [message for _, _, message in surf.load_messages(videos, live=False)]
            self.assertEqual([(m["id"], m["part"], m["at"]) for m in found],
                             [("d10-0", 1, 12.5), ("d11-0", 2, 12.5)])
            self.assertFalse(os.path.exists(path + ".tmp"))
            # A file with a line cut off (the PC went down while writing) is only added to
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            first = json.loads(lines[0])
            del first["at"]
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps(first) + "\n" + lines[1][:20] + "\n")
            with mock.patch.object(bilibili, "danmu", side_effect=danmu(3.0, more=1)):
                self.assertEqual(surf.read_video({"bvid": "BV1x"}, "cs2", videos), (3, 0))
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            self.assertEqual(len(lines), 5)
            self.assertNotIn('"at"', lines[0])  # not rewritten: the cut line stays as it was
            self.assertEqual(lines[1], lines[1][:20])


if __name__ == "__main__":
    unittest.main()
