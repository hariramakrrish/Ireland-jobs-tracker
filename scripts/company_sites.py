#!/usr/bin/env python3
"""
Openings straight from companies' own career sites: jobs in Ireland, and remote
jobs open to all of Europe or the whole world.

Most career sites are filled from a hiring system with a public feed, so one
reader per system covers hundreds of companies. It costs nothing (no Apify
credit) and finds jobs that never reach LinkedIn.

company_sites.json lists the companies, per system, as {name in the feed's
address: company name}. To add one, open its careers page, look which system the
apply links lead to, and add the name from that link:
    greenhouse        boards.greenhouse.io/NAME
    lever             jobs.lever.co/NAME
    ashby             jobs.ashbyhq.com/NAME
    smartrecruiters   jobs.smartrecruiters.com/NAME
    workday           TENANT.wdNUMBER.myworkdayjobs.com/SITE, as TENANT.NUMBER/SITE
    eightfold         HOST/careers/job/..., as HOST/COMPANY.com
    successfactors    HOST/job/..., as HOST

About half of the names come from LastRound AI's directory of hiring systems
(datahub.io/lastroundai-hiring-data, CC BY 4.0), searched for jobs in Ireland on
2026-12-26.

A site that doesn't answer is skipped for the day. Workday lets a GitHub server
read only some of its companies before it asks to stop, so there they take
turns. From a computer at home they all answer:
    SOURCES=companies python3 scripts/search_jobs.py
"""
import collections, html, json, os, re, threading, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor

import requests

LIST   = os.path.join(os.path.dirname(os.path.abspath(__file__)), "company_sites.json")
SOURCE = "Company site"

# Some ads stay up for years (one from 2018 was still there in 2026-12).
MAX_AGE_DAYS = 365

_HEADERS = {
    "User-Agent": "personal-job-search/1.0",
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8", "Accept-Language": "en",
}

# ── Places ────────────────────────────────────────────────────────────────────
_IRELAND = re.compile(r"(?i)\b(?:ireland|irl|dublin|cork|galway|limerick|waterford|kilkenny|athlone|sligo|letterkenny"
                      r"|dundalk|drogheda|shannon|leixlip|maynooth|swords|tralee|ennis|wexford|carlow|naas|bray|uki|uk ?(?:&|and|/) ?i)\b")
# Northern Ireland needs a UK work permit, and there are Dublins in the US.
_US = r"(?:us|usa|united states|oh|ohio|ca|calif\w*|ga|georgia|tx|texas|pa|penn\w*|nh|new hampshire|va|virginia|nc|mi|michigan|ct|connecticut|wi|wisconsin)"
_ELSEWHERE = re.compile(rf"(?i)northern ireland|belfast,? *(?:ireland)?|\b(?:dublin|cork|limerick|bray|ennis|wexford|waterford)[ ,–-]*{_US}\b"
                        rf"|\b{_US} *[-–] *(?:dublin|cork|limerick|bray|ennis|wexford|waterford)\b")


# "Remote - EMEA", "Home based - Worldwide", "Europe (remote)", "Remote, EMEA/LATAM":
# the whole place has to be such a region, as in "Europe, Warsaw" the job is in Warsaw.
_REMOTE = re.compile(r"(?i)(?:(?:fully |100% )?(?:remote|home[- ]based)(?: (?:roles?|in|within|across|from))?)?[\s,:()–-]*(?:the )?"
                     r"(?:(?P<EMEA>emea|europe, middle east,? (?:and|&) africa)|(?P<Europe>europe|eu|european union|eea)"
                     r"|(?P<Worldwide>worldwide|global(?:ly)?|anywhere(?: in the world)?))"
                     r"[\s,:()–-]*(?:(?:fully |100% )?(?:remote(?: work)?|home[- ]based))?[\s)]*")
# Even so, some are for one country: "Forward Deployed Engineer - Spain".
_COUNTRIES = (r"(?:uk|united kingdom|england|london|germany|berlin|munich|france|paris|spain|madrid|barcelona|italy|milan|netherlands|amsterdam|belgium"
              r"|poland|warsaw|portugal|lisbon|romania|bulgaria|serbia|croatia|ukraine|turkey|israel|tel aviv|dubai|uae|saudi arabia|africa|nigeria|kenya|egypt"
              r"|india|pakistan|philippines|nordics?|sweden|denmark|norway|finland|switzerland|austria|czech\w*|hungary|greece|estonia|latvia|lithuania|cyprus"
              r"|dach|benelux|cee|iberia|mena|apac|asia|japan|singapore|australia|canada|brazil|argentina|colombia|latam|latin america|mexico"
              r"|u\.?s\.?a?|united states|americas?)")
