"""Offline tests for the videos that explain memes (explainers.py, and its part of bilibili.py
and judging.py).

They never visit Bilibili, hear anything or ask a real model: made-up pages, subtitles and
audio streams in the shapes Bilibili sends, a fake Whisper and a fake model stand in. So these
check which videos are picked, what the model is shown and what becomes of its answers.
Whether Bilibili still answers this way, and whether Whisper and the model do well, only a
real run shows (py -m memelearner explain).
"""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

import memelearner
from memelearner import bilibili, cli, explainers, judging, store, surf, web

DAY = 86400
NOTHING = b"<html><body></body></html>"  # what the web says in these tests: test_web.py has more


def nothing_on_the_web(url, data=None, headers=None):
    """Stands in for web._fetch: every search finds nothing, no wiki has an entry."""
    return 200, url, NOTHING, "text/html; charset=utf-8"
FROM_VIDEO = "比赛里观众一起刷的口号，支持被看好的一方"
GUESS = "模型自己猜的意思"
QUOTE = "这句话的意思是观众一起给喜欢的队伍打气"


def video(bvid, title, plays=100, pubdate=1_700_000_000):
    """A video as bilibili.py lists it (related videos, search results)."""
    return {"bvid": bvid, "aid": 1, "title": title, "author": "up", "pubdate": pubdate,
            "plays": plays, "danmu": 0, "comments": 0,
            "url": f"https://www.bilibili.com/video/{bvid}"}


