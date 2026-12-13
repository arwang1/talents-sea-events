import gzip
import io
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urljoin, urlsplit
from html import unescape
from reserve_search import BATCH_LIMIT
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

EVENT_PATH = re.compile(r"event|calendar|announcement|إعلان|activit|conference|fair|forum|exhibition|summit|symposium|workshop|hackathon|فعاليات|فعاليه|فعالية|أحداث|احداث|مؤتمر|معرض|ملتقى|ندوة|تقويم|ورشة|لقاء", re.I)
EVENT_HEADING = re.compile(r"upcoming events|events calendar|event calendar|فعاليات|الأحداث|الحدث|event details|exhibitions calendar|تقويم", re.I)
SOCIAL_HOSTS = {"linkedin.com", "x.com", "twitter.com", "facebook.com", "instagram.com", "youtube.com"}
NAVIGATION = re.compile(r"^(?:الفعاليات|الأحداث|المعارض والفعاليات|فعاليات|جميع الفعاليات|events|upcoming events|calendar|events calendar|news and events)$", re.I)
SITEMAP = re.compile(r"event|news|post|page|activit|agenda|sitemap.xml", re.I)
BROWSER = shutil.which("chromium") or shutil.which("google-chrome")
MAX_XML = 4_000_000


def host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def page_key(url):
    parsed = urlsplit(url)
    return host(url) + unquote(parsed.path).rstrip("/") + ("?" + parsed.query if parsed.query else "")


def official_accounts(pages):
    accounts = set()
    for page in pages:
        for link, _ in page.links:
            domain = host(link)
            if domain not in SOCIAL_HOSTS:
                continue
            path = urlsplit(link).path.strip("/").split("/")
            if not path[0] or path[0].lower() in {"share", "sharer", "intent", "login", "watch", "reel", "posts", "in"}:
                continue
            if domain == "linkedin.com":
                if len(path) < 2 or path[0] not in {"company", "school", "showcase"}:
                    continue
                path = path[:2]
            elif domain == "youtube.com":
                if not path[0].startswith("@") and (len(path) < 2 or path[0] not in {"channel", "user", "c"}):
                    continue
                path = path[:1] if path[0].startswith("@") else path[:2]
            else:
                path = path[:1]
            accounts.add("https://" + domain + "/" + "/".join(path))
    return sorted(accounts)[:8]


def relevant_page(page, event_schema):
    if event_schema or page.micro.get("startDate"):
        return True
    path = unquote(urlsplit(page.url).path).strip("/")
    if not path or path in {"ar", "en"}:
        return False
    heading = page.heading + " " + page.title
    titled_calendar = EVENT_HEADING.search(heading) and EVENT_PATH.search(path)
    news_with_events = re.search(r"(?:^|/)news(?:room)?(?:/|$)", path, re.I) and any(
        NAVIGATION.fullmatch(line.strip()) for line in page.visible_text)
    if not (titled_calendar or news_with_events):
        return False
    detail = re.compile(r"/(?:events?|activities|calendar|exhibitions?|announcements?)/[^/?#]+|eventdetails\.aspx|(?:/|[?&])eventId=", re.I)
    details = {page_key(link) for link, label in page.links
               if host(link) == host(page.url) and page_key(link) != page_key(page.url)
               and detail.search(unquote(link)) and len(label.split()) >= 2 and not NAVIGATION.fullmatch(label)}
    return len(details) >= (1 if titled_calendar else 2)