_ONE_COUNTRY = re.compile(rf"(?i)\b{_COUNTRIES}(?!\w)")
_MUST_LIVE   = re.compile(rf"(?i)\b(?:must|need(?:s|ed)? to|ha(?:s|ve) to|required to|only|you(?:'re|’re| are)|candidates?)\b[^.\n]{{0,40}}?\b(?:based|locat\w+|resid\w+|liv(?:e|ing)|work)"
                          rf" (?:in|from) (?:the )?{_COUNTRIES}(?!\w)(?![^.\n]{{0,60}}\b(?:or|and|/|europe|emea)\b)")


# Not an opening: "Join our talent network", "Future opportunities".
_NO_OPENING = re.compile(r"(?i)\btalent (?:network|pool|community|pipeline|database)|^talent pool|\bfreelance(?:r)? database|\bfuture (?:opportunit|opening)"
                         r"|\b(?:general|open|speculative|spontaneous) application|\bexpressions? of interest|\bregister (?:your )?interest|\bdon['’]t see")


def in_ireland(place):
    return bool(_IRELAND.search(_ELSEWHERE.sub(" ", place or "")))


def where(job):
    """The part of a job's place that is open to someone in Ireland: its Irish
    places or 'Remote (Europe)' and the like; '' if there is none."""
    places = [p.strip() for p in re.split(r"[;|]", job["location"]) if p.strip()]
    irish  = [p for p in places if in_ireland(p)]
    if irish:
        return "; ".join(irish[:3])
    if not _ONE_COUNTRY.search(job["title"]):
        for p in places:
            for part in {p, *p.split("/")}:
                m = _REMOTE.fullmatch(part.strip())
                if m:
                    return f"Remote ({m.lastgroup})"
    return ""


# ── Fetching ──────────────────────────────────────────────────────────────────
_local = threading.local()


def _get(url, body=None, headers=None):
    """GET, or POST if there's a body. Tries again when the site is busy, but not
    when it has started asking visitors to prove they aren't a program."""
    session = _local.__dict__.setdefault("session", requests.Session())
    for wait in (2, 6, 0):
        r = session.request("POST" if body else "GET", url, json=body, timeout=30, headers={**_HEADERS, **(headers or {})})
        if r.status_code not in (429, 500, 502, 503, 504) or not wait or r.headers.get("cf-mitigated"):
            break
        time.sleep(wait)
    r.raise_for_status()
    return r


def _text(markup):
    """A job ad's HTML as plain text, one line per paragraph or list item."""
    t = re.sub(r"(?i)<br\s*/?>|</(?:p|li|div|h\d|ul|ol|tr)>", "\n", html.unescape(markup or ""))
    t = html.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ")
    return "\n".join(l for l in (re.sub(r"\s+", " ", l).strip() for l in t.split("\n")) if l)


def _day(when):
    """A feed's date (text or a timestamp) as YYYY-MM-DD, or '' if there is none."""
    try:
        if isinstance(when, (int, float)):
            return time.strftime("%Y-%m-%d", time.gmtime(when / 1000 if when > 1e11 else when))
        if re.match(r"\d{4}-\d\d-\d\d", when or ""):
            return when[:10]
    except (TypeError, ValueError):
        return ""
    for style in ("%B %d, %Y", "%b %d, %Y", "%d %b %Y"):
        try:
            return time.strftime("%Y-%m-%d", time.strptime(re.sub(r"\s+", " ", when or ""), style))
        except ValueError:
            pass
    return ""


def _job(title, company, places, url, description="", more=None, published=None):
    """One opening. `more` fetches the description where the list doesn't have it."""
    if not isinstance(places, str):
        places = "; ".join(dict.fromkeys(p for p in places if p))
    return {"title": re.sub(r"\s+", " ", title or "").strip(), "company": company, "location": re.sub(r"\s+", " ", places).strip(" ,;"),
            "source": SOURCE, "url": url, "description": description, "more": more, "published": _day(published)}


# ── One reader per hiring system ──────────────────────────────────────────────
def greenhouse(key, name):
    url = f"https://boards-api.greenhouse.io/v1/boards/{key}/jobs"
    return [_job(j["title"], name, j["location"]["name"] or "", j["absolute_url"], published=j.get("first_published") or j.get("updated_at"),
                 more=lambda id=j["id"]: _text(_get(f"{url}/{id}").json()["content"]))
            for j in _get(url).json()["jobs"]]


