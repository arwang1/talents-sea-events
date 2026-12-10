import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import update
from discovery import discover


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


if __name__ == "__main__":
    unittest.main()
