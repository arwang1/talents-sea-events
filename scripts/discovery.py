import gzip
import io
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

EVENT_PATH = re.compile(r"event|calendar|activit|conference|fair|forum|exhibition|summit|workshop|hackathon|فعاليات|فعاليه|فعالية|أحداث|احداث|مؤتمر|معرض|ملتقى|تقويم|ورشة|لقاء", re.I)
NAVIGATION = re.compile(r"^(?:الفعاليات|الأحداث|المعارض والفعاليات|فعاليات|جميع الفعاليات|events|upcoming events|calendar|events calendar|news and events)$", re.I)
SITEMAP = re.compile(r"event|news|post|page|activit|agenda|sitemap.xml", re.I)
BROWSER = shutil.which("chromium") or shutil.which("google-chrome")
MAX_XML = 4_000_000


def host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def page_key(url):
    parsed = urlsplit(url)
    return host(url) + unquote(parsed.path).rstrip("/") + ("?" + parsed.query if parsed.query else "")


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
        if re.search(r"\.(?:pdf|png|jpe?g|webp|svg|css|js|zip|xlsx?)$", urlsplit(url).path, re.I):
            return
        text = unquote(url).replace("-", " ") + " " + label
        if classify(text):
            score += 10
        if NAVIGATION.fullmatch(label.strip()):
            score += 7
        if EVENT_PATH.search(text):
            score += 3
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
                  if key not in visited][: (5 if depth == 0 else 3)]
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
                except (OSError, ValueError) as error:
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


def search_web(regions, api_read):
    token = os.environ.get("BRAVE_SEARCH_API_KEY")
    if not token:
        return {}, {"status": "disabled", "queries": 0, "results": 0}
    names = list(regions.items())
    queries = [
        (label, f'{name} معرض توظيف ملتقى مهن موارد بشرية ذكاء اصطناعي ريادة أعمال فعاليات السعودية', 'ar')
        for label, (name, _) in enumerate(names)
    ] + [
        (label, f'{english} Saudi Arabia upcoming career fair HR tech AI conference entrepreneurship events', 'en')
        for label, (_, english) in enumerate(names)
    ]
    candidates, failures = {}, 0
    for label, query, language in queries:
        endpoint = "https://api.search.brave.com/res/v1/web/search?" + urlencode(
            {"q": query, "count": 8, "country": "ALL", "search_lang": language, "freshness": "py"})
        try:
            for result in api_read(endpoint, token).get("web", {}).get("results", []):
                url = result.get("url", "")
                if urlsplit(url).scheme == "https":
                    candidates[page_key(url)] = {"url":url, "name":result.get("title", host(url)),
                                                 "region":names[label][0]}
        except (OSError, ValueError):
            failures += 1
        time.sleep(1.1)
    return candidates, {"status":"partial" if failures else "checked", "queries":len(queries),
                        "results":len(candidates), "failedQueries":failures}
