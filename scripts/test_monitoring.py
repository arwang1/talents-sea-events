import json
import os
from collections import Counter
from datetime import date
from http.client import IncompleteRead
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import update
from categories import DIGITAL, HR, PARTNERSHIPS
from discovery import account_match, daily_queries, discover, rank_indexed, relevant_page, search_web
from editorial import enrich
from event_archive import archive_events, edition_id
from eligibility import exclusion, participation_mode
from documents import announcement, calendar_events, dates
from reserve_search import reserve
from reporting import public_feed
from manual_events import load_manual
from quality import finalize_quality


def fixture(city="Riyadh", venue="RECC Malham", state="EventScheduled"):
    item = {"@type":"Event", "name":"Future AI Summit", "startDate":"2099-04-12",
            "location":{"name":venue, "address":{"addressLocality":city, "addressCountry":"SA"}},
            "eventStatus":state}
    return update.Page('<script type="application/ld+json">' + json.dumps(item) + '</script>'
                       '<a href="/register">Register now</a>', "https://example.gov.sa/events/ai-summit")


class MonitoringTests(unittest.TestCase):
    def test_public_feed_keeps_admin_diagnostics_out(self):
        data = {
            "updatedAt": "2026-12-10T03:17:00+00:00", "regions": ["الرياض"],
            "sources": [{"name": "private report"}], "changes": ["change"],
            "search": {"status": "checked"}, "discoveredSources": ["discovered"],
            "events": [{"name": "Event", "start": "2026-12-30", "privateReport": "details",
                        "fieldSources": {"venue": "https://example.gov.sa/", "privateReport": "details"}}],
        }
        feed = public_feed(data)
        self.assertEqual(set(feed), {"updatedAt", "regions", "events", "archivedEvents"})
        self.assertEqual(feed["events"], [{"name": "Event", "start": "2026-12-30",
                                           "fieldSources": {"venue": "https://example.gov.sa/"}}])

    def test_incomplete_web_response_retries_without_reusing_partial_content(self):
        with patch.object(update, "urlopen", side_effect=IncompleteRead(b"part")) as opener, patch.object(update.time, "sleep"):
            with self.assertRaises(update.URLError) as failure:
                update.read_bytes("https://example.gov.sa/")
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(update.failure_reason(failure.exception), "انقطع تنزيل محتوى المصدر قبل اكتماله")

    def test_kaust_symposium_uses_venue_and_explicit_registration_notice(self):
        page = update.Page("""<title>KAUST Rising Stars in AI Symposium 2027</title>
            <p>May 10 - 12, 2027</p><p>KAUST - Thuwal</p><p>Building 19</p>
            <p>Registration details coming soon</p>""", "https://www.kaust.edu.sa/events/rsais27/")
        source = {"name":"KAUST", "key":"kaust-rsais27", "category":"استقطاب المواهب", "format":"kaust-symposium"}
        event, = update.extract(page, source, {})
        self.assertEqual((event["start"], event["end"]), ("2027-05-10", "2027-05-12"))
        self.assertEqual((event["region"], event["city"]), ("مكة المكرمة", "ثول"))
        self.assertEqual(event["registrationStatus"], "لم يبدأ")
        self.assertEqual(event["attendanceMode"], "inPerson")

    def test_public_schedule_history_survives_refresh(self):
        old = {"id":"schedule", "name":"Event", "start":"2099-01-01", "end":"2099-01-03",
               "verifiedAt":"2098-01-01T10:00:00+00:00"}
        event = {**old, "start":"2099-01-03", "end":"2099-01-05"}
        update.finalize_quality(event, old, update.geography)
        self.assertEqual(event["previousSchedule"], {"start":"2099-01-01", "end":"2099-01-03"})
        refreshed = {"id":"schedule", "name":"Event", "start":event["start"], "end":event["end"]}
        update.finalize_quality(refreshed, event, update.geography)
        self.assertEqual(refreshed["previousSchedule"], event["previousSchedule"])
        feed = public_feed({"updatedAt":"test", "regions":[], "events":[refreshed]})
        self.assertEqual(feed["events"][0]["previousSchedule"], event["previousSchedule"])

    def test_newsroom_requires_multiple_official_event_details(self):
        url = "https://example.edu.sa/en/newsroom"
        header = "<title>Newsroom</title><h2>Events</h2>"
        single = '<a href="/events/career-week">University Career Week</a>'
        double = single + '<a href="/events/ai-symposium">AI Research Symposium</a>'
        self.assertFalse(relevant_page(update.Page(header + single, url), False))
        self.assertTrue(relevant_page(update.Page(header + double, url), False))

    def test_official_symposium_without_h1_is_found_from_labeled_details(self):
        page = update.Page("""<title>AI Symposium 2099 | University</title>
            <p>Event dates: January 5–7, 2099</p><p>Venue: Riyadh</p>""",
            "https://example.edu.sa/events/ai-symposium")
        event, = update.extract(page, {"name":"Official university"}, {})
        self.assertEqual((event["start"], event["end"]), ("2099-01-05", "2099-01-07"))
        self.assertEqual(event["region"], "الرياض")

    def test_structured_event_outside_saudi_arabia_has_a_rejection_reason(self):
        rejected = Counter()
        page = update.Page('<script type="application/ld+json">{"@type":"Event","name":"AI Symposium 2099",'
                           '"startDate":"2099-01-05","location":{"address":{"addressCountry":"AE"}}}</script>',
                           "https://example.com/events/ai-symposium")
        self.assertFalse(update.extract(page, {"name":"Organizer"}, {}, rejected))
        self.assertEqual(rejected["الموقع المعلن خارج المملكة"], 1)

    def test_organizer_current_edition_overrides_stale_schema_through_directory(self):
        data = {"@type":"Event","name":"Saudi Career Fair 2026","startDate":"2026-12-21",
                "location":{"address":{"addressCountry":"SA","addressLocality":"Riyadh"}}}
        page = update.Page('<script type="application/ld+json">' + json.dumps(data) + '</script>'
                           '<p>Saudi Career Fair 2099 is returning.</p>'
                           '<p>14th and 15th April 2099 || Marriott Riyadh Hotel</p>',
                           "https://saudicareerfair.com/")
        event, = update.extract(page, {"name":"Third-party directory"}, {})
        self.assertEqual((event["start"], event["end"]), ("2099-04-14", "2099-04-15"))
        self.assertEqual(event["source"], "Saudi Career Fair")

    def test_published_organizer_edition_retained_only_with_original_identity(self):
        import hashlib
        event = {"id":hashlib.sha256(b"hci-official").hexdigest()[:16],
                 "sourceUrl":"https://humancapabilityinitiative.org/en", "verifiedAt":"2026-12-13T09:00:00Z"}
        known = {}
        update.retain_published_editions(known, {"events":[event, {**event, "id":"unverified"}]})
        self.assertEqual(known, {event["id"]:event})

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
        self.assertEqual((postponed["region"], postponed["registrationStatus"]), ("مكة المكرمة", "مفتوح"))
        cancelled = update.extract(fixture(state="EventCancelled"), source, {event["id"]:event})[0]
        self.assertEqual(cancelled["eventStatus"], "ملغاة")
        self.assertFalse(update.extract(update.Page("<h1>Future AI Summit</h1>", fixture().url), source, {}))

    def test_eligibility_preserves_employer_events_and_hybrid_attendance(self):
        event = {"name":"أسبوع المهنة", "start":"2027-01-01", "registrationStatus":"مغلق"}
        self.assertIsNone(exclusion(event))
        self.assertTrue(exclusion({**event, "attendanceMode":"online"}))
        self.assertTrue(exclusion({**event, "eventStatus":"نُقلت إلى الإنترنت"}))
        self.assertIsNone(exclusion({**event, "attendanceMode":"hybrid"}))
        self.assertTrue(exclusion({**event, "name":"برنامج تدريبي للطلاب"}))
        employer_event = {**event, "name":"برنامج التوظيف", "summary":"يتيح تسجيل الشركات وعرض الفرص."}
        self.assertIsNone(exclusion(employer_event))

        venue = {"@type":"Place", "name":"Hall", "address":{"addressLocality":"Riyadh"}}
        virtual = {"@type":"VirtualLocation", "url":"https://example.gov.sa"}
        self.assertEqual(participation_mode({"location":[venue, virtual]}, venue, "Summit", ""), "hybrid")
        self.assertEqual(participation_mode({"location":virtual}, virtual, "Summit", ""), "online")
        self.assertEqual(participation_mode({"eventAttendanceMode":"https://schema.org/OnlineEventAttendanceMode"},
                                           venue, "Summit", ""), "online")
        self.assertIsNone(participation_mode({}, {}, "Career Fair", ""))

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

    def test_registration_does_not_filter_events(self):
        for notice, state in (
            ("Registration is closed", "مغلق"),
            ("Registration opens soon", "لم يبدأ"),
            ("التسجيل مفتوح", "مفتوح"),
            ("The event has been announced", "لم يُعلن عنه")
        ):
            page = fixture()
            page.links = []
            page.registration_text = [notice]
            records = update.extract(page, {"name":"Test"}, {})
            self.assertEqual(len(records), 1)
            self.assertIsNone(records[0]["registrationUrl"])
            self.assertEqual(records[0]["registrationStatus"], state)
            self.assertEqual(records[0]["eventStatus"], "مجدولة")

    def test_registration_uses_offer_dates(self):
        page = fixture()
        page.links = []
        page.registration_text = []
        cases = [({"validFrom":"2099-12-01"}, "لم يبدأ"), ({"validThrough":"2000-01-01"}, "مغلق"),
                 ({"availability":"https://schema.org/InStock"}, "مفتوح")]
        for offer, state in cases:
            self.assertEqual(update.registration(page, [offer])[1], state)

    def test_announcement_and_pdf_date_ranges(self):
        self.assertEqual(dates("٢٠ إلى ٢٢ ديسمبر ٢٠٢٦"), (date(2026, 12, 20), date(2026, 12, 22)))
        self.assertEqual(dates("December 20–22, 2026"), (date(2026, 12, 20), date(2026, 12, 22)))
        text = ["ملتقى التوظيف التجريبي", "الفترة: 20–22 ديسمبر 2099", "الموقع: بريدة"]
        item = announcement(text, "", update.locate_description)
        self.assertEqual(item["startDate"], "2099-12-20")
        self.assertEqual(item["location"]["address"]["addressRegion"], "القصيم")
        self.assertIsNone(announcement(text + ["تاريخ الفعالية: 23 ديسمبر 2099"], "", update.locate_description))
        self.assertIsNone(announcement(text[:2], "", update.locate_description))
        english = ["Career Fair Qassim", "Event dates: December 20–22, 2099", "Location: Buraydah"]
        self.assertEqual(announcement(english, "", update.locate_description)["endDate"], "2099-12-22")

    def test_ical_day_end_is_exclusive(self):
        content = "\n".join(["BEGIN:VCALENDAR","BEGIN:VEVENT","UID:career-1","SUMMARY:Career Fair",
          "DTSTART;VALUE=DATE:20991220","DTEND;VALUE=DATE:20991223","LOCATION:بريدة","STATUS:CONFIRMED",
          "END:VEVENT","END:VCALENDAR"])
        event, = calendar_events(content, update.locate_description)
        self.assertEqual(event["startDate"], "2099-12-20")
        self.assertEqual(event["endDate"], "2099-12-22")
        self.assertEqual(event["location"]["address"]["addressLocality"], "بريدة")

    def test_reserves_once_and_caps_month(self):
        with TemporaryDirectory() as path:
            ledger = Path(path) / "usage.json"
            for day in range(1, 32):
                today = f"2026-12-{day:02}"
                self.assertTrue(reserve(ledger, today))
                self.assertFalse(reserve(ledger, today))
            self.assertEqual(json.loads(ledger.read_text())["reserved"], 930)
            self.assertTrue(reserve(ledger, "2027-01-01"))
            self.assertEqual(json.loads(ledger.read_text())["reserved"], 30)

    def test_candidate_audit_balances_regions_and_preserves_evidence_gate(self):
        items = {}
        for region, domain in [("القصيم", "qu.edu.sa"), ("تبوك", "ut.edu.sa"), ("الرياض", "ksu.edu.sa")]:
            for index in range(10):
                url = f"https://{domain}/events/ai-summit-{index}"
                items[url] = {"url":url, "region":region}
        items["directory"] = {"url":"https://ksaevent.com/events/ai", "region":"القصيم"}
        items["unknown"] = {"url":"https://unknown.example/event", "region":"تبوك"}
        selected, audit = rank_indexed(items, update.category, lambda url: urlsplit(url).hostname.endswith(".edu.sa"), {"ksaevent.com"}, 6)
        self.assertEqual(len(selected), 6)
        self.assertEqual(len({urlsplit(url).hostname for url in selected[:3]}), 3)
        self.assertEqual(audit, {"eligible":30, "unapproved":1, "directory":1, "deferred":24})

    def test_qassim_calendar_uses_labeled_time_without_guessing_venue(self):
        page = update.Page("<h1>استضافة مؤتمر IEEE MECOM 2099</h1><p>2099-11-01T09:00</p><p>وقت البدء</p>"
                           "<p>2099-11-01T15:00</p><p>وقت الانتهاء</p>", "https://www.qu.edu.sa/events/mecom/")
        event, = update.extract(page, {"name":"جامعة القصيم"}, {})
        self.assertEqual(event["start"], "2099-11-01")
        self.assertEqual(event["registrationStatus"], "لم يُعلن عنه")
        self.assertIsNone(event["venue"])
        self.assertIsNone(event["city"])

    def test_bilingual_plan_includes_localities(self):
        regions = {"القصيم":"Qassim"}
        towns = {"القصيم":{"عنيزة":["Unaizah"]}}
        queries = list(daily_queries(regions, date(2026, 12, 10), towns))
        self.assertIn("عنيزة", queries[0][2])
        self.assertIn("Unaizah", queries[1][2])

    def test_indexed_verification_does_not_drop_many_links_from_one_host(self):
        links = [f"https://qu.edu.sa/events/career-fair-{i}" for i in range(55)]
        selected, audit = rank_indexed({url:{"url":url,"region":"القصيم"} for url in links},
                                       update.category, lambda url: True, set())
        self.assertCountEqual(selected, links)
        self.assertEqual(audit["eligible"], 55)
        self.assertEqual(audit["deferred"], 0)

    def test_empty_calendar_shell_is_not_verified_content(self):
        shell = update.Page('<title>Events calendar</title><div class="fullcalendar"></div>', "https://example.gov.sa/events/")
        self.assertFalse(relevant_page(shell, False))
        listing = update.Page('<title>Events calendar</title><a href="/events/example">Career Fair</a>', shell.url)
        self.assertTrue(relevant_page(listing, False))

    def test_upm_cross_month_date_and_interest_form(self):
        page = update.Page("""<title>أسبوع المهنة 2099 | UPM</title>
            <p>31 يناير – 02 فبراير 2099م</p>
            <p>جامعة الأمير مقرن بن عبدالعزيز – مقر شطر البنين – المدينة المنورة</p>
            <p>يتاح التسجيل قريباً</p>
            <a href="https://example.org/form">تسجيل اهتمام جهة</a>""", "https://upm.edu.sa/ar/careerfair2026")
        record, = update.extract(page, {"name":"UPM", "key":"upm"}, {})
        self.assertEqual((record["start"], record["end"]), ("2099-01-31", "2099-02-02"))
        self.assertEqual(record["registrationStatus"], "لم يبدأ")
        self.assertIsNone(record["registrationUrl"])
        self.assertEqual(record["city"], "المدينة المنورة")

    def test_explicit_no_registration(self):
        page = fixture()
        page.registration_text = ["لا يتطلب الحضور التسجيل"]
        self.assertEqual(update.registration(page, [])[1], "لا يتطلب التسجيل")

    def test_authored_public_social_posts(self):
        self.assertTrue(account_match("https://www.linkedin.com/posts/example-university_careerfair-activity-1", "https://www.linkedin.com/company/example-university"))
        self.assertFalse(account_match("https://www.linkedin.com/posts/unrelated_example-university-activity-1", "https://www.linkedin.com/company/example-university"))
        self.assertTrue(account_match("https://twitter.com/example/status/42", "https://x.com/example"))
        self.assertFalse(account_match("https://x.com/example-other/status/42", "https://x.com/example"))

    def test_manual_approval_survives_updates_and_is_removable(self):
        entry = {"id":"test-career-fair", "publish":True, "name":"ملتقى التوظيف التجريبي", "organizer":"المنظم",
                 "start":"2099-12-20", "end":"2099-12-22", "region":"القصيم", "city":"بريدة",
                 "category":"التوظيف والمسار المهني", "summary":"ورش عمل للتوظيف والإرشاد المهني.",
                 "evidence":"official-invitation"}
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "scripts").mkdir()
            (folder / "scripts/sources.json").write_text('[{"name":"test","url":"https://example.gov.sa/"}]')
            manual = folder / "scripts/manual-events.json"
            manual.write_text(json.dumps([entry]))
            output = folder / "events.json"
            fake_scan = ([], {"url":"https://example.gov.sa/", "status":"checked","inspectedEventContent":True}, set())
            with patch.multiple(update, ROOT=folder, DATA=output), patch.object(update, "scan", return_value=fake_scan), patch.object(update, "search_web", return_value=({}, {})):
                update.main()
                first, = json.loads(output.read_text())["events"]
                self.assertIsNone(first["sourceUrl"])
                self.assertTrue(first["manual"])
                update.main()
                self.assertEqual(json.loads(output.read_text())["events"][0]["id"], first["id"])
                manual.write_text('[]')
                update.main()
                self.assertFalse(json.loads(output.read_text())["events"])
            manual.write_text(json.dumps([{**entry, "summary":"https://example.org/private"}]))
            with self.assertRaisesRegex(ValueError, "رقم 1"):
                load_manual(manual, date(2026, 12, 10), update.REGIONS, update.TOPICS)

    def test_canonical_category_prioritizes_the_event_title(self):
        source = {"name":"اختبار التصنيف", "url":"https://example.gov.sa/events/categorization"}
        for title, description, expected in (
            ("HR Tech Expo", "AI and digital transformation", HR),
            ("AI Innovation Summit", "Human resources leaders will participate", DIGITAL),
            ("Business Development Forum", "The agenda includes workshops on recruitment", PARTNERSHIPS),
        ):
            with self.subTest(title=title):
                details = {"@type":"Event", "name":title, "description":description, "startDate":"2099-04-12",
                           "location":{"address":{"addressLocality":"Riyadh","addressCountry":"SA"}}}
                html = '<script type="application/ld+json">' + json.dumps(details) + '</script>'
                record, = update.extract(update.Page(html, source["url"]), source, {})
                self.assertEqual(record["category"], expected)
        data = {"updatedAt":"", "regions":[], "events":[{"category":"الموارد البشرية"}],
                "archivedEvents":[{"category":"استقطاب المواهب"}, {"category":"التحول الرقمي"}, {"category":"ريادة الأعمال"}]}
        feed = public_feed(data)
        self.assertEqual(feed["events"][0]["category"], HR)
        self.assertEqual([event["category"] for event in feed["archivedEvents"]], [HR, DIGITAL, PARTNERSHIPS])

    def test_archive_retains_completed_edition_and_keeps_next_edition_distinct(self):
        today = date(2026, 12, 13)
        old = {"id":"career-series", "name":"ملتقى التوظيف 2026", "start":"2026-09-01", "end":"2026-09-02"}
        future = {**old, "name":"ملتقى التوظيف 2027", "start":"2027-01-12", "end":"2027-01-13"}
        future["id"] = edition_id(future, old, today)
        self.assertNotEqual(future["id"], old["id"])
        self.assertFalse(update.equivalent(old, future))
        moved = {**old, "start":"2026-09-15", "end":"2026-09-16"}
        self.assertEqual(edition_id(moved, old, today), old["id"])
        cancelled = {**old, "id":"cancelled", "eventStatus":"ملغاة"}
        ongoing = {**old, "id":"last-day", "end":"2026-12-13"}
        known = {old["id"]:old, cancelled["id"]:cancelled, ongoing["id"]:ongoing}
        latest = {future["id"]:future}
        first = archive_events([], [], known, latest, {}, today, lambda _: True)
        self.assertEqual(first, [old])
        self.assertEqual(archive_events([], first, {}, latest, {}, today, lambda _: True), [old])
        feed = public_feed({"updatedAt":"", "regions":[], "events":[future],
                            "archivedEvents":[{**old, "participationStatus":"تم التسجيل"}]})
        self.assertNotIn("participationStatus", feed["archivedEvents"][0])
        self.assertEqual(feed["events"][0]["id"], future["id"])

    def test_provisional_listing_keeps_id_when_organizer_confirms_details(self):
        source = update.PROVISIONAL_SOURCES["mawsimi.hajjconfex.com"]
        with patch.object(update, "TODAY", date(2026, 12, 13)):
            latest = {}
            update.include_provisional_events(latest, {}, {}, [source])
            provisional, = latest.values()
            name = source["name"] + " 2027"
            item = {"@type":"Event", "name":name,
                    "location":{"name":"مقر الاختبار", "address":{"addressLocality":"Makkah"}}}

            def extract(item):
                html = '<script type="application/ld+json">' + json.dumps(item) + '</script>'
                return update.extract(update.Page(html, source["url"]), source, latest)[0]

            partial = extract(item)
            self.assertTrue(partial["provisional"])
            self.assertEqual(partial["id"], provisional["id"])
            self.assertEqual(partial["region"], "مكة المكرمة")
            self.assertEqual(partial["venue"], "مقر الاختبار")
            confirmed = extract({**item, "startDate":"2027-01-20", "eventStatus":"EventScheduled"})
            self.assertEqual(confirmed["id"], provisional["id"])
            self.assertFalse(confirmed["provisional"])
            self.assertEqual(confirmed["start"], "2027-01-20")
            self.assertNotIn("previousSchedule", finalize_quality(confirmed, partial, update.geography))
            latest[confirmed["id"]] = confirmed
            update.include_provisional_events(latest, {}, {}, [source])
            published = public_feed({"events":list(latest.values()), "regions":[], "updatedAt":""})
            self.assertEqual(len(published["events"]), 1)
            self.assertFalse(published["events"][0]["provisional"])

    def test_field_verification_distinguishes_missing_from_unannounced(self):
        event = {"id":"unknown", "start":"2099-03-22", "region":"Riyadh Region", "city":"Riyadh",
                 "venue":"TBA", "registrationStatus":"لم يُعلن عنه"}
        review = finalize_quality(event, None, update.geography)
        self.assertEqual(review["region"], "الرياض")
        self.assertEqual(review["city"], "الرياض")
        self.assertIsNone(review["venue"])
        self.assertEqual(review["fieldStatus"]["venue"], "unannounced")
        self.assertEqual(review["fieldStatus"]["end"], "unverified")
        self.assertEqual(review["fieldStatus"]["registrationStatus"], "unverified")

    def test_new_english_summary_uses_arabic_translation_and_cache(self):
        event = {"id":"new", "start":"2099-03-22", "summary":"The career fair connects students with recruiters.",
                 "registrationStatus":"مفتوح"}
        repeated = dict(event)
        with patch("quality.arabic_summary", return_value="يربط معرض المهن الطلاب بجهات التوظيف.") as translate:
            finalize_quality(event, None, update.geography)
            finalize_quality(repeated, event, update.geography)
        self.assertEqual(repeated["summary"], event["summary"])
        self.assertEqual(repeated["summaryTranslation"], "automatic")
        self.assertEqual(translate.call_count, 1)


if __name__ == "__main__":
    unittest.main()