def lever(key, name):
    return [_job(j["text"], name, j["categories"].get("allLocations") or [j["categories"].get("location")], j["hostedUrl"], published=j.get("createdAt"),
                 description="\n".join([j.get("descriptionPlain") or "", *(f"{l['text']}\n{_text(l['content'])}" for l in j.get("lists") or []),
                            j.get("additionalPlain") or ""]))
            for j in _get(f"https://api.lever.co/v0/postings/{key}?mode=json").json()]


def ashby(key, name):
    return [_job(j["title"], name, [j.get("location"), *(x.get("location") for x in j.get("secondaryLocations") or [])],
                 j["jobUrl"], j.get("descriptionPlain") or "", published=j.get("publishedAt"))
            for j in _get(f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(key)}").json()["jobs"] if j.get("isListed", True)]


def smartrecruiters(key, name):
    url, jobs = f"https://api.smartrecruiters.com/v1/companies/{key}/postings", []

    def ad(id):
        parts = _get(f"{url}/{id}").json()["jobAd"]["sections"]
        return "\n".join(_text(parts[p].get("text")) for p in ("jobDescription", "qualifications", "additionalInformation") if parts.get(p))
    while True:
        page  = _get(f"{url}?country=ie&limit=100&offset={len(jobs)}").json()
        jobs += [_job(j["name"], name, f"{j['location'].get('city') or ''}, Ireland", f"https://jobs.smartrecruiters.com/{key}/{j['id']}",
                      published=j.get("releasedDate"), more=lambda id=j["id"]: ad(id)) for j in page["content"]]
        if not page["content"] or len(jobs) >= page["totalFound"]:
            return jobs


_WORKDAY_IRELAND = "04a05835925f45b3a59406a2a6b72c8a"       # the same for every company


def _workday_filters(facets, name=None):
    """Every filter value of a site, as (filter, id, label)."""
    for f in facets or []:
        if f.get("id"):
            yield name, f["id"], f.get("descriptor") or ""
        yield from _workday_filters(f.get("values"), f.get("facetParameter") or name)


def _days_ago(text):
    """'Posted 3 Days Ago' as a time; None for 'Posted 30+ Days Ago'."""
    m = re.search(r"(?i)(today)|(yesterday)|\b(\d+) days? ago", text or "")
    return time.time() - 86400 * (0 if m[1] else 1 if m[2] else int(m[3])) if m else None


def workday(key, name):
    tenant, pod, site = re.fullmatch(r"([^.]+)\.(\d+)/(.+)", key).groups()
    host  = f"https://{tenant}.wd{pod}.myworkdayjobs.com"
    api   = f"{host}/wday/cxs/{tenant}/{site}"
    query = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "Ireland"}
    page  = _get(f"{api}/jobs", query).json()
    # By country where the site has that filter, or else by its Irish places.
    # Searching for the word alone also finds ads that only mention Ireland.
    values = list(_workday_filters(page.get("facets")))
    chosen = [(f, id) for f, id, _ in values if id == _WORKDAY_IRELAND] or [(f, id) for f, id, label in values if "ocation" in (f or "") and in_ireland(label)]
    if chosen:
        query.update(appliedFacets={chosen[0][0]: [id for f, id in chosen if f == chosen[0][0]]}, searchText="")
        page = _get(f"{api}/jobs", query).json()
    total, posts = page.get("total") or 0, []
    while page.get("jobPostings"):
        posts += page["jobPostings"]
        query["offset"] += 20
        if query["offset"] >= min(total, 400):
            break
        page = _get(f"{api}/jobs", query).json()

    def ad(path):
        return _text(_get(api + path).json()["jobPostingInfo"].get("jobDescription"))
    jobs = []
    for p in posts:
        path, place = p.get("externalPath"), p.get("locationsText") or ""
        if not path or not p.get("title"):
            continue
        # "3 Locations": the address of the ad names the first one
        if not in_ireland(place) and (chosen or in_ireland(re.sub(r"[-_/]+", " ", path.rsplit("/", 1)[0]))):
            place = "Ireland"
        jobs.append(_job(p["title"], name, place, f"{host}/{site}{path}", more=lambda path=path: ad(path), published=_days_ago(p.get("postedOn"))))
    return jobs


