"""Tieba's small test (PR #16 step 6): can the bot read Tieba as a visitor, without
logging in, how much of it, and how many of the memes it learned are in what people write
there. Only a test: the bot doesn't read Tieba.

    py tools/tieba_test.py [--forums 抗压背锅,英雄联盟,lpl,无畏契约] [--threads 3] [--out DIR]

It needs aiotieba (Python 3.11 or newer; tieba-test.bat installs it in a folder of its
own) and memelearner on the path (for the learned memes). It never logs in (no BDUSS),
never posts and never solves a captcha: a forum that wants a login or a check is written
down as such. It reads little, a second and a half apart: for each forum one page of
threads (aiotieba, the app's way), the first page of floors of a few of the threads with
the most replies, with their top replies, one search in the forum for 是什么梗, and the
forum's web page once (the way a browser asks, to see whether the web works without
aiotieba).

Writes DIR/tieba.json (what it read: titles and texts, never who wrote them) and
DIR/tieba.md (what worked, what didn't, and the learned memes found).
"""

import argparse
import asyncio
import collections
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

FORUMS = ["抗压背锅", "英雄联盟", "lpl", "无畏契约"]
WAIT = 1.5  # seconds between two requests
SEARCH = "是什么梗"
BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/131.0 Safari/537.36")
CHECK_WORDS = ("安全验证", "wappass", "captcha", "verify")  # a page that wants a check
LOGIN_WORDS = ("登录", "login", "need_login", "未登录")


def _error(err):
    """What went wrong, for the record: {"kind", "code", "message", "login", "check"}."""
    code = getattr(err, "code", None)
    message = str(getattr(err, "msg", "") or err)
    said = message.lower()
    return {"kind": type(err).__name__, "code": code, "message": message[:300],
            "login": any(word in said for word in LOGIN_WORDS),
            "check": any(word in said for word in CHECK_WORDS)}


def _clean(text, longest=300):
    return " ".join(str(text or "").split())[:longest]


async def _read_forum(client, aiotieba, fname, threads_wanted, log):
    """One forum: its first page of threads, a few threads' floors, a search."""
    found = {"threads": [], "search": [], "errors": [], "listed": 0}
    threads = await client.get_threads(fname, rn=30, sort=aiotieba.ThreadSortType.REPLY)
    await asyncio.sleep(WAIT)
    if getattr(threads, "err", None):
        found["errors"].append(dict(_error(threads.err), step="threads"))
        log(f"  threads: failed ({found['errors'][-1]['message']})")
    else:
        found["listed"] = len(threads)
        log(f"  threads: {len(threads)} listed")
        listed = [t for t in threads if not t.is_top]
        busiest = sorted(listed, key=lambda t: -t.reply_num)[:threads_wanted]
        found["threads"] = [{"tid": t.tid, "title": _clean(t.title), "text": _clean(t.text),
                             "replies": t.reply_num, "posts": None} for t in listed]
        for thread in busiest:
            posts = await client.get_posts(thread.tid, rn=30, with_comments=True, comment_rn=10)
            await asyncio.sleep(WAIT)
            entry = next(t for t in found["threads"] if t["tid"] == thread.tid)
            if getattr(posts, "err", None):
                found["errors"].append(dict(_error(posts.err), step=f"posts {thread.tid}"))
                log(f"  floors of {thread.tid}: failed ({found['errors'][-1]['message']})")
                continue
            entry["posts"] = [{"floor": p.floor, "text": _clean(p.text),
                               "comments": [_clean(c.text) for c in p.comments]} for p in posts]
            replies = sum(len(p["comments"]) for p in entry["posts"])
            log(f"  floors of 「{entry['title'][:20]}」: {len(entry['posts'])} floors, "
                f"{replies} replies under them")
    search = await client.search_in_forum(fname, SEARCH, rn=20)
    await asyncio.sleep(WAIT)
    if getattr(search, "err", None):
        found["errors"].append(dict(_error(search.err), step="search"))
        log(f"  search {SEARCH}: failed ({found['errors'][-1]['message']})")
    else:
        found["search"] = [{"title": _clean(r.title), "text": _clean(r.text)} for r in search]
        log(f"  search {SEARCH}: {len(found['search'])} results")
    return found


def _web(fname):
    """The forum's web page, asked once the way a browser asks: {"status", "check": True
    when it wants a check (a captcha or a login), "threads": how many thread titles it
    shows, "error"}."""
    url = "https://tieba.baidu.com/f?" + urllib.parse.urlencode({"kw": fname, "ie": "utf-8"})
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER,
                                                   "Accept-Language": "zh-CN,zh;q=0.9"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            page = response.read(3_000_000).decode("utf-8", "replace")
            final = response.geturl()
            status = response.status
    except urllib.error.HTTPError as error:
        return {"status": error.code, "check": None, "threads": 0, "error": str(error)}
    except (urllib.error.URLError, OSError) as error:
        return {"status": None, "check": None, "threads": 0, "error": str(error)}
    wants = any(word in (final + page[:20000]).lower() for word in CHECK_WORDS)
    titles = re.findall(r'class="j_th_tit[^"]*"[^>]*title="([^"]+)"', page)
    return {"status": status, "check": wants, "threads": len(titles), "error": None,
            "final": final[:200]}