def discover(source, first, read_bytes, load_page, classify):
    root = f"https://{urlsplit(first.url).netloc}"
    expected = host(first.url)
    found, pages, errors = {}, [first], []
    robots = RobotFileParser()
    robots.parse([])
    maps = []
    try:
        body, _ = read_bytes(root + "/robots.txt")
        lines = body.decode("utf-8", "replace").splitlines()
        robots.parse(lines)
        maps.extend(line.split(":", 1)[1].strip() for line in lines if line.lower().startswith("sitemap:"))
    except OSError:
        pass

    def allowed(url):
        return host(url) == expected and urlsplit(url).scheme == "https" and robots.can_fetch("TalentsSeaEvents", url)

    def add(url, label="", score=0):
        url = url.split("#", 1)[0]
        key = page_key(url)
        if not allowed(url) or key == page_key(first.url):
            return
        if re.search(r"\.(?:svg|css|js|zip|xlsx?)$", urlsplit(url).path, re.I):
            return
        text = unquote(url).replace("-", " ") + " " + label
        topical = classify(text)
        if re.search(r"\.(?:pdf|png|jpe?g|webp)$", urlsplit(url).path, re.I) and not topical:
            return
        if topical:
            score += 10
        if re.search(r"\.ics$", urlsplit(url).path, re.I):
            score += 9
        if NAVIGATION.fullmatch(label.strip()):
            score += 7
        if EVENT_PATH.search(text):
            score += 3
        if re.search(r"EventDetails|/[\w-]*events?/[\w%-]+", url, re.I):
            score += 2
        if score:
            found[key] = max(found.get(key, (0, "")), (score, url))

    def collect(page):
        for url, label in page.links:
            add(url, label)
        for url in page.feeds[:2]:
            if allowed(url):
                try:
                    xml = ElementTree.fromstring(read_bytes(url)[0])
                    for item in xml.findall(".//{*}item")[:35] + xml.findall(".//{*}entry")[:35]:
                        title = item.findtext("{*}title") or ""
                        href = item.find("{*}link")
                        if href is not None:
                            add(urljoin(url, href.get("href") or href.text or ""), title)
                except (OSError, ValueError, ElementTree.ParseError):
                    continue

    collect(first)
    for url in source.get("calendars", []):
        add(urljoin(first.url, url), score=20)

    visited_maps = set()
    linked = maps or [root + "/sitemap.xml"]
    for url in linked[:2]:
        if not allowed(url):
            continue
        try:
            visited_maps.add(url)
            body, _ = read_bytes(url)
            if body.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as archive:
                    body = archive.read(MAX_XML + 1)
            if len(body) > MAX_XML:
                continue
            sitemap = ElementTree.fromstring(body)
            if sitemap.tag.endswith("sitemapindex"):
                subs = [loc.text for loc in sitemap.findall("./{*}sitemap/{*}loc") if loc.text and SITEMAP.search(loc.text)]
                for child in subs[:2]:
                    if allowed(child) and child not in visited_maps:
                        try:
                            child_body, _ = read_bytes(child)
                            child_xml = ElementTree.fromstring(child_body)
                            for loc in child_xml.findall("./{*}url/{*}loc"):
                                if loc.text and EVENT_PATH.search(unquote(loc.text)):
                                    add(loc.text)
                        except (OSError, ValueError, ElementTree.ParseError):
                            continue
            else:
                for loc in sitemap.findall("./{*}url/{*}loc"):
                    if loc.text and EVENT_PATH.search(unquote(loc.text)):
                        add(loc.text)
        except (OSError, ValueError, ElementTree.ParseError):
            continue

    visited = {page_key(first.url)}
    for depth in range(2):
        chosen = [(key, url) for key, (_, url) in sorted(found.items(), key=lambda item: item[1], reverse=True)
                  if key not in visited][: (7 if depth == 0 else 6)]
        if not chosen:
            break
        with ThreadPoolExecutor(max_workers=3) as workers:
            def fetch(candidate):
                key, url = candidate
                try:
                    page = load_page(url)
                    if not allowed(page.url):
                        return key, None, None
                    return key, page, None
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    return key, None, (url, error)
            for key, page, error in workers.map(fetch, chosen):
                visited.add(key)
                if error:
                    errors.append(error)
                if page:
                    pages.append(page)
                    if depth == 0:
                        collect(page)
    return pages, errors, len(found)


def render(page, parse):
    if not BROWSER:
        raise ValueError("Chromium غير متاح للمصدر الديناميكي")
    with tempfile.TemporaryDirectory() as profile:
        result = subprocess.run([BROWSER, "--headless", "--no-sandbox", "--disable-dev-shm-usage",
                                 "--disable-background-networking", "--disable-extensions", "--no-first-run",
                                 "--user-data-dir=" + profile, "--virtual-time-budget=7000", "--dump-dom", page.url],
                                capture_output=True, timeout=25, check=True)
    if len(result.stdout) > MAX_XML:
        raise ValueError("الصفحة الديناميكية تتجاوز الحد")
    return parse(result.stdout.decode("utf-8", "replace"), page.url)