def eightfold(key, name):
    host, domain = key.split("/")
    api, jobs, start = f"https://{host}/api/pcsx", [], 0

    def ad(id):
        time.sleep(1)
        return _text(_get(f"{api}/position_details?position_id={id}&domain={domain}&hl=en").json()["data"]["jobDescription"])
    while True:
        d = _get(f"{api}/search?domain={domain}&query=&location=Ireland&start={start}&sort_by=timestamp").json()["data"]
        jobs += [_job(j["name"], name, j["locations"], f"https://{host}/careers/job/{j['id']}",
                      more=lambda id=j["id"]: ad(id), published=j.get("postedTs")) for j in d["positions"]]
        start += len(d["positions"])
        if not d["positions"] or start >= d["count"]:
            return jobs
        time.sleep(1.5)             # it soon answers "try again later"


def successfactors(key, name):
    jobs, start = [], 0

    def ad(url):
        page = _get(url).text
        return _text(re.split(r'(?i)<[^>]+(?:applylink|btn-apply|jobcolumntwo)|<[^>]+>\s*apply now', page[page.index('jobdescription"'):].split(">", 1)[1])[0])
    while True:
        t    = _get(f"https://{key}/search/?createNewAlert=false&q=&locationsearch=Ireland&startrow={start}").text
        rows = re.findall(r'(?s)<tr[^>]*class="data-row.*?</tr>', t)
        for row in rows:
            path, title = re.search(r'(?s)href="([^"]*/job/[^"]+)"[^>]*>(.*?)</a>', row).groups()
            place, date = (re.search(rf'(?s)class="{c}[^"]*"[^>]*>([^<]*\w[^<]*)<', row) for c in ("jobLocation", "jobDate"))
            url = f"https://{key}{html.unescape(path)}"
            jobs.append(_job(_text(title), name, re.sub(r"\bIE\b", "Ireland", place.group(1)) if place else "Ireland", url,
                             more=lambda url=url: ad(url), published=date and date.group(1).strip()))
        start += len(rows)
        total  = re.search(r"of <b>([\d,]+)</b>", t)
        if not rows or not total or start >= int(total.group(1).replace(",", "")):
            return jobs


# ── Companies with a system of their own ──────────────────────────────────────
def amazon(key, name):
    jobs = []
    while True:
        page  = _get(f"https://www.amazon.jobs/en/search.json?normalized_country_code%5B%5D=IRL&result_limit=100&sort=recent&offset={len(jobs)}").json()
        jobs += [_job(j["title"], name, (j.get("city") or "") + ", Ireland", "https://www.amazon.jobs" + j["job_path"],
                      "\n".join(_text(j.get(p)) for p in ("description", "basic_qualifications", "preferred_qualifications")), published=j.get("posted_date"))
                 for j in page["jobs"]]
        if not page["jobs"] or len(jobs) >= page["hits"]:
            return jobs


def _apple_data(url):
    data = re.search(r'__staticRouterHydrationData = JSON\.parse\("(.*?)"\);', _get(url).text).group(1)
    return json.loads(json.loads(f'"{data}"'))["loaderData"]


def apple(key, name):
    jobs, page = [], 1

    def ad(url):
        j = _apple_data(url)["jobDetails"]["jobsData"]
        return "\n".join(_text(j.get(p)) for p in ("jobSummary", "description", "responsibilities", "minimumQualifications", "preferredQualifications"))
    while True:
        d = _apple_data(f"https://jobs.apple.com/en-ie/search?location=ireland-IRL&page={page}")["search"]
        for j in d["searchResults"]:
            url = f"https://jobs.apple.com/en-ie/details/{j['positionId']}/{j['transformedPostingTitle']}"
            jobs.append(_job(j["postingTitle"], name, "; ".join(l["name"] for l in j["locations"]) + ", Ireland", url,
                             more=lambda url=url: ad(url), published=j.get("postDateInGMT")))
        if not d["searchResults"] or len(jobs) >= d["totalRecords"]:
            return jobs
        page += 1