class Folder(unittest.TestCase):
    """A test with an empty cache folder of its own, no waiting between requests, and a web
    where nothing is found."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        surf_dir = os.path.join(folder.name, "surf")
        bilibili._cookies = None
        bilibili._wbi = None
        web.reset()
        for patcher in (
                mock.patch.object(store, "MEMES_FILE", os.path.join(folder.name, "memes.json")),
                mock.patch.object(surf, "SURF_DIR", surf_dir),
                mock.patch.object(surf, "VIDEOS_FILE", os.path.join(surf_dir, "videos.json")),
                mock.patch.object(surf, "CANDIDATES_FILE",
                                  os.path.join(surf_dir, "candidates.json")),
                mock.patch.dict(os.environ, {surf.KNOWN_ENV: ""}),
                mock.patch.object(bilibili, "REQUEST_DELAY", 0),
                mock.patch.object(bilibili, "REQUEST_JITTER", 0),
                mock.patch.object(bilibili, "_fetch", side_effect=AssertionError(
                    "a test asked Bilibili for real")),
                mock.patch.object(bilibili, "_fetch_file", side_effect=AssertionError(
                    "a test downloaded for real")),
                mock.patch.object(web, "_fetch", side_effect=nothing_on_the_web),
                mock.patch.object(web, "DELAY", 0),
                mock.patch.object(web, "JITTER", 0)):
            patcher.start()
            self.addCleanup(patcher.stop)


# -- bilibili.py --------------------------------------------------------------------------

VISITOR = {
    "/x/frontend/finger/spi": {"code": 0, "data": {"b_3": "BUVID3", "b_4": "BUVID4"}},
    "/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket":
        {"code": 0, "data": {"ticket": "TICKET", "created_at": 1, "ttl": 259200}},
    "/x/web-interface/nav": {"code": -101, "data": {"wbi_img": {
        "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
        "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png"}}},
}


class FakeSite:
    """Stands in for bilibili._fetch: answers each address (host and path) with a canned
    body, a dict as JSON."""

    def __init__(self, answers):
        self.answers = answers  # {"host/path" or "/api path": body}
        self.calls = []

    def __call__(self, url, post=False, cookies=None):
        parsed = urllib.parse.urlsplit(url)
        self.calls.append((parsed.netloc + parsed.path, dict(urllib.parse.parse_qsl(parsed.query)),
                           cookies))
        answer = self.answers.get(parsed.netloc + parsed.path, self.answers.get(parsed.path))
        if answer is None:
            raise AssertionError(f"nothing to answer {url}")
        return (answer if isinstance(answer, bytes) else
                json.dumps(answer, ensure_ascii=False).encode("utf-8")), ""


DETAIL = {"code": 0, "data": {
    "View": {"aid": 42, "bvid": "BV1explain01", "title": "【梗百科】正义必胜是什么梗？",
             "desc": "-", "duration": 95, "pubdate": 1_700_000_000, "cid": 7,
             "owner": {"mid": 1, "name": "梗百科"}, "stat": {"view": 12345},
             "tname": "电子竞技", "tname_v2": "电子竞技",
             "pages": [{"cid": 7, "page": 1, "part": "p1"}],
             "subtitle": {"list": [
                 {"lan": "ai-zh", "subtitle_url": "", "ai_type": 1},  # a visitor gets no address
                 {"lan": "zh-CN", "subtitle_url": "//i0.hdslb.com/bfs/subtitle/1.json"}]}},
    "Tags": [{"tag_name": "正义必胜"}, {"tag_name": "梗百科"}],
    "Related": [{"bvid": "BV1explain02", "aid": 2, "title": "阿一古是什么梗",
                 "owner": {"name": "梗百科"}, "stat": {"view": 99}},
                {"aid": 3, "title": "a bangumi episode, which has no bvid"}]}}
# ... and the collection (合集) it is in, as the page lists it
DETAIL["data"]["View"]["ugc_season"] = {"id": 9, "title": "梗百科合集", "sections": [
    {"title": "正片", "episodes": [
        {"aid": 42, "bvid": "BV1explain01", "title": "【梗百科】正义必胜是什么梗？",
         "arc": {"aid": 42, "title": "【梗百科】正义必胜是什么梗？", "pubdate": 1_700_000_000,
                 "author": {"mid": 1, "name": "梗百科"}, "stat": {"view": 12345}}},
        {"aid": 43, "bvid": "BV1explain05", "title": "【梗百科】肯恰那是什么梗？",
         "arc": {"aid": 43, "title": "肯恰那", "pubdate": 1_700_000_100,
                 "author": {"mid": 1, "name": "梗百科"}, "stat": {"view": 777, "danmaku": 5}}},
        {"aid": 44, "title": "an episode with no bvid"}]},
    "not a section"]}


class BilibiliTest(Folder):
    def site(self, answers):
        fake = FakeSite({**VISITOR, **answers})
        patcher = mock.patch.object(bilibili, "_fetch", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    fetch_file = staticmethod(bilibili._fetch_file)  # the real one, before setUp's fake

    def test_a_videos_page_gives_its_description_tags_subtitles_and_related_videos(self):
        fake = self.site({"/x/web-interface/view/detail": DETAIL})
        found = bilibili.video_detail("BV1explain01")
        self.assertEqual((found["aid"], found["title"], found["author"], found["duration"]),
                         (42, "【梗百科】正义必胜是什么梗？", "梗百科", 95))
        self.assertEqual(found["desc"], "")  # "-" is the page's "no description"
        self.assertEqual((found["tags"], found["parts"], found["plays"], found["zone"]),
                         (["正义必胜", "梗百科"], [7], 12345, "电子竞技"))  # its zone once
        # Only the track a visitor can read, with a whole address
        self.assertEqual(found["subtitles"], [
            {"lan": "zh-CN", "url": "https://i0.hdslb.com/bfs/subtitle/1.json", "ai": False}])
        self.assertEqual([v["bvid"] for v in found["related"]], ["BV1explain02"])
        # The videos of its collection, the way related videos come
        self.assertEqual([(v["bvid"], v["title"], v["author"], v["plays"], v["pubdate"])
                          for v in found["collection"]],
                         [("BV1explain01", "【梗百科】正义必胜是什么梗？", "梗百科", 12345,
                           1_700_000_000),
                          ("BV1explain05", "【梗百科】肯恰那是什么梗？", "梗百科", 777,
                           1_700_000_100)])
        self.assertEqual(fake.calls[-1][1], {"bvid": "BV1explain01"})  # unsigned, a visitor's
        self.assertEqual(fake.calls[-1][2]["buvid3"], "BUVID3")

    def test_a_deleted_video_is_an_error(self):
        self.site({"/x/web-interface/view/detail": {"code": -404, "message": "啥都木有"}})
        with self.assertRaises(bilibili.Error):
            bilibili.video_detail("BV1gone000001")

    def test_subtitles_are_read_as_text(self):
        self.site({"i0.hdslb.com/bfs/subtitle/1.json": {"body": [
            {"from": 0, "to": 2, "content": "正义必胜"}, {"from": 2, "to": 5, "content": "是什么梗"},
            {"from": 5, "to": 6, "content": ""}]}})
        self.assertEqual(bilibili.subtitle_text("https://i0.hdslb.com/bfs/subtitle/1.json"),
                         "正义必胜 是什么梗")

    def test_the_smallest_audio_stream_comes_from_the_page_or_else_the_player(self):
        playinfo = {"code": 0, "data": {"dash": {"audio": [
            {"id": 30280, "bandwidth": 190000, "baseUrl": "https://upos.example/192.m4s"},
            {"id": 30216, "bandwidth": 67000, "base_url": "https://upos.example/64.m4s",
             "backupUrl": ["https://backup.example/64.m4s"]}]}}}
        page = ("<html><script>window.__playinfo__=" + json.dumps(playinfo) +
                "</script><script>window.__INITIAL_STATE__={}</script></html>").encode()
        fake = self.site({"www.bilibili.com/video/BV1explain01/": page})
        self.assertEqual(bilibili.audio_url("BV1explain01", 7), "https://upos.example/64.m4s")
        self.assertEqual(fake.calls[-1][2]["buvid3"], "BUVID3")  # the page, as a visitor
        # A page without the player's streams: the player's API, signed
        fake = self.site({"www.bilibili.com/video/BV1explain01/": b"<html>busy</html>",
                          "/x/player/wbi/playurl": playinfo})
        self.assertEqual(bilibili.audio_url("BV1explain01", 7), "https://upos.example/64.m4s")
        path, query, _ = fake.calls[-1]
        self.assertEqual((path, query["cid"], query["fnval"]),
                         ("api.bilibili.com/x/player/wbi/playurl", "7", "16"))
        self.assertIn("w_rid", query)
        # An old video with no separate audio
        self.site({"www.bilibili.com/video/BV1explain01/": b"<html></html>",
                   "/x/player/wbi/playurl": {"code": 0, "data": {"durl": [{"url": "x"}]}}})
        self.assertIsNone(bilibili.audio_url("BV1explain01", 7))

    def test_an_audio_stream_is_saved_only_up_to_a_size(self):
        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        path = os.path.join(self.folder, "a.m4a")
        with mock.patch.object(bilibili, "_fetch_file", self.fetch_file), \
                mock.patch.object(bilibili.urllib.request, "urlopen",
                                  side_effect=lambda *a, **k: Response(b"x" * 1000)) as urlopen:
            self.assertEqual(bilibili.download("https://upos.example/64.m4s", path), 1000)
            self.assertEqual(os.path.getsize(path), 1000)
            self.assertEqual(urlopen.call_args.args[0].headers["Referer"],
                             "https://www.bilibili.com/")
            with self.assertRaisesRegex(bilibili.Error, "bigger than"):
                bilibili.download("https://upos.example/64.m4s", path, limit=999)
        self.assertFalse(os.path.exists(path))  # nothing half-saved is left behind

    def test_the_search_at_its_old_address_is_unsigned(self):
        fake = self.site({"/x/web-interface/search/type": {"code": 0, "data": {"result": [
            {"type": "video", "bvid": "BV1explain01", "author": "梗百科", "typename": "电子竞技",
             "tag": "英雄联盟,梗百科,", "title": '<em class="keyword">正义必胜</em>是什么梗',
             "play": "12345", "pubdate": "1700000000", "description": "这期讲正义必胜"}]}}})
        found = bilibili.search_videos("正义必胜是什么梗", order="totalrank", signed=False)
        path, query, cookies = fake.calls[-1]
        self.assertEqual(path, "api.bilibili.com/x/web-interface/search/type")
        self.assertNotIn("w_rid", query)  # no signature: no keys asked for either
        self.assertFalse([call for call in fake.calls if call[0].endswith("/nav")])
        self.assertEqual(cookies["buvid3"], "BUVID3")  # a visitor's cookies, as always
        # Counts and times written as text, and the zone and tags of each result
        self.assertEqual([(v["title"], v["plays"], v["pubdate"], v["zone"], v["tags"])
                          for v in found],
                         [("正义必胜是什么梗", 12345, 1_700_000_000, "电子竞技", ["英雄联盟", "梗百科"])])

    def test_a_search_with_no_time_range_sends_none(self):
        fake = self.site({"/x/web-interface/wbi/search/type": {"code": 0, "data": {"result": [
            {"type": "video", "bvid": "BV1explain01", "pubdate": 1, "title": "正义必胜是什么梗"}]}}})
        found = bilibili.search_videos("正义必胜是什么梗", order="totalrank")
        self.assertEqual([v["bvid"] for v in found], ["BV1explain01"])  # posted long ago: kept
        query = fake.calls[-1][1]
        self.assertEqual(query["order"], "totalrank")
        self.assertNotIn("pubtime_begin_s", query)


# -- finding and reading explainer videos -------------------------------------------------

class GameTest(Folder):
    def test_what_says_a_video_or_a_page_is_about_games(self):
        self.assertEqual(explainers.game_words(["汽车人是什么梗？", "刃牙里的德川光成"], ["汽车人"]),
                         [])
        self.assertEqual(explainers.game_words(["汽车人", "英雄联盟里漏了炮车"], ["汽车人"]),
                         ["英雄联盟", "炮车"])
        # Letters count as whole words, in any case and width
        self.assertEqual(explainers.game_words(["ＬＰＬ 春季赛"]), ["lpl"])
        self.assertEqual(explainers.game_words(["lollipop", "a big dota-like map"]), ["dota"])
        # The phrase itself doesn't count: 打野来了 is about games only if more says so
        self.assertEqual(explainers.game_words(["打野来了是什么梗"], ["打野来了"]), [])
        # ... nor a word with an everyday meaning (补刀 is also "to rub it in")
        self.assertEqual(explainers.game_words(["他又补刀了一句"]), [])
        # Players in the nickname table count (not a nickname of one character), and each
        # game's own words
        table = os.path.join(self.folder, "nicknames.txt")
        with open(table, "w", encoding="utf-8") as f:
            f.write("Canyon = 三叔, 叔\n")
        with mock.patch.object(explainers.nicknames, "NICKNAMES_FILE", table):
            self.assertEqual(explainers.game_words(["三叔又来了", "canyon"]), ["canyon", "三叔"])
            self.assertEqual(explainers.game_words(["叔叔"]), [])
        self.assertEqual(explainers.game_words(["瓦罗兰特"]), ["瓦罗兰特"])
        why = explainers.off_topic({"title": "汽车人是什么梗", "desc": "", "zone": "动画",
                                    "tags": ["刃牙", "德川光成"], "said": ""}, ["汽车人"])
        self.assertEqual(why, "not about games: no game word in its title, description, tags, "
                              "zone or what it says (zone 动画; tags 刃牙, 德川光成)")
        self.assertEqual(explainers.off_topic({"title": "汽车人", "zone": "单机游戏"},
                                              ["汽车人"]), "")
        self.assertEqual(explainers.off_topic({"title": "汽车人", "said": "S赛上漏了炮车"},
                                              ["汽车人"]), "")


class FindTest(Folder):
    def test_titles_that_explain_something_and_phrases_in_them(self):
        for title in ["【梗百科】正义必胜是什么梗？", "阿一古什么意思", "千言万语感谢现役 出处", "LOL热梗盘点"]:
            self.assertTrue(explainers.looks_like_explainer(title), title)
        for title in ["英雄联盟全球总决赛 BLG vs T1", "CS2 major 决赛", ""]:
            self.assertFalse(explainers.looks_like_explainer(title), title)
        self.assertTrue(explainers.mentions("【梗百科】IG牛逼是什么梗？", "ig牛逼"))
        self.assertFalse(explainers.mentions("big牛逼是什么梗", "ig牛逼"))  # whole words only
        self.assertTrue(explainers.mentions("这怎么翻是什么梗", "怎么翻的"))  # mood words left out

    def test_explainer_videos_in_related_lists_are_remembered(self):
        new = explainers.remember([video("BV1explain01", "正义必胜是什么梗"),
                                   video("BV1match00001", "英雄联盟 S16 决赛")])
        self.assertEqual(new, 1)
        self.assertEqual(explainers.remember([video("BV1explain01", "正义必胜是什么梗")]), 0)
        self.assertEqual(list(explainers.load()["seen"]), ["BV1explain01"])
        # ... also from the collector's lists, without a request more
        with mock.patch.object(bilibili, "search_videos", return_value=[]), \
                mock.patch.object(bilibili, "related_videos", return_value=[
                    video("BV1explain02", "阿一古是什么梗", pubdate=int(time.time()))]), \
                mock.patch("builtins.print"):
            surf.find_videos("lol", {"words": ["英雄联盟"], "seeds": ["BV1seed00001"]}, {},
                             time.time(), 7, 3)
        self.assertEqual(sorted(explainers.load()["seen"]), ["BV1explain01", "BV1explain02"])

    def test_videos_are_found_in_links_else_the_ones_seen_and_bilibilis_search(self):
        explainers.remember([video("BV1explain01", "正义必输名场面 出处", plays=900),
                             video("BV1explain02", "正义必胜是什么梗", plays=10),
                             video("BV1explain03", "正义必胜的由来", plays=50),
                             video("BV1explain04", "阿一古是什么梗")])
        chant = {"phrase": "正义必胜", "game": "lol", "variants": [{"phrase": "正义必输"}]}
        with mock.patch.object(bilibili, "search_videos", return_value=[]) as search:
            found = explainers.find(chant)
            # Made to explain one phrase first, the phrase before its variants, most played
            self.assertEqual([v["bvid"] for v in found],
                             ["BV1explain03", "BV1explain02", "BV1explain01"])
            found = explainers.find(chant, links=["https://www.bilibili.com/video/BV1linked001"])
            self.assertEqual(found[0], {"bvid": "BV1linked001", "title": "", "how": "link"})
        # Bilibili's search too, at the address that answers a visitor without a captcha;
        # not for the links
        self.assertEqual(search.call_args_list, [mock.call(
            "正义必胜是什么梗", order="totalrank", signed=False)])

    def test_a_title_about_games_is_read_before_one_that_isnt(self):
        explainers.remember([video("BV1explain11", "【梗百科】春风若有怜花意是什么梗？", plays=10)])
        poem = {"phrase": "春风若有怜花意", "game": "lol", "variants": []}
        song = dict(video("BV1song000001", "“春风若有怜花意，可否许我再少年”", plays=587765),
                    zone="音乐", tags=["古风", "单曲循环"])
        player = dict(video("BV1shy0000001", "Theshy人物志：春风若有怜花意，可否许我再少年！",
                            plays=150422), zone="电子竞技", tags=[])
        talk = dict(video("BV1talk000001", "春风若有怜花意 弹幕名场面", plays=900),
                    zone="电子竞技", tags=["英雄联盟"])
        with mock.patch.object(bilibili, "search_videos", return_value=[song, player, talk]):
            found = explainers.find(poem)
        # Made to explain it first, then the ones with a game word in their titles, zones
        # or tags (theshy is one), most played first, then the rest
        self.assertEqual([(v["bvid"], v["how"]) for v in found], [
            ("BV1explain11", "related"), ("BV1shy0000001", "search"),
            ("BV1talk000001", "search"), ("BV1song000001", "search")])

    def test_with_no_video_for_a_meme_the_ones_about_where_it_comes_from_are_found(self):
        explainers.remember([video("BV1explain08", "千言万语感谢现役是什么梗"),
                             video("BV1explain09", "阿一古是什么梗")])
        thanks = {"phrase": "千言万语感谢多兰", "game": "lol", "variants": [],
                  "judge": {"source": {"phrase": "千言万语感谢现役", "how": "learned"}}}
        with mock.patch.object(bilibili, "search_videos", return_value=[]) as search:
            found = explainers.find(thanks)
        self.assertEqual(found, [{"bvid": "BV1explain08", "title": "千言万语感谢现役是什么梗",
                                  "how": "related", "for": "千言万语感谢现役"}])
        self.assertEqual(search.call_args.args, ("千言万语感谢多兰是什么梗",))  # itself first
        # None seen either: searched for, once a week too
        roadside = {"phrase": "我们是路边", "game": "lol", "variants": [],
                    "judge": {"source": {"phrase": "我们是冠军", "how": "guess"}}}
        data = explainers.load()
        with mock.patch.object(bilibili, "search_videos", side_effect=[
                [], [video("BV1explain10", "我们是冠军是什么梗")]]) as search:
            found = explainers.find(roadside, data=data)
        self.assertEqual([call.args for call in search.call_args_list],
                         [("我们是路边是什么梗",), ("我们是冠军是什么梗",)])
        self.assertEqual([(v["bvid"], v["how"], v["for"]) for v in found],
                         [("BV1explain10", "search", "我们是冠军")])
        self.assertIn("source_searched", data["phrases"]["lol:我们是路边"])
        # A pattern means the learned meme of that pattern
        store.accept("超威同意了", meaning="调侃")
        self.assertEqual(explainers.source_of({"judge": {"source": {"phrase": "XX同意了"}}}),
                         "超威同意了")
        for nothing in ({"phrase": "XX没学过"}, None):
            self.assertIsNone(explainers.source_of({"judge": {"source": nothing}}))

    def test_the_search_is_tried_until_it_wants_a_captcha_and_once_a_week(self):
        results = [video("BV1explain05", "千言万语感谢现役是什么梗"),
                   video("BV1explain06", "无畏契约 千言万语感谢现役 合集"),
                   video("BV1other0001", "别的视频")]
        thanks = {"phrase": "千言万语感谢现役", "game": "valorant", "variants": []}
        data, run = explainers.load(), {}
        with mock.patch.object(bilibili, "search_videos", return_value=results) as search:
            found = explainers.find(thanks, search=run, data=data)
            self.assertEqual([v["bvid"] for v in found], ["BV1explain05", "BV1explain06"])
            self.assertEqual(search.call_args.args, ("千言万语感谢现役是什么梗",))
            # Searched this week: not again (the explainer it found is remembered)
            data["phrases"]["valorant:千言万语感谢现役"].pop("searched")
            explainers._save(data)
            self.assertEqual(list(explainers.load()["seen"]), ["BV1explain05"])
        nothing = {"phrase": "空悲切", "game": "valorant", "variants": []}
        with mock.patch.object(bilibili, "search_videos",
                               side_effect=bilibili.Captcha("captcha")) as search, \
                mock.patch("builtins.print"):
            self.assertEqual(explainers.find(nothing, search=run, data=data), [])
            self.assertEqual(explainers.find(dict(nothing, phrase="马桶赛区"), search=run,
                                             data=data), [])
        self.assertEqual(search.call_count, 1)  # after a captcha, no more searches this run
        self.assertNotIn("searched", data["phrases"]["valorant:空悲切"])  # tried again next run
        with mock.patch.object(bilibili, "search_videos", return_value=[]) as search:
            explainers.find(nothing, data=data)
            explainers.find(nothing, data=data)
        self.assertEqual(search.call_count, 1)


class ReadTest(Folder):
    def fake_site(self, subtitles=True, duration=95):
        """Fakes for bilibili.py's readers; returns the list of what was asked."""
        asked = []

        def save(path):
            with open(path, "wb") as f:
                return f.write(b"audio")

        detail = {"bvid": "BV1explain01", "aid": 42, "title": "【梗百科】正义必胜是什么梗？",
                  "author": "梗百科", "pubdate": 1_700_000_000, "duration": duration,
                  "desc": "这期讲正义必胜", "tags": ["梗百科"], "plays": 12345, "parts": [7],
                  "subtitles": [{"lan": "zh-CN", "url": "https://s/1.json", "ai": False}]
                  if subtitles else [],
                  "related": [video("BV1explain02", "阿一古是什么梗")],
                  "collection": [video("BV1explain05", "【梗百科】肯恰那是什么梗？"),
                                 video("BV1vlog000001", "周末的日常 vlog")]}
        fakes = {
            "video_detail": lambda bvid: asked.append("page") or dict(detail, bvid=bvid),
            "subtitle_text": lambda url: asked.append("subtitles") or QUOTE,
            "danmu": lambda cid: asked.append("danmu") or [
                {"text": "正义必胜"}, {"text": "正义必胜"}, {"text": "原来正义必胜出自比赛"}, {"text": "哈哈"}],
            "comments": lambda aid, pages=3: asked.append("comments") or [
                {"text": "前排", "likes": 3}, {"text": "正义必胜的意思是  打气", "likes": 90},
                {"text": "前排", "likes": 1}],
            "audio_url": lambda bvid, cid: asked.append("audio") or "https://upos.example/64.m4s",
            "download": lambda url, path: asked.append("download") or save(path),
        }
        for name, fake in fakes.items():
            patcher = mock.patch.object(bilibili, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        return asked

    def test_a_video_is_read_once_with_its_subtitles_comments_and_danmu(self):
        asked = self.fake_site()
        found = explainers.read("BV1explain01", "正义必胜")
        self.assertEqual(asked, ["page", "subtitles", "danmu", "comments"])
        self.assertEqual((found["said"], found["heard"]), (QUOTE, "subtitles"))
        self.assertEqual(found["comments"], [{"text": "正义必胜的意思是 打气", "likes": 90},
                                             {"text": "前排", "likes": 3}])  # most liked first
        self.assertEqual(found["danmu"], ["正义必胜", "原来正义必胜出自比赛", "哈哈"])
        seen = explainers.load()["seen"]
        # The explainers beside it and in its collection, each with where it was seen
        self.assertEqual({bvid: video["how"] for bvid, video in seen.items()},
                         {"BV1explain02": "related", "BV1explain05": "collection"})
        self.assertEqual(explainers.read("BV1explain01", "正义必胜", hearing=True), found)
        self.assertEqual(len(asked), 4)  # read once: the second time it comes from the cache

    def test_without_subtitles_a_video_is_heard_and_the_audio_deleted(self):
        asked = self.fake_site(subtitles=False)
        heard = []

        def hear(path, phrase):
            with open(path, "rb") as f:
                heard.append((os.path.basename(path), f.read(), phrase))
            return "正义必胜就是给队伍打气"

        with mock.patch.object(explainers, "hear", side_effect=hear):
            found = explainers.read("BV1explain01", "正义必胜", hearing=False)
            self.assertEqual((found["said"], found["heard"]), ("", ""))  # not wanted
            found = explainers.read("BV1explain01", "正义必胜", hearing=True)  # Whisper now
        self.assertEqual(heard, [("BV1explain01.m4a", b"audio", "正义必胜")])
        self.assertEqual((found["said"], found["heard"]), ("正义必胜就是给队伍打气", "audio"))
        self.assertEqual(asked, ["page", "danmu", "comments", "audio", "download"])
        self.assertEqual(os.listdir(os.path.join(surf.SURF_DIR, "explainers", "audio")), [])
        self.assertEqual(explainers.read("BV1explain01")["heard"], "audio")  # kept

    def test_a_long_video_isnt_heard_and_a_failure_to_hear_isnt_fatal(self):
        self.fake_site(subtitles=False, duration=3600)
        with mock.patch.object(explainers, "hear") as hear:
            self.assertEqual(explainers.read("BV1explain01", hearing=True)["said"], "")
        hear.assert_not_called()
        os.remove(explainers.video_file("BV1explain01"))
        self.fake_site(subtitles=False)
        with mock.patch.object(explainers, "hear", side_effect=RuntimeError("no model")), \
                mock.patch("builtins.print") as printed:
            self.assertEqual(explainers.read("BV1explain01", hearing=True)["said"], "")
        self.assertIn("Whisper couldn't hear BV1explain01", printed.call_args.args[0])


# -- summing up and judging ---------------------------------------------------------------

class FakeModel:
    """Stands in for judging._ask. Summing up: a video whose title asks 是什么梗 and that says
    something explains the phrase; another one doesn't. Judging: fpx is a name, and a meme's
    meaning is what the videos say, or else a guess."""

    def __init__(self, quote=QUOTE):
        self.quote = quote
        self.summed, self.explained, self.calls = {}, {}, 0

    def __call__(self, messages, model):
        self.calls += 1
        question = json.loads(messages[1]["content"])
        if messages[0]["content"] == explainers.SUMMARY:
            self.summed[question["title"]] = question
            if "是什么梗" in question["title"] and question["said"]:
                return json.dumps({"about": True, "meaning": FROM_VIDEO, "origin": "2025 年的比赛",
                                   "english": "a chant", "quote": self.quote},
                                  ensure_ascii=False)
            return json.dumps({"about": False, "meaning": "别的东西", "quote": "x"})
        if messages[0]["content"].startswith(judging.EXPLAIN.split("\n", 1)[0]):  # rules may follow
            self.explained[question["phrase"]] = question
            if question["phrase"] == "fpx":
                return json.dumps({"kind": "name", "why": "a team"})
            meaning = question["videos"][0]["says"] if question["videos"] else GUESS
            return json.dumps({"kind": "meme", "meaning": meaning, "english": "a chant",
                               "literal": "", "why": "..."}, ensure_ascii=False)
        return json.dumps({"answers": []})


class ExplainTest(Folder):
    def setUp(self):
        super().setUp()
        self.model = FakeModel()
        for patcher in (mock.patch.object(judging, "_ask", self.model),
                        mock.patch.object(judging, "MODEL", "deepseek-r1:14b"),
                        mock.patch.object(judging, "_get_json",
                                          lambda path: {"models": [{"name": "deepseek-r1:14b"}]}),
                        mock.patch.object(explainers, "can_hear", return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.read = []
        self.zones = {}  # bvid: (zone, tags) of a video that isn't in 电子竞技

        def read(bvid, phrase="", hearing=False):
            self.read.append(bvid)
            zone, tags = self.zones.get(bvid, ("电子竞技", []))
            return {"bvid": bvid, "url": f"https://www.bilibili.com/video/{bvid}",
                    "title": self.titles[bvid], "author": "up", "desc": "", "tags": tags,
                    "zone": zone,
                    "said": f"今天讲讲{phrase}。{QUOTE}" if "梗" in self.titles[bvid] else "",
                    "heard": "subtitles", "comments": [{"text": "前排", "likes": 1}],
                    "danmu": []}

        for patcher in (mock.patch.object(explainers, "read", side_effect=read),
                        mock.patch.object(bilibili, "search_videos", return_value=[])):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.titles = {"BV1explain01": "正义必胜是什么梗？", "BV1explain02": "正义必胜名场面 出处",
                       "BV1linked001": "看完就懂"}
        explainers.remember([video(bvid, title) for bvid, title in self.titles.items()])

    def write_run(self):
        """What a run found: 正义必胜, a chant only ever sent on its own, and fpx, a name."""
        now = int(time.time())
        lines = {"BV1aaaaaaaaa": ["正义必胜", "正义必胜正义必胜", "fpx加油", "FPX 这波可以"],
                 "BV1bbbbbbbbb": ["正义必胜！", "fpx要赢了", "fpx这波有点东西"]}
        videos = {}
        for bvid, texts in lines.items():
            videos[bvid] = {"game": "lol", "title": "英雄联盟 比赛", "pubdate": now - DAY,
                            "url": f"https://www.bilibili.com/video/{bvid}"}
            os.makedirs(os.path.dirname(surf.messages_path(bvid)), exist_ok=True)
            with open(surf.messages_path(bvid), "w", encoding="utf-8") as f:
                f.writelines(json.dumps({"id": f"{bvid}{n}", "kind": "danmu", "who": f"{n}",
                                         "text": text, "sent": now - DAY + n},
                                        ensure_ascii=False) + "\n" for n, text in enumerate(texts))
        surf._save_json(surf.VIDEOS_FILE, videos)
        surf._save_json(surf.CANDIDATES_FILE, {"videos": videos, "candidates": [
            {"phrase": phrase, "game": "lol", "status": "first look", "people": 5, "alone": 0.9,
             "videos": 2, "score": score, "variants": [],
             "examples": [{"text": phrase, "video": "BV1aaaaaaaaa", "kind": "danmu"}]}
            for phrase, score in (("正义必胜", 10.0), ("fpx", 20.0))]})

    def quietly(self, call, *args, **options):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            found = call(*args, **options)
        return found, printed.getvalue()

    def test_a_video_explains_a_meme_the_judge_could_only_guess_and_accept_takes_it(self):
        self.write_run()
        verdicts, _ = self.quietly(memelearner.judge)
        chant = {c["phrase"]: c["judge"] for c in verdicts}["正义必胜"]
        self.assertEqual((chant["verdict"], chant["meaning"], chant["guess"]),
                         ("untested", GUESS, True))
        found, printed = self.quietly(memelearner.explain)
        # Only the meme: no video explains a name
        self.assertEqual(list(found), ["lol:正义必胜"])
        self.assertEqual(self.read, ["BV1explain01", "BV1explain02"])
        summary, other = found["lol:正义必胜"]
        self.assertEqual((summary["about"], summary["meaning"], summary["origin"],
                          summary["quote"], summary["url"]),
                         (True, FROM_VIDEO, "2025 年的比赛", QUOTE,
                          "https://www.bilibili.com/video/BV1explain01"))
        self.assertEqual((other["about"], other["meaning"], other["quote"]), (False, "", ""))
        shown = self.model.summed["正义必胜是什么梗？"]
        self.assertEqual((shown["phrase"], shown["game"]), ("正义必胜", judging.GAMES["lol"]))
        self.assertIn(QUOTE, shown["said"])
        self.assertIn(f"正义必胜是什么梗？ [read its subtitles]: {FROM_VIDEO} (出自 2025 年的比赛)",
                      printed)
        self.assertIn("1 of 1 phrases are explained by a video now.", printed)
        # ... and judged again, with what the video says
        asked = self.model.explained["正义必胜"]
        self.assertEqual(asked["videos"], [{"title": "正义必胜是什么梗？", "says": FROM_VIDEO,
                                            "origin": "2025 年的比赛"}])
        chant = {c["phrase"]: c for c in memelearner.candidates()}["正义必胜"]["judge"]
        self.assertEqual((chant["verdict"], chant["meaning"], chant["guess"]),
                         ("untested", FROM_VIDEO, False))
        self.assertEqual(chant["videos"], [{"url": "https://www.bilibili.com/video/BV1explain01",
                                            "title": "正义必胜是什么梗？", "says": FROM_VIDEO}])
        self.assertIn("from 1 video explaining it, like 正义必胜是什么梗？", judging.untested(chant))
        self.assertEqual(memelearner.accept("正义必胜")["meaning"], FROM_VIDEO)

    def test_a_video_about_where_a_meme_comes_from_is_read_for_it(self):
        self.write_run()
        self.titles["BV1explain08"] = "千言万语感谢现役是什么梗"
        explainers.remember([video("BV1explain08", "千言万语感谢现役是什么梗")])
        last = surf._load_json(surf.CANDIDATES_FILE, {})
        last["candidates"].append({
            "phrase": "千言万语感谢多兰", "game": "lol", "people": 5, "videos": 2, "score": 5.0,
            "variants": [], "examples": [{"text": "千言万语感谢多兰", "video": "BV1aaaaaaaaa"}],
            "judge": {"verdict": "untested", "kind": "meme", "meaning": GUESS, "guess": True,
                      "source": {"phrase": "千言万语感谢现役", "how": "guess"}}})
        surf._save_json(surf.CANDIDATES_FILE, last)
        found, printed = self.quietly(memelearner.explain, ["千言万语感谢多兰"])
        summary = found["lol:千言万语感谢多兰"][0]
        self.assertEqual((summary["for"], summary["about"], summary["meaning"]),
                         ("千言万语感谢现役", True, FROM_VIDEO))
        # The video was read and summed up for its source, the phrase it explains
        self.assertEqual(self.model.summed["千言万语感谢现役是什么梗"]["phrase"], "千言万语感谢现役")
        self.assertIn("which it may come from", printed)
        self.assertIn("0 of 1 phrases are explained by a video now.\n1 more have a video about "
                      "where they may come from.", printed)
        # Judged again: the model sees what the video says, and which phrase it is about
        asked = self.model.explained["千言万语感谢多兰"]
        self.assertEqual(asked["videos"], [{"title": "千言万语感谢现役是什么梗", "says": FROM_VIDEO,
                                            "origin": "2025 年的比赛", "about": "千言万语感谢现役"}])
        verdict = next(c["judge"] for c in memelearner.candidates()
                       if c["phrase"] == "千言万语感谢多兰")
        # A video about its source doesn't back the meaning of the meme itself
        self.assertEqual((verdict["guess"], verdict["videos"][0]["for"]), (True, "千言万语感谢现役"))
        self.assertIn("only the model's guess", judging.untested(verdict))
        # ... and doesn't count as explaining it: it is looked up again later
        self.assertNotIn("千言万语感谢多兰", [c["phrase"] for c in explainers._wanted(
            None, None, 10, False, explainers.load())])  # looked up lately
        entry = explainers.load()["phrases"]["lol:千言万语感谢多兰"]
        entry.pop("looked")
        data = explainers.load()
        data["phrases"]["lol:千言万语感谢多兰"] = entry
        explainers._save(data)
        self.assertIn("千言万语感谢多兰", [c["phrase"] for c in explainers._wanted(
            None, None, 10, False, explainers.load())])

    def test_what_was_read_and_judged_isnt_done_again(self):
        self.write_run()
        self.quietly(memelearner.judge)
        self.quietly(memelearner.explain)
        calls = self.model.calls
        found, printed = self.quietly(memelearner.explain)
        self.assertEqual((found, self.model.calls), ({}, calls))  # explained already
        self.assertIn("Nothing to look up", printed)
        self.quietly(memelearner.judge)
        self.assertEqual(self.model.calls, calls)  # no new video: the verdicts stand
        found, _ = self.quietly(memelearner.explain, again=True)
        self.assertEqual(len(found["lol:正义必胜"]), 2)  # summed up again
        self.assertEqual(len(explainers.load()["phrases"]["lol:正义必胜"]["videos"]), 2)
        self.assertEqual(self.model.calls, calls + 2)  # the same summaries: no judging again
        # A video that says something else now is judged by again
        with mock.patch(__name__ + ".FROM_VIDEO", "后来视频改口了"):
            self.quietly(memelearner.explain, again=True)
        self.assertEqual(self.model.explained["正义必胜"]["videos"][0]["says"], "后来视频改口了")

    def test_a_video_that_isnt_about_games_is_skipped_and_written_down(self):
        # 汽车人 in the manga 刃牙 (what the web found for it on 2026-11-11), and in LoL
        self.titles.update({"BV1hanma0001": "汽车人是什么梗？", "BV1lol000001": "汽车人是什么梗"})
        self.zones["BV1hanma0001"] = ("动画", ["刃牙", "德川光成"])
        self.zones["BV1lol000001"] = ("", ["英雄联盟", "LPL"])  # its tags say it
        explainers.remember([video("BV1hanma0001", "汽车人是什么梗？", plays=999),
                             video("BV1lol000001", "汽车人是什么梗")])
        found, printed = self.quietly(memelearner.explain, ["汽车人"], games=["lol"],
                                      judge=False)
        self.assertEqual(self.read, ["BV1hanma0001", "BV1lol000001"])  # the busier one first
        self.assertEqual([summary["bvid"] for summary in found["lol:汽车人"]], ["BV1lol000001"])
        self.assertNotIn("汽车人是什么梗？", self.model.summed)  # the model never saw it
        entry = explainers.load()["phrases"]["lol:汽车人"]
        [dropped] = entry["dropped"]
        self.assertEqual((dropped["bvid"], dropped["url"], dropped["title"]),
                         ("BV1hanma0001", "https://www.bilibili.com/video/BV1hanma0001",
                          "汽车人是什么梗？"))
        self.assertIn("not about games", dropped["why"])
        self.assertIn("(zone 动画; tags 刃牙, 德川光成)", dropped["why"])
        # Both written down with how they were found: seen beside another video
        self.assertEqual((dropped["found"], found["lol:汽车人"][0]["found"]),
                         ("related", "related"))
        self.assertIn("skipped BV1hanma0001  汽车人是什么梗？: not about games", printed)
        # It isn't read again, unless asked to (again)
        self.read.clear()
        _, printed = self.quietly(memelearner.explain, ["汽车人"], games=["lol"], judge=False)
        self.assertEqual(self.read, [])
        self.assertIn("no new video (read 2 before)", printed)
        self.quietly(memelearner.explain, ["汽车人"], games=["lol"], judge=False, again=True)
        self.assertEqual(self.read, ["BV1hanma0001", "BV1lol000001"])
        # A link you give is summed up all the same
        self.read.clear()
        found, _ = self.quietly(memelearner.explain, ["汽车人"], games=["lol"], judge=False,
                                links={"汽车人": ["BV1hanma0001"]})
        self.assertEqual([summary["bvid"] for summary in found["lol:汽车人"]], ["BV1hanma0001"])
        self.assertNotIn("dropped", [k for k, v in explainers.load()["phrases"]["lol:汽车人"]
                                     .items() if v])  # summed up now: not dropped any more

    def test_at_most_tries_times_videos_are_read_for_a_phrase(self):
        for n in range(8):
            bvid = f"BV1hanma{n:04d}"
            self.titles[bvid] = "汽车人是什么梗"
            self.zones[bvid] = ("动画", ["刃牙"])
            explainers.remember([video(bvid, "汽车人是什么梗", plays=100 - n)])
        found, printed = self.quietly(memelearner.explain, ["汽车人"], games=["lol"],
                                      judge=False, videos=1)
        self.assertEqual(len(self.read), explainers.TRIES)
        self.assertEqual(found, {})
        self.assertIn("0 of 1 phrases are explained by a video now.", printed)

    def test_a_link_is_read_for_its_phrase_without_looking(self):
        self.write_run()
        with mock.patch.object(bilibili, "search_videos") as search:
            found, _ = self.quietly(memelearner.explain, ["正义必胜"], judge=False,
                                    links={"正义必胜": ["https://b23.tv/x BV1linked001"]})
        search.assert_not_called()
        self.assertEqual(self.read, ["BV1linked001"])  # only the link, not the ones seen
        self.assertFalse(found["lol:正义必胜"][0]["about"])  # 看完就懂 says nothing about it
        self.assertNotIn("正义必胜", self.model.explained)  # not judged again

    def test_a_phrase_that_isnt_a_candidate_is_explained_but_not_judged(self):
        self.write_run()
        self.titles["BV1explain07"] = "雪豹是什么梗"
        explainers.remember([video("BV1explain07", "雪豹是什么梗")])
        found, printed = self.quietly(memelearner.explain, ["雪豹"], games=["lol"])
        self.assertTrue(found["lol:雪豹"][0]["about"])
        self.assertNotIn("Nothing to judge", printed)
        self.assertEqual(self.model.explained, {})

    def test_a_quote_the_video_doesnt_contain_is_dropped(self):
        self.model.quote = "视频里没有这句话"
        self.write_run()
        found, _ = self.quietly(memelearner.explain, ["正义必胜"], judge=False)
        self.assertEqual(found["lol:正义必胜"][0]["quote"], "")
        self.assertEqual(found["lol:正义必胜"][0]["meaning"], FROM_VIDEO)

    def test_the_phrases_that_need_a_video_most_come_first(self):
        surf._save_json(surf.CANDIDATES_FILE, {"candidates": [
            {"phrase": phrase, "game": "lol", "score": score, "variants": [],
             "judge": verdict} for phrase, score, verdict in (
                ("tested", 90, {"verdict": "meme", "meaning": "m"}),
                ("unjudged", 80, None),
                ("watched", 70, {"verdict": "watching"}),
                ("guessed", 60, {"verdict": "untested", "meaning": "m", "guess": True}),
                ("told", 50, {"verdict": "untested", "meaning": "m", "guess": False}),
                ("unknown", 40, {"verdict": "untested", "meaning": ""}),
                ("a name", 99, {"verdict": "not a meme", "kind": "name"}))] + [
            {"phrase": "人类XX", "game": "lol", "score": 95, "kind": "template",
             "variants": [{"phrase": "人类必胜", "fill": "必胜"}],
             "judge": {"verdict": "untested", "meaning": ""}}]})
        wanted = explainers._wanted(None, None, 10, False, explainers.load())
        self.assertEqual([c["phrase"] for c in wanted],
                         ["guessed", "unknown", "watched", "unjudged", "tested", "told"])
        self.assertEqual(len(explainers._wanted(None, None, 2, False, explainers.load())), 2)
        made_up = explainers._wanted(["雪豹！"], {"lol"}, 10, False, explainers.load())
        self.assertEqual(made_up, [{"phrase": "雪豹", "game": "lol", "variants": [],
                                    "made_up": True}])

    def test_without_the_model_nothing_is_read(self):
        self.write_run()
        with mock.patch.object(judging, "_get_json", lambda path: {"models": []}):
            with self.assertRaisesRegex(memelearner.ModelUnavailable, "ollama pull"):
                self.quietly(memelearner.explain, ["正义必胜"])
        self.assertEqual(self.read, [])

    def test_the_local_model_sums_up_when_deepseek_cant_be_reached(self):
        self.write_run()
        online, local = "deepseek/deepseek-flash", judging.LOCAL_MODEL
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):  # no key
            with self.assertRaisesRegex(memelearner.ModelUnavailable,
                                        f"DEEPSEEK_API_KEY.*ollama pull {local}"):
                self.quietly(memelearner.explain, ["正义必胜"], model=online)
            self.assertEqual(self.read, [])  # nothing is read that no model could sum up
            with mock.patch.object(judging, "_get_json",
                                   lambda path: {"models": [{"name": local}]}):
                found, printed = self.quietly(memelearner.explain, ["正义必胜"], model=online)
        self.assertIn(f"So {local}, the model on this computer, sums the videos up instead.",
                      printed)
        self.assertEqual({summary["model"] for summary in found["lol:正义必胜"]}, {local})
        chant = {c["phrase"]: c for c in memelearner.candidates()}["正义必胜"]["judge"]
        self.assertEqual((chant["model"], chant["meaning"]), (local, FROM_VIDEO))

    def test_the_local_model_sums_up_the_rest_when_deepseek_stops_answering(self):
        self.write_run()
        online, local = "deepseek/deepseek-flash", judging.LOCAL_MODEL
        answered = []

        def ask(messages, model):
            if judging.online(model):
                if answered:  # the balance ran out after one answer
                    raise judging._Unreachable(f"{model}: the balance has run out")
                answered.append(model)
            return self.model(messages, model)

        with mock.patch.object(judging, "_ask", ask), \
                mock.patch.object(judging, "_call_online",
                                  return_value={"data": [{"id": "deepseek-flash"}]}), \
                mock.patch.object(judging, "_get_json",
                                  lambda path: {"models": [{"name": local}]}):
            found, printed = self.quietly(memelearner.explain, ["正义必胜"], model=online)
        self.assertEqual([summary["model"] for summary in found["lol:正义必胜"]],
                         [online, local])
        self.assertIn(f"So {local}, the model on this computer, sums the rest of the videos up "
                      "instead.", printed)
        chant = {c["phrase"]: c for c in memelearner.candidates()}["正义必胜"]["judge"]
        self.assertEqual(chant["model"], local)  # the judge has it stand in too

    def run_cli(self, *args):
        printed = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(printed):
            try:
                cli.main(list(args))
            except SystemExit as stop:
                code = stop.code
        return code, printed.getvalue()

    def test_the_command_line(self):
        self.write_run()
        code, printed = self.run_cli("explain", "正义必胜", "--video", "BV1linked001",
                                     "--no-judge")
        self.assertEqual((code, self.read), (0, ["BV1linked001"]))
        self.assertIn("看完就懂: doesn't explain 正义必胜", printed)
        code, printed = self.run_cli("explain", "正义必胜", "fpx", "--video", "BV1linked001")
        self.assertIn("give the one phrase", str(code))
        self.run_cli("judge")  # fpx is a name now, which no video explains
        awake = []
        with mock.patch.object(judging, "_execution_state", awake.append):
            code, printed = self.run_cli("explain", "--top", "1")
        self.assertEqual(code, 0)
        self.assertIn("1 of 1 phrases are explained by a video now.", printed)
        self.assertIn("from 1 video explaining it", printed)  # judged again
        self.assertEqual(awake, [judging.STAY_AWAKE, judging.MAY_SLEEP])  # Windows stayed up
        with mock.patch.object(judging, "_get_json", lambda path: {"models": []}):
            code, printed = self.run_cli("explain", "fpx")
        self.assertEqual(code, 1)
        self.assertIn("Couldn't ask the model", printed)


class HearTest(unittest.TestCase):
    def test_whisper_moves_to_the_processor_when_the_graphics_card_fails(self):
        class Segment:
            text = " 正义必胜 "

        class Model:
            def __init__(self, device):
                self.device = device

            def transcribe(self, path, **options):
                self.options = options
                if self.device == "cuda":
                    raise RuntimeError("CUDA failed with error no kernel image is available")
                return iter([Segment(), Segment()]), None

        loaded = []

        def load(device):
            loaded.append(device)
            return Model(device)

        with mock.patch.object(explainers, "_whisper", None), \
                mock.patch.object(explainers, "_load_whisper", side_effect=load), \
                mock.patch("builtins.print"):
            self.assertEqual(explainers.hear("a.m4a", "正义必胜"), "正义必胜 正义必胜")
            self.assertEqual(explainers._whisper[1], "cpu")
            self.assertEqual(explainers._whisper[0].options["language"], "zh")
            self.assertIn("正义必胜", explainers._whisper[0].options["initial_prompt"])
        self.assertEqual(loaded, ["cuda", "cpu"])


if __name__ == "__main__":
    unittest.main()