QUERY_TOPICS = [
    ('("معرض توظيف" OR "يوم المهنة" OR "ملتقى الخريجين" OR "أسبوع المهنة" OR "لقاءات التوظيف" OR "ملتقى التوظيف" OR "اليوم المهني")', '("career fair" OR "career day" OR "graduate recruitment" OR "university career" OR "career week" OR "employment forum")'),
    ('("الموارد البشرية" OR "استقطاب المواهب" OR "تقنيات التوظيف")', '("human resources" OR "talent acquisition" OR "HR tech")'),
    ('("الذكاء الاصطناعي" OR "التحول الرقمي" OR "تقنيات التوظيف" OR "معرض التقنية")', '("AI summit" OR "AI symposium" OR "AI conference" OR "digital transformation" OR "recruitment technology" OR "technology expo" OR "technology conference")'),
    ('("ريادة الأعمال" OR "فرص الشراكات" OR "ملتقى الاستثمار")', '("entrepreneurship forum" OR "startup expo" OR "investment summit")'),
]


def daily_queries(regions, today, towns=None):
    core = (
        '("الموارد البشرية" OR "استقطاب المواهب" OR "تقنيات الموارد البشرية" OR "معرض توظيف" OR "يوم المهنة" OR "ملتقى التوظيف")',
        '("human resources" OR "talent acquisition" OR "HR tech" OR "career fair" OR "career day" OR "employment forum")',
    )
    for offset, (region, english) in enumerate(regions.items()):
        topics = QUERY_TOPICS[(today.toordinal() + offset) % len(QUERY_TOPICS)]
        places = [town for town in (towns or {}).get(region, {}) if town != region]
        local = places[(today.toordinal() + offset) % len(places)] if places else None
        for language, place, topic, extra in (("ar", region, topics[0], "(ملتقى OR معرض OR مؤتمر OR ندوة OR يوم مهني)"),
                                              ("en", english, topics[1], "(forum OR exhibition OR conference OR symposium OR career fair)")):
            if local:
                aliases = towns[region][local]
                local_term = aliases[0] if language == "en" and aliases else local
                place = f'("{place}" OR "{local_term}")'
            specialty = core[0] if language == "ar" else core[1]
            later = today.year + 2 + (today.toordinal() + offset) % 3
            years = f"({today.year} OR {today.year + 1} OR {later})"
            yield region, language, f"{place} ({specialty} OR {topic}) {extra} {years}"


def account_match(url, account):
    candidate_host, account_host = host(url), host(account)
    if candidate_host in {"x.com", "twitter.com"} and account_host in {"x.com", "twitter.com"}:
        handle = urlsplit(account).path.strip("/").lower()
        return bool(re.fullmatch(r"/" + re.escape(handle) + r"/status/\d+/?", urlsplit(url).path.lower()))
    candidate = page_key(url).split("?", 1)[0].lower()
    profile = page_key(account).split("?", 1)[0].lower()
    if candidate_host == account_host == "linkedin.com" and any(path in profile for path in ("/company/", "/school/", "/showcase/")):
        handle = profile.rsplit("/", 1)[-1]
        if candidate.startswith("linkedin.com/posts/" + handle + "_"):
            return True
    return candidate.startswith(profile + "/")


def social_query(account, today):
    handle = urlsplit(account).path.rstrip("/").rsplit("/", 1)[-1]
    scope = f'site:linkedin.com/posts "{handle}"' if host(account) == "linkedin.com" else f"site:{page_key(account)}/status"
    return f"{scope} (event OR career OR فعاليات OR توظيف) ({today.year} OR {today.year + 1})"

