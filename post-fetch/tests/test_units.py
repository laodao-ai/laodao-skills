"""不联网的纯函数测试，夹具是从真实笔记页裁出的最小数据（作者与评论者昵称已换成假名）。

运行：python3 -m unittest discover -s post-fetch/tests
"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import fetch  # noqa: E402
from platforms import FetchError, date_from_ms, iso_from_ms, xiaohongshu as xhs  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "note_page.html"
HTML = FIXTURE.read_text(encoding="utf-8")
URL = ("https://www.xiaohongshu.com/explore/6b0f9354000000002c02bb09"
       "?xsec_token=FAKE-token-for-tests=&xsec_source=app_share")


class StateExtraction(unittest.TestCase):
    def test_undefined_replaced_and_parsed(self):
        self.assertIn(":undefined", HTML)  # 夹具里确实带着 JS 的 undefined
        state = xhs.state_from_html(HTML)
        self.assertIsNone(state["widgetsX"])
        self.assertEqual(state["noteData"]["data"]["noteData"]["noteId"], "6b0f9354000000002c02bb09")

    def test_word_undefined_inside_string_kept(self):
        html = '<script>window.__INITIAL_STATE__={"a":"x,undefined,y","b":undefined}</script>'
        self.assertEqual(xhs.state_from_html(html), {"a": "x,undefined,y", "b": None})

    def test_escaped_quote_in_string(self):
        html = '<script>window.__INITIAL_STATE__={"a":"say \\"undefined\\" now","b":undefined}</script>'
        self.assertEqual(xhs.state_from_html(html), {"a": 'say "undefined" now', "b": None})

    def test_missing_state(self):
        with self.assertRaises(FetchError):
            xhs.state_from_html("<html>login</html>")

    def test_invalid_json(self):
        with self.assertRaises(FetchError):
            xhs.state_from_html("<script>window.__INITIAL_STATE__={bad}</script>")


class NoteType(unittest.TestCase):
    def setUp(self):
        self.state = xhs.state_from_html(HTML)

    def test_image_note_ok(self):
        self.assertEqual(xhs.note_from_state(self.state)["type"], "normal")

    def test_video_note_points_to_video_fetch(self):
        state = copy.deepcopy(self.state)
        state["noteData"]["data"]["noteData"]["type"] = "video"
        with self.assertRaisesRegex(FetchError, "video-fetch"):
            xhs.note_from_state(state)

    def test_empty_note_means_expired_token(self):
        state = {"noteData": {"data": {"noteData": {}}}}
        with self.assertRaisesRegex(FetchError, "xsec_token"):
            xhs.note_from_state(state)


class Resolve(unittest.TestCase):
    def test_keeps_token(self):
        note_id, canonical = xhs.resolve(URL)
        self.assertEqual(note_id, "6b0f9354000000002c02bb09")
        self.assertIn("xsec_token=FAKE-token-for-tests", canonical)

    def test_discovery_item_path(self):
        self.assertEqual(xhs.resolve(URL.replace("/explore/", "/discovery/item/"))[0], "6b0f9354000000002c02bb09")

    def test_missing_token_rejected(self):
        with self.assertRaisesRegex(FetchError, "xsec_token"):
            xhs.resolve("https://www.xiaohongshu.com/explore/6b0f9354000000002c02bb09")

    def test_missing_id_rejected(self):
        with self.assertRaises(FetchError):
            xhs.resolve("https://www.xiaohongshu.com/user/profile/abc?xsec_token=x")

    def test_share_text_and_platform(self):
        text = "逼自己练完这52页 " + URL + " 复制后打开【小红书】查看笔记！"
        self.assertEqual(fetch.extract_url(text), URL)
        self.assertIs(fetch.find_platform(URL), xhs)
        self.assertIsNone(fetch.find_platform("https://example.com/xiaohongshu.com"))
        self.assertIsNone(fetch.extract_url("没有链接"))


class Topics(unittest.TestCase):
    def test_restore(self):
        self.assertEqual(xhs.restore_topics("正文\n#SQL[话题]# #数据分析[话题]#"), "正文\n#SQL #数据分析")

    def test_empty(self):
        self.assertEqual(xhs.restore_topics(None), "")

    def test_tag_names(self):
        self.assertEqual(xhs.tag_names({"tagList": [{"name": "a"}, {"id": "x"}, {"name": "b"}]}), ["a", "b"])


class ParseCount(unittest.TestCase):
    def test_cases(self):
        for text, expected in [
            ("262", (262, False)), ("4,404", (4404, False)), ("20.2K", (20200, True)),
            ("1.2万", (12000, True)), ("10万+", (100000, True)), ("", (None, False)), ("赞", (None, False)),
        ]:
            self.assertEqual(xhs.parse_count(text), expected, text)

    def test_non_string(self):
        self.assertEqual(xhs.parse_count(None), (None, False))
        self.assertEqual(xhs.parse_count(5), (5, False))
        self.assertEqual(xhs.parse_count(True), (None, False))


class Stats(unittest.TestCase):
    def test_from_fixture(self):
        note = xhs.note_from_state(xhs.state_from_html(HTML))
        stats = xhs.stats_from_note(note)
        self.assertIsNone(stats["views"])
        self.assertEqual((stats["likes"], stats["favorites"], stats["comments"], stats["shares"]), (68, 12000, 34, 9))
        self.assertEqual(stats["approximate"], ["favorites"])
        self.assertEqual(stats["extra"]["raw"]["collectedCount"], "1.2万")

    def test_no_interact_info(self):
        self.assertIsNone(xhs.stats_from_note({}))


class Times(unittest.TestCase):
    def test_ms(self):
        self.assertEqual(date_from_ms(1796182868000), "2026-12-02")
        self.assertEqual(iso_from_ms(1796182868000), "2026-12-02T11:41:08+08:00")
        self.assertIsNone(date_from_ms(None))
        self.assertIsNone(iso_from_ms("x"))


class Images(unittest.TestCase):
    def setUp(self):
        self.images = xhs.note_from_state(xhs.state_from_html(HTML))["imageList"]

    def test_fallback_is_h5_dtl(self):
        self.assertTrue(xhs.fallback_url(self.images[0]).endswith("!h5_1080jpg"))

    def test_live_video_url(self):
        self.assertIsNone(xhs.live_video_url(self.images[0]))
        self.assertEqual(xhs.live_video_url(self.images[1]), "http://sns-video-qc.xhscdn.com/stream/fake-live-1.mp4")

    def test_live_without_stream_is_none(self):
        self.assertIsNone(xhs.live_video_url({"livePhoto": True, "stream": {}}))

    def test_live_other_codec(self):
        image = {"livePhoto": True, "stream": {"h265": [{"masterUrl": "u265"}]}}
        self.assertEqual(xhs.live_video_url(image), "u265")


class Comments(unittest.TestCase):
    def test_comments_with_replies(self):
        comments = xhs.comments_from_state(xhs.state_from_html(HTML))
        self.assertEqual(len(comments), 2)
        first = comments[0]
        self.assertEqual(first["author"], "评论者甲")
        self.assertEqual(first["content"], "求分享")
        self.assertEqual(first["ip_location"], "山西")
        self.assertTrue(first["time"].endswith("+08:00"))
        self.assertEqual(first["replies"][0]["author"], "测试作者")
        self.assertNotIn("replies", first["replies"][0])

    def test_no_comment_data(self):
        self.assertEqual(xhs.comments_from_state({"noteData": {"data": {}}}), [])


class RenderPost(unittest.TestCase):
    def meta(self):
        state = xhs.state_from_html(HTML)
        note = xhs.note_from_state(state)
        return {
            "url": URL, "title": note["title"], "author": "测试作者", "published": "2026-12-02",
            "ip_location": "上海", "description": xhs.restore_topics(note["desc"]), "tags": xhs.tag_names(note),
            "images": [{"file": "01.png", "live_video": None}, {"file": "02.jpg", "live_video": "02.mp4"}],
            "stats": dict(xhs.stats_from_note(note), fetched_at="2026-12-05T12:26:07+08:00"),
            "comments": xhs.comments_from_state(state), "fetched_at": "2026-12-05T12:26:07+08:00",
        }

    def test_post_md(self):
        text = fetch.render_post_md(self.meta())
        self.assertIn("# 逼自己练完这52页，你的SQL就很牛了！", text)
        self.assertIn("属地：上海", text)
        self.assertIn("| 浏览 | 不公开或未取到 |", text)
        self.assertIn("| 收藏 | 12,000（约数） |", text)
        self.assertLess(text.index("![第 1 张](images/01.png)"), text.index("![第 2 张](images/02.jpg)"))
        self.assertIn("[实况视频](images/02.mp4)", text)
        self.assertIn("- **评论者甲**，山西：求分享", text)
        self.assertIn("  - **测试作者**", text)


class MainErrors(unittest.TestCase):
    def run_main(self, args):
        old = sys.argv
        sys.argv = ["fetch.py", *args]
        try:
            fetch.main()
        finally:
            sys.argv = old

    def test_no_url(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_main(["没有链接"])
        self.assertIn("没有找到", str(cm.exception.code))

    def test_missing_token_exit(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_main(["https://www.xiaohongshu.com/explore/6b0f9354000000002c02bb09"])
        self.assertIn("xsec_token", str(cm.exception.code))

    def test_nonempty_output_dir_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "x.txt").write_text("a")
            with self.assertRaises(SystemExit) as cm:
                self.run_main([URL, "--output", tmp])
            self.assertIn("已存在且不为空", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
