"""Only the unambiguous, visible fields of a local article can identify a correction."""

import unittest

from stock_pick_lab.article_feed import MAX_FEED_BYTES, normalize_url, parse_articles

ATOM = "http://www.w3.org/2005/Atom"
STORY = "https://news.example/Story?lang=en&rev=3"
LINK = STORY.replace("&", "&amp;")


def rss(items):
    return f'<rss version="2.0" xmlns:m="urn:media"><channel>{items}</channel></rss>'.encode()


def atom(entries):
    return f'<feed xmlns="{ATOM}" xmlns:m="urn:media">{entries}</feed>'.encode()


class ArticleFeedTests(unittest.TestCase):
    def test_invisible_or_fragmented_text_cannot_withdraw_a_score(self):
        for title in ("\u200b", "C\u200bity", "…", "A" * 2049):
            data = rss(f"<item><title>{title}</title><link>{LINK}</link></item>")
            self.assertEqual(parse_articles(data)["skipped"], 1)

    def test_rss_matches_the_article_across_titles_without_selecting_a_revision(self):
        data = rss(f"""
            <m:item><title>Wrong</title><link>{LINK}</link></m:item>
            <summary><item><title>Wrong</title><link>{LINK}</link></item></summary>
            <item><m:title>Wrong</m:title><title>  Copper &amp; Zinc  </title>
              <m:link>https://other.example</m:link><link>{LINK}#intro</link></item>
            <item><title><![CDATA[訂正  —  Zinc]]></title><link>{LINK}#update</link></item>
        """)
        self.assertEqual(parse_articles(data), {
            "format": "rss", "entries": 2, "skipped": 0,
            "articles": [{"url": STORY, "title": "Copper & Zinc"}, {"url": STORY, "title": "訂正  —  Zinc"}],
        })

    def test_atom_namespaces_and_alternate_links(self):
        data = atom(f"""
            <entry xmlns=""><title>Wrong</title><link href="{LINK}"/></entry>
            <m:entry><m:title>Wrong</m:title></m:entry>
            <source><entry><title>Wrong</title><link href="{LINK}"/></entry></source>
            <entry><title type="text">Sapphire</title><m:title>Wrong</m:title>
              <link rel="self" href="https://unused.example"/>
              <link rel="enclosure" href="https://unused.example"/>
              <link rel="alternate" href="{LINK}"/><m:link href="https://unused.example"/>
            </entry>
            <a:entry xmlns:a="{ATOM}"><a:title>Revised</a:title><a:link href="{LINK}"/></a:entry>
        """)
        self.assertEqual(parse_articles(data), {
            "format": "atom", "entries": 2, "skipped": 0,
            "articles": [{"url": STORY, "title": "Sapphire"}, {"url": STORY, "title": "Revised"}],
        })

    def test_ambiguous_or_marked_up_fields_are_skipped_in_isolation(self):
        for wrapper, tag, link in ((rss, "item", f"<link>{LINK}</link>"), (atom, "entry", f'<link href="{LINK}"/>')):
            title = "<title>Alpha</title>"
            invalid = [title, link, "", title * 2 + link, title + link * 2, "<title> </title>" + link,
                       "<title>Alpha <m:name>Zinc</m:name></title>" + link,
                       "<title>Al<!--Not plain-->pha</title>" + link,
                       "<title><![CDATA[<b>Alpha</b>]]></title>" + link,
                       "<title>&lt;br/&gt;Beta</title>" + link,
                       f"<summary>{title}</summary>" + link, title + f"<summary>{link}</summary>"]
            if tag == "item":
                invalid += [title + f"<link>{LINK}<m:name/></link>", title + "<link>file:///story</link>"]
            else:
                invalid += [title + f'<link rel="self" href="{LINK}"/>',
                            title + f'<link href="{LINK}">https://other.example</link>',
                            title + f'<link href="{LINK}"><m:name/></link>',
                            title + f'<link rel="alternate" href="{LINK}"/>' + link,
                            '<title type="html">&lt;b&gt;Alpha&lt;/b&gt;</title>' + link,
                            title + f'<link m:href="{LINK}"/>', title + '<link href="relative/story"/>']
            data = wrapper("".join(f"<{tag}>{item}</{tag}>" for item in [*invalid, title + link]))
            with self.subTest(tag=tag):
                result = parse_articles(data)
                self.assertEqual(result["articles"], [{"title": "Alpha", "url": STORY}])
                self.assertEqual((result["entries"], result["skipped"]), (len(invalid) + 1, len(invalid)))

    def test_normalization_preserves_path_and_query_identity(self):
        self.assertEqual(normalize_url("HTTPS://NEWS.Example:443/Story?lang=en&rev=3#x"), STORY)
        self.assertEqual(normalize_url("http://news.Example:80#x"), "http://news.example/")
        self.assertEqual(normalize_url("https://[2001:db8::1]:443/?#x"), "https://[2001:db8::1]/?")
        for suffix in ("/", "/?", "/A", "/a", "/A/?", "/a%2Fb", "/a%2fb", "/?x=2&x=1", "/?x=1&x=2"):
            self.assertEqual(normalize_url("https://NEWS.example:8080" + suffix + "#part"),
                             "https://news.example:8080" + suffix)

    def test_malformed_and_non_article_links_are_refused(self):
        for value in (None, 1, "", "https:", "https:///x", "//news.example/x", "ftp://news.example/x",
                      "https://actor@news.example", "http://actor:pass@news.example/x",
                      "https://news.example/a b", "https://news.example/a\nb", r"https://news.example\x",
                      "https://news.example:65536/", "http://news.example:/", "http://news.example:bad",
                      "https://x..example/", "https://[invalid]", "https://[::1]suffix", "https://%40example/x",
                      "https://[v1.example]/", "https://[fe80::1%25eth0]/",
                      "https://news.example/x%2", "https://news.example/\u202ex"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_url(value)

    def test_malformed_feed_unsupported_roots_and_declarations_are_rejected(self):
        for content in (None, "", b" ", b"<rss/>", b"<rss><channel/><channel/></rss>",
                        b'<rss version="1.0"><channel/></rss>', b"<feed/>", b'<feed xmlns="urn:other"/>',
                        b"<rss><channel><item></channel></rss>", b"\xff" + rss(""), rss("").decode().encode("utf-16"),
                        b'<?xml version="1.0" encoding="latin1"?>' + rss(""), b"<!DOCTYPE rss>" + rss(""),
                        b'<!DOCTYPE rss [<!ENTITY company "Alpha">]>' + rss("<item>&company;</item>"),
                        rss("<item>&company;</item>")):
            with self.subTest(content=content), self.assertRaises(ValueError):
                parse_articles(content)

    def test_utf8_byte_limit_includes_the_whole_document(self):
        self.assertEqual(MAX_FEED_BYTES, 2 * 1024 * 1024)
        data = b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>' + rss("<title>東京</title>")
        data += b" " * (MAX_FEED_BYTES - len(data))
        self.assertEqual(parse_articles(data), {"format": "rss", "entries": 0, "skipped": 0, "articles": []})
        with self.assertRaises(ValueError):
            parse_articles(data + b" ")