def google(key, name):
    jobs, page = [], 1
    while True:
        t = _get(f"https://www.google.com/about/careers/applications/jobs/results/?location=Ireland&page={page}").text
        found, _, total, _ = json.loads(re.search(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(\[.*?\]), sideChannel", t, re.S).group(1))
        jobs += [_job(j[1], name, [l[0] for l in j[9]], f"https://www.google.com/about/careers/applications/jobs/results/{j[0]}",
                      "\n".join(_text(j[n][1]) for n in (10, 3, 4) if j[n]))
                 for j in found or []]
        if not found or len(jobs) >= total:
            return jobs
        page += 1


def netflix(key, name):
    host = "https://explore.jobs.netflix.net"
    page = re.search(r'id="smartApplyData"[^>]*>(.*?)</code>', _get(f"{host}/careers?location=Ireland").text, re.S).group(1)
    return [_job(j["name"], name, j["location"] or "", f"{host}/careers/job/{j['id']}", published=j.get("t_create"),
                 more=lambda id=j["id"]: _text(_get(f"{host}/api/apply/v2/jobs/{id}?domain=netflix.com").json()["job_description"]))
            for j in json.loads(html.unescape(page))["positions"]]


def tiktok(key, name):
    jobs = []
    while True:
        body = {"recruitment_id_list": [], "job_category_id_list": [], "subject_id_list": [], "location_code_list": ["CT_37"],     # Dublin
                "keyword": "", "limit": 100, "offset": len(jobs)}
        d = _get("https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts", body, {"website-path": "tiktok"}).json()["data"]
        jobs += [_job(j["title"], name, "Dublin, Ireland", f"https://lifeattiktok.com/search/{j['id']}", f"{j['description']}\n{j['requirement']}")
                 for j in d["job_post_list"] or []]
        if not d["job_post_list"] or len(jobs) >= d["count"]:
            return jobs


# How many sites of a system are read at the same time.
READERS = {greenhouse: 8, lever: 6, ashby: 6, smartrecruiters: 4, workday: 4, eightfold: 6, successfactors: 6,
           amazon: 1, apple: 1, google: 1, netflix: 1, tiktok: 1}
# After this many "too many requests" the rest of a system waits for another day.
MAX_REFUSALS = 3


def _in_turn(sites):
    """A system's sites, each day starting 8 further down the list."""
    sites = list(sites.items())
    first = int(time.time() // 86400) * 8 % len(sites)
    return sites[first:] + sites[:first]


def search(wanted, only=None):
    """All openings on these sites for someone in Ireland. The ones wanted() is
    true for come with their description."""
    with open(LIST, encoding="utf-8") as f:
        companies = json.load(f)
    found, failed, counts = [], [], collections.Counter()
    refusals, waiting_turn = collections.Counter(), collections.Counter()
    oldest = _day(time.time() - MAX_AGE_DAYS * 86400)

    def refused(reader, e):
        code = getattr(getattr(e, "response", None), "status_code", None)
        refusals[reader.__name__] += code == 429
        return code

    def read(reader, key, name):
        if refusals[reader.__name__] >= MAX_REFUSALS:
            waiting_turn[reader.__name__] += 1
            return
        try:
            jobs = [dict(j, location=where(j)) for j in reader(key, name)
                    if j["title"] and where(j) and not _NO_OPENING.search(j["title"])]
        except Exception as e:
            failed.append(f"{name} ({refused(reader, e) or type(e).__name__})")
            return
        for j in jobs:
            more = j.pop("more")
            if j["published"] and j["published"] < oldest:
                counts["old"] += 1
                continue
            if more and wanted(j):
                try:
                    j["description"] = more()
                except Exception as e:      # not in the tracker yet, so the next run tries again
                    refused(reader, e)
                    counts["unread"] += 1
                    continue
            if j["location"].startswith("Remote (") and _MUST_LIVE.search(j["description"]):
                counts["elsewhere"] += 1
                continue
            found.append(j)

    started = time.time()
    pools   = [(ThreadPoolExecutor(n), reader) for reader, n in READERS.items() if companies.get(reader.__name__) and (not only or reader.__name__ in only)]
    waiting = [pool.submit(read, reader, key, name) for pool, reader in pools for key, name in _in_turn(companies[reader.__name__])]
    for w in waiting:
        w.result()
    read_now = len(waiting) - len(failed) - sum(waiting_turn.values())
    print(f"        {read_now} career sites read in {time.time() - started:.0f} s → {len(found)} openings, "
          f"{sum(j['location'].startswith('Remote (') for j in found)} of them remote in Europe or worldwide"
          + (f"; {counts['unread']} ads couldn't be opened" if counts["unread"] else ""))
    print(f"        left out: {counts['old']} more than a year old, {counts['elsewhere']} remote but only for people in another country")
    if failed:
        print(f"        {len(failed)} didn't answer: " + ", ".join(sorted(failed)[:60]))
    for system, n in waiting_turn.items():
        print(f"        {system} asked us to stop for today: {n} more companies get their turn on the next days")
    return found