def _texts(forums):
    """Every text read, as (forum, text)."""
    for fname, found in forums.items():
        for thread in found.get("threads") or []:
            yield fname, thread["title"]
            if thread["text"] and thread["text"] != thread["title"]:
                yield fname, thread["text"]
            for post in thread.get("posts") or []:
                yield fname, post["text"]
                for comment in post["comments"]:
                    yield fname, comment
        for result in found.get("search") or []:
            yield fname, result["title"]
            yield fname, result["text"]


def _memes(forums):
    """The learned memes in what was read: {phrase: {"lines", "example"}}, and how many
    lines had any. None when memelearner can't be imported."""
    try:
        from memelearner import store
    except ImportError:
        return None, 0
    found, with_any, lines = {}, 0, 0
    for _, text in _texts(forums):
        if not text:
            continue
        lines += 1
        memes = store.find(text)
        with_any += bool(memes)
        for meme in memes:
            entry = found.setdefault(meme["phrase"], {"lines": 0, "example": text[:60]})
            entry["lines"] += 1
    return dict(sorted(found.items(), key=lambda item: -item[1]["lines"])), (with_any, lines)


def markdown(result):
    lines = [f"# 贴吧小测试（{result['made']}）", "",
             f"不登录读贴吧，aiotieba {result['aiotieba']}。每个吧：一页帖子、回复最多的几个帖子的第一页楼层"
             f"（带楼中楼）、吧内搜「{SEARCH}」、网页版一次。", "",
             "| 吧 | 帖子列表 | 读了楼层的帖子 | 楼层 | 楼中楼 | 搜索结果 | 网页版 | 出错 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for fname, found in result["forums"].items():
        read = [t for t in found.get("threads") or [] if t.get("posts")]
        floors = sum(len(t["posts"]) for t in read)
        replies = sum(len(p["comments"]) for t in read for p in t["posts"])
        web = found.get("web") or {}
        web_said = ("要验证" if web.get("check") else f"{web.get('status')}，{web.get('threads')} 个标题"
                    if web.get("status") else f"没打开（{web.get('error')}）")
        errors = "；".join(f"{e['step']}：{e['kind']} {e['code'] or ''} {e['message'][:60]}"
                          for e in found.get("errors") or []) or "没有"
        lines.append(f"| {fname} | {found.get('listed', 0)} | {len(read)} | {floors} | {replies} | "
                     f"{len(found.get('search') or [])} | {web_said} | {errors} |")
    memes, counted = result.get("memes"), result.get("counted") or [0, 0]
    lines += [""]
    if memes is None:
        lines.append("没找学过的梗（memelearner 没导入）。")
    else:
        lines += [f"一共 {counted[1]} 句，{counted[0]} 句里有学过的梗。", "",
                  "| 学过的梗 | 几句里有 | 例句 |", "| --- | --- | --- |"]
        lines += [f"| {phrase} | {entry['lines']} | {entry['example'].replace('|', '/')} |"
                  for phrase, entry in list(memes.items())[:40]]
    return "\n".join(lines) + "\n"


async def main_async(args):
    import aiotieba
    log = print
    result = {"made": time.strftime("%Y-%m-%d %H:%M"), "forums": {},
              "aiotieba": getattr(aiotieba, "__version__", "?")}
    async with aiotieba.Client() as client:  # no BDUSS: a visitor
        for fname in args.forums:
            log(f"{fname}吧:")
            try:
                found = await _read_forum(client, aiotieba, fname, args.threads, log)
            except Exception as error:  # anything else: written down, and on to the next
                found = {"threads": [], "search": [], "listed": 0,
                         "errors": [dict(_error(error), step="forum")]}
                log(f"  failed: {error!r}")
            found["web"] = _web(fname)
            web = found["web"]
            log("  web page: " + ("wants a check" if web["check"] else
                                  f"{web['status']}, {web['threads']} thread titles"
                                  if web["status"] else f"failed ({web['error']})"))
            time.sleep(WAIT)
            result["forums"][fname] = found
    result["memes"], result["counted"] = _memes(result["forums"])
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "tieba.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "tieba.md"), "w", encoding="utf-8") as f:
        f.write(markdown(result))
    if result["memes"] is not None:
        top = ", ".join(f"{p} {e['lines']}" for p, e in list(result["memes"].items())[:15])
        log(f"\n{result['counted'][0]} of {result['counted'][1]} lines have a learned meme: {top}")
    log(f"Written: {os.path.join(args.out, 'tieba.md')} and tieba.json")


def main():
    parser = argparse.ArgumentParser(description="Tieba's small test: read a little, no login")
    parser.add_argument("--forums", default=",".join(FORUMS),
                        help="the forums (吧) to read, by name, comma between (default %(default)s)")
    parser.add_argument("--threads", type=int, default=3,
                        help="threads to read the floors of, in each forum (default %(default)s)")
    parser.add_argument("--out", default=".", help="where to write tieba.json and tieba.md")
    args = parser.parse_args()
    args.forums = [f.strip() for f in args.forums.split(",") if f.strip()]
    if sys.version_info < (3, 11):
        sys.exit("aiotieba needs Python 3.11 or newer")
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
