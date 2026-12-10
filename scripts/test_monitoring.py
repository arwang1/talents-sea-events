import json
import os
from datetime import date
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import update
from discovery import daily_queries, discover, search_web
from editorial import enrich


def fixture(city="Riyadh", venue="RECC Malham", state="EventScheduled"):
    item = {"@type":"Event", "name":"Future AI Summit", "startDate":"2099-04-12",
            "location":{"name":venue, "address":{"addressLocality":city, "addressCountry":"SA"}},
            "eventStatus":state}
    return update.Page('<script type="application/ld+json">' + json.dumps(item) + '</script>'
                       '<a href="/register">Register now</a>', "https://example.gov.sa/events/ai-summit")


class MonitoringTests(unittest.TestCase):
    def test_all_regions_and_malham(self):
        self.assertEqual(len(update.REGIONS), 13)
        for region, cities in update.REGIONS.items():
            for city in cities:
                self.assertEqual(update.geography(city), (region, city))
        self.assertEqual(update.geography("Riyadh", venue="RECC Malham"), ("الرياض", "ملهم"))

    def test_strict_extraction_and_lifecycle(self):
        source = {"name":"test", "url":"https://example.gov.sa/"}
        event = update.extract(fixture(), source, {})[0]
        self.assertEqual((event["region"], event["city"], event["registrationStatus"]), ("الرياض", "ملهم", "مفتوح"))
        postponed = update.extract(fixture("Jeddah", "Conference Center", "EventPostponed"), source, {event["id"]:event})[0]
        self.assertEqual(postponed["id"], event["id"])
        self.assertEqual((postponed["region"], postponed["registrationStatus"]), ("مكة المكرمة", "معلّق"))
        cancelled = update.extract(fixture(state="EventCancelled"), source, {event["id"]:event})[0]
        self.assertEqual(cancelled["eventStatus"], "ملغاة")
        self.assertFalse(update.extract(update.Page("<h1>Future AI Summit</h1>", fixture().url), source, {}))

    def test_duplicates(self):
        event = update.extract(fixture(), {"name":"test"}, {})[0]
        replica = {**event, "sourceUrl":"https://organizer.example/event", "id":"elsewhere"}
        other = {**replica, "city":"جدة"}
        self.assertTrue(update.equivalent(event, replica))
        self.assertFalse(update.equivalent(event, other))

    def test_discovery_uses_official_links_and_robots(self):
        first = update.Page('<a href="/events">Events</a><a href="https://external.example/events">Events</a>'
                            '<a href="/private/ai-summit">AI Summit</a>', "https://example.gov.sa/")
        calendar = update.Page('<a href="/events/ai-summit">AI Summit</a>', "https://example.gov.sa/events")
        event = fixture()
        routes = {calendar.url:calendar, event.url:event}

        def files(url):
            if url.endswith("robots.txt"):
                return b"User-agent: *\nDisallow: /private/", url
            return b"<urlset />", url

        pages, errors, count = discover({}, first, files, routes.__getitem__, update.category)
        self.assertEqual([page.url for page in pages], [first.url, calendar.url, event.url])
        self.assertFalse(errors)
        self.assertEqual(count, 2)

    def test_official_fallback_and_diagnostics(self):
        url = "https://example.gov.sa/"
        fallback = "https://example.gov.sa/events/ai-summit"
        error = HTTPError(url, 403, "Forbidden", {}, None)
        source = {"name":"test", "url":url, "alternatives":[fallback]}
        with patch.object(update, "load_page", side_effect=[error, fixture()]):
            records, report, _ = update.scan(source, {}, set())
        self.assertTrue(records)
        self.assertEqual(report["status"], "partial")
        self.assertTrue(report["connected"])
        self.assertIn("403", report["errors"][0]["reason"])

    def test_home_page_connection_is_partial(self):
        url = "https://example.gov.sa/"
        home = update.Page("<h1>Official website</h1>", url)
        source = {"name":"Example", "url":url}
        with patch.object(update, "load_page", return_value=home):
            records, report, _ = update.scan(source, {}, set())
        self.assertFalse(records)
        self.assertTrue(report["connected"])
        self.assertFalse(report["inspectedEventContent"])
        self.assertEqual(report["status"], "partial")

    def test_public_idc_calendar_requires_date_city_and_relevance(self):
        page = update.Page(
            '<script>const events=[{name:"AI Leadership Summit Saudi Arabia",city:"Riyadh",'
            'date:"2099-03-22",topic:"AI \\x26 Data",aud:"Manager+"},'
            '{name:"IT Security Summit Saudi Arabia",city:"Riyadh",date:"2099-06-15",topic:"Security"}]'
            '</script>', "https://www.idc.com/mea/events/")
        first, = update.scan_idc(page, {"name":"IDC"})
        self.assertEqual((first["city"], first["start"]), ("الرياض", "2099-03-22"))
        self.assertIn("AI & Data", first["summary"])
        self.assertIsNone(first["venue"])
        self.assertIsNone(first["registrationUrl"])

    def test_summary_stays_attributed_and_recommendation_is_typed(self):
        event = {"category":"التوظيف والمسار المهني", "sourceUrl":"https://example.gov.sa/events/career"}
        enriched = enrich(event, description="<b>Career fair for graduating university students and employers</b>")
        self.assertEqual(enriched["participationType"], "جناح")
        self.assertEqual(enriched["summarySource"], event["sourceUrl"])
        self.assertNotIn("<b>", enriched["summary"])
        self.assertNotIn("summary", enrich({"category":"التوظيف والمسار المهني"}))

    def test_query_plan_and_indexed_official_account(self):
        regions = {region:english for region, english in update.REGION_NAMES.items()}
        today = date(2026, 12, 10)
        queries = list(daily_queries(regions, today))
        self.assertEqual(len(queries), 26)
        self.assertEqual({region for region, _, _ in queries}, set(regions))
        self.assertNotEqual(queries, list(daily_queries(regions, date(2026, 12, 11))))

        def api(url, token):
            if "extra_snippets" not in parse_qs(urlsplit(url).query):
                return {"web":{"results":[]}}
            return {"web":{"results":[
                {"url":"https://x.com/official/status/1", "description":"Details https://example.gov.sa/events/ai"},
                {"url":"https://x.com/official-other/status/1", "description":"https://unrelated.example/event"}
            ]}}

        with patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY":"test"}), patch("discovery.time.sleep"):
            candidates, report = search_web({"الرياض":"Riyadh"}, api, today, ["https://x.com/official"])
        self.assertEqual(report["queries"], 3)
        self.assertEqual(report["matchedAccountResults"], 1)
        self.assertEqual(set(candidates), {"example.gov.sa/events/ai"})

    def test_brave_stops_after_credentials_rejection(self):
        error = HTTPError("https://api.search.brave.com/", 401, "Unauthorized", {}, None)
        with patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY":"test"}), patch("discovery.time.sleep"):
            with patch("update.api_read", side_effect=error) as api:
                candidates, report = search_web({"الرياض":"Riyadh"}, api, date(2026, 12, 10))
        self.assertFalse(candidates)
        self.assertEqual(report["errors"], {"HTTP 401":1})
        self.assertEqual(api.call_count, 1)


if __name__ == "__main__":
    unittest.main()
