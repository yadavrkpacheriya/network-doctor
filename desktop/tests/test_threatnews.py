"""nd_threatnews: parse RSS+Atom, flag items touching Rakesh's stack, dedupe, degrade gracefully offline."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_threatnews as TN  # noqa: E402

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Critical SAP NetWeaver flaw exploited in the wild</title>
<description>A &lt;b&gt;critical&lt;/b&gt; SAP bug</description><link>http://x/sap</link>
<pubDate>Fri, 28 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Microsoft Outlook outage hits users worldwide</title>
<description>Outlook and Exchange Online down</description><link>http://x/out</link></item>
<item><title>New phishing kit targets banks</title><description>unrelated</description><link>http://x/ph</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>MikroTik RouterOS vulnerability patched</title><summary>winbox issue</summary>
<link rel="alternate" href="http://a/mt"/><updated>2026-11-28T00:00:00Z</updated></entry>
<entry><title>Hikvision camera firmware CVE</title><summary>ip camera bug</summary>
<link href="http://a/hik"/></entry>
</feed>"""


class ThreatNews(unittest.TestCase):
    def test_rss_and_atom_parse_and_classify(self):
        rss = TN.parse_feed(RSS, "CISA")
        atom = TN.parse_feed(ATOM, "News")
        self.assertEqual(len(rss), 3)
        self.assertEqual(len(atom), 2)
        titles = {i["title"]: i for i in rss + atom}
        self.assertIn("SAP / ERP", titles["Critical SAP NetWeaver flaw exploited in the wild"]["tags"])
        self.assertTrue(titles["Microsoft Outlook outage hits users worldwide"]["affects_you"])
        self.assertIn("MikroTik router", titles["MikroTik RouterOS vulnerability patched"]["tags"])
        self.assertIn("CCTV cameras / NVR", titles["Hikvision camera firmware CVE"]["tags"])
        # the unrelated item is not flagged
        self.assertFalse(titles["New phishing kit targets banks"]["affects_you"])
        # html stripped from the summary
        self.assertNotIn("<b>", titles["Critical SAP NetWeaver flaw exploited in the wild"]["summary"])
        # atom alternate link preferred
        self.assertEqual(titles["MikroTik RouterOS vulnerability patched"]["link"], "http://a/mt")

    def test_gather_puts_affecting_first_and_dedupes(self):
        def fetch(url):
            return ATOM if url == "ATOMURL" else RSS
        d = TN.gather(feeds=[("CISA", "rss1"), ("CISA", "rss1"), ("News", "ATOMURL")], fetch=fetch, now=lambda: 100)
        # duplicate feed -> titles deduped
        self.assertEqual(len([i for i in d["items"] if "SAP" in i["title"]]), 1)
        # every affecting item sorts ahead of the one non-affecting item
        first_non = next(k for k, i in enumerate(d["items"]) if not i["affects_you"])
        self.assertTrue(all(d["items"][k]["affects_you"] for k in range(first_non)))

    def test_one_dead_feed_does_not_break_the_rest(self):
        def fetch(url):
            if "bad" in url:
                raise OSError("no internet")
            return RSS
        d = TN.gather(feeds=[("Bad", "bad"), ("CISA", "cisa")], fetch=fetch, now=lambda: 1)
        self.assertTrue(d["items"])  # good feed still parsed

    def test_refresh_falls_back_to_cache_when_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            TN.save_cache(folder, {"generated": 10, "items": [{"title": "old", "tags": [], "affects_you": False}],
                                   "affecting": []})

            def dead(url):
                raise OSError("offline")
            out = TN.refresh(folder, feeds=[("X", "x")], fetch=dead, max_age_h=0)
            self.assertEqual(out["items"][0]["title"], "old")  # kept the cached list

    def test_bad_xml_returns_empty_not_crash(self):
        self.assertEqual(TN.parse_feed(b"not xml <<<", "X"), [])


if __name__ == "__main__":
    unittest.main()