def search_web(regions, api_read, today=None, accounts=(), towns=None):
    token = os.environ.get("BRAVE_SEARCH_API_KEY")
    if not token:
        return {}, {"status":os.environ.get("BRAVE_SEARCH_STATE", "disabled"), "queries":0, "results":0}
    today = today or date.today()
    queries = [(region, language, query, None) for region, language, query in daily_queries(regions, today, towns)]
    if towns and date(2026, 12, 10) <= today <= date(2026, 12, 22):
        queries.append(("القصيم", "ar", '"لقاءات القصيم" ("بريدة" OR "21 ديسمبر" OR "صندوق تنمية الموارد البشرية") 2026', None))
    if towns and date(2026, 12, 13) <= today <= date(2027, 1, 7):
        queries.append((None, "en", '("HI-AI" OR "HI AI") 2027 (Saudi OR Riyadh OR Jeddah OR conference OR symposium)', None))
    if accounts:
        offset = (today.toordinal() * 4) % len(accounts)
        rotation = (list(accounts)[offset:] + list(accounts)[:offset])[:4]
        for account in rotation:
            query = social_query(account, today)
            queries.append((None, None, query, account))
    candidates, failures, attempted, posts = {}, {}, 0, set()
    queries = queries[:BATCH_LIMIT]
    for region, language, query, account in queries:
        parameters = {"q":query, "count":12, "country":"ALL"}
        if language:
            parameters["search_lang"] = language
        if account:
            parameters["extra_snippets"] = "true"
        endpoint = "https://api.search.brave.com/res/v1/web/search?" + urlencode(parameters)
        attempted += 1
        try:
            for result in api_read(endpoint, token).get("web", {}).get("results", []):
                url = result.get("url", "")
                if urlsplit(url).scheme != "https":
                    continue
                if not account:
                    candidates[page_key(url)] = {"url":url, "region":region}
                    continue
                if not account_match(url, account):
                    continue
                posts.add(page_key(url))
                snippets = [result.get("description", ""), *result.get("extra_snippets", [])]
                for snippet in snippets:
                    for link in re.findall(r'https://[^\s<>"\']+', unescape(snippet)):
                        if host(link) not in SOCIAL_HOSTS:
                            link = link.rstrip(").،,;")
                            candidates[page_key(link)] = {"url":link, "region":None}
        except HTTPError as error:
            reason = f"HTTP {error.code}"
            failures[reason] = failures.get(reason, 0) + 1
            if error.code in {401, 403, 422, 429}:
                break
        except (OSError, ValueError):
            reason = "تعذر الاتصال أو قراءة بيانات البحث"
            failures[reason] = failures.get(reason, 0) + 1
        time.sleep(1.1)
    failed = sum(failures.values())
    state = "unavailable" if failed == attempted else "partial" if failed else "checked"
    return candidates, {"status":state, "queries":attempted, "plannedQueries":len(queries), "results":len(candidates),
                        "failedQueries":failed, "matchedAccountResults":len(posts), "errors":failures}


def rank_indexed(candidates, classify, approved, directory_hosts, limit=None):
    """Order the complete eligible set by region and evidence hints."""
    audit = {"eligible":0, "unapproved":0, "directory":0, "deferred":0}
    groups = {}
    for entry in candidates.values():
        url = entry["url"]
        domain = host(url)
        if domain in SOCIAL_HOSTS or domain in directory_hosts:
            audit["directory"] += 1
            continue
        if not approved(url):
            audit["unapproved"] += 1
            continue
        audit["eligible"] += 1
        text = unquote(urlsplit(url).path).replace("-", " ")
        topic = classify(text)
        core = topic in {"تقنيات الموارد البشرية", "استقطاب المواهب", "التوظيف والمسار المهني", "الجامعات والخريجون", "الموارد البشرية"}
        rank = 6 * core + 4 * bool(topic) + 3 * bool(EVENT_PATH.search(text)) + bool(urlsplit(url).path.strip("/"))
        groups.setdefault(entry.get("region"), []).append((rank, url))
    queues = [deque(sorted(group, key=lambda item: (-item[0], item[1]))) for group in groups.values()]
    selection = []
    while any(queues):
        for queue in queues:
            if queue:
                selection.append(queue.popleft()[1])
    if limit is not None:
        selection = selection[:limit]
    audit["deferred"] = audit["eligible"] - len(selection)
    return selection, audit
