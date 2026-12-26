#!/usr/bin/env python3
"""
Multi-platform Ireland job search pipeline.

Sources:
  1. LinkedIn   — worldunboxer/rapid-linkedin-scraper ($0.00035/job incl. details;
                  from 2026-12-30 also $0.0001 per job we ask it to skip)
  2. Indeed IE  — valig/indeed-jobs-scraper (99.8% success, $0.0001/result)
  3. Glassdoor  — valig/glassdoor-jobs-scraper ($0.0004/result; SWE searches only)
  4. Companies' own career sites — free, see company_sites.py

  (IrishJobs and Jobs.ie scrapers still exist below but are disabled in main();
  see the note there.)

All sources return structured data. Deduplicates against existing jobs.json;
software jobs a company posts again can come back (see KnownJobs).
"""
import os, re, json, hashlib, time, inspect, collections, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from apify_client import ApifyClient

import company_sites

def _clean_token(raw):
    """The repo secret as a usable token. Pastes often carry stray spaces,
    quotes, a 'Bearer ' prefix or a whole 'APIFY_TOKEN=...' line, and Apify
    answers all of those with 401."""
    t = (raw or "").strip()
    m = re.search(r"apify_api_[A-Za-z0-9]+", t)
    return m.group(0) if m else t.strip("'\" ")

def token_shape(t):
    """What the secret looks like, without revealing it."""
    if not t:
        return "the secret is empty"
    if t.startswith("apify_api_"):
        return f"the secret is {len(t)} characters and starts with apify_api_ like a personal API token"
    return (f"the secret is {len(t)} characters and does not start with apify_api_, "
            "so it is not a personal API token")

APIFY_TOKEN = _clean_token(os.environ.get("APIFY_TOKEN"))
ROOT        = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS_FILE   = os.path.join(ROOT, "web", "data", "jobs.json")

# ── What to search ────────────────────────────────────────────────────────────
# A group's category is only a fallback: strict_category() files each job by its
# own title. Category names MUST EXACTLY MATCH the chip values in web/index.html
# (Java / Backend, Python, Data Analyst, Data Scientist, Data Engineer, AI / ML,
# IT Support, Full Stack, Production Support, Trust & Safety). If you add a new
# one here, also add a matching chip in the dashboard, otherwise those jobs
# won't appear under any filter.
#
# Order = priority: software engineering runs first, so running out of time or
# Apify credit can only cut what comes after it.
#
#   linkedin          LinkedIn searches; senior titles are excluded (NO_SENIOR). They
#                     all go in one scraper run, which merges the repeats itself.
#   linkedin_max      Most new jobs one such run returns. In a group with linkedin_all,
#                     a run that comes back full is repeated for the rest.
#   linkedin_by_city  Searches repeated for each of CITIES on a catch-up run: LinkedIn
#                     shows at most ~1,000 jobs per search, however many there are.
#   indeed            Indeed searches, up to indeed_max results each.
#   glassdoor         Glassdoor searches, up to glassdoor_max results each. It costs
#                     4x Indeed per result, so software searches only.
#
# An extra LinkedIn search only costs what it finds that the others didn't, so
# those lists are long. The end of the log says how many jobs each search added:
# prune by that. (Until 2026-12-26 this was 107 separate searches; 37 of them
# never kept a job over five runs. That day 20 more were tried, 30 days back:
# 2,000 postings the others hadn't found, $0.66, and 6 jobs. Six of the 20 stayed.)
SEARCH_GROUPS = [
    {"label": "Java, backend and software engineering", "category": "Full Stack",
     "linkedin":       ["java developer", "java", "spring boot", "software engineer",
                        "software developer", "software development engineer",
                        "backend engineer", "full stack developer", "web developer",
                        "application developer", "api developer",
                        "graduate software engineer", "junior software engineer",
                        "associate software engineer", "entry level software engineer",
                        "software engineer intern", "junior developer", "graduate developer"],
     "linkedin_max":   1000,
     "linkedin_all":   True,
     "linkedin_by_city": ["java developer", "software engineer", "software developer",
                          "full stack developer"],
     "indeed":         ["java developer", "java software engineer", "software engineer",
                        "software developer", "software development engineer",
                        "backend developer", "full stack developer"],
     "indeed_max":     300,
     "glassdoor":      ["java developer", "java software engineer", "software engineer",
                        "software developer", "software development engineer",
                        "backend developer", "full stack developer"],
     "glassdoor_max":  100},
    {"label": "Other languages, web and mobile", "category": "Full Stack",
     "linkedin":       ["frontend developer", "react developer", "angular developer",
                        "node.js developer", "typescript developer", ".net developer",
                        "c# developer", "c++ developer", "embedded software engineer",
                        "python developer", "golang developer", "kotlin developer",
                        "php developer", "ruby developer", "mobile developer",
                        "android developer", "ios developer", "game developer"],
     "linkedin_max":   1000,
     "linkedin_all":   True,
     "indeed":         ["graduate software engineer", "frontend developer",
                        ".net developer", "c++ developer", "python developer",
                        "web developer", "mobile developer"],
     "indeed_max":     300,
     "glassdoor":      ["graduate software engineer", ".net developer", "c++ developer",
                        "python developer", "mobile developer"],
     "glassdoor_max":  50},
    {"label": "Data, AI, testing and business systems", "category": "Full Stack",
     "linkedin":       ["data engineer", "sql developer", "database developer",
                        "database administrator", "etl developer", "bi developer",
                        "power bi developer", "ai engineer", "machine learning engineer",
                        "llm engineer", "mlops engineer", "test automation engineer",
                        "qa engineer", "software tester", "sdet", "rpa developer",
                        "integration developer", "integration engineer",
                        "salesforce developer", "servicenow developer", "sap developer",
                        "dynamics 365 developer", "power platform developer",
                        "solutions engineer", "forward deployed engineer",
                        "implementation engineer"],
     "linkedin_max":   1000,
     "linkedin_all":   True,
     "indeed":         ["data engineer", "ai engineer", "test automation engineer"],
     "indeed_max":     300,
     "glassdoor":      ["data engineer"],
     "glassdoor_max":  50},
    # Hari's other core skill (production support at HCL).
    {"label": "Support, DevOps, cloud and security", "category": "Production Support",
     "linkedin":       ["application support engineer", "application support analyst",
                        "production support engineer", "software support engineer",
                        "technical support engineer", "support engineer",
                        "devops engineer", "site reliability engineer",
                        "platform engineer", "cloud engineer", "cloud support engineer",
                        "infrastructure engineer", "systems engineer", "linux engineer",
                        "kubernetes engineer", "release engineer", "operations engineer",
                        "security engineer", "cyber security analyst", "soc analyst",
                        "network engineer", "noc engineer", "iam engineer"],
     "linkedin_max":   1000,
     "linkedin_all":   True,
     "indeed":         ["application support engineer", "production support engineer",
                        "devops engineer", "site reliability engineer",
                        "platform engineer", "cloud engineer"],
     "indeed_max":     300,
     "glassdoor":      ["application support engineer", "devops engineer",
                        "platform engineer", "cloud engineer"],
     "glassdoor_max":  50},
    {"label": "Trust & Safety", "category": "Trust & Safety",
     "linkedin":       ["trust and safety", "trust and safety analyst",
                        "trust and safety specialist", "policy enforcement specialist",
                        "online safety analyst", "integrity analyst"],
     "linkedin_max":   150,
     "indeed":         ["trust and safety", "integrity analyst"]},
    {"label": "Data Scientist", "category": "Data Scientist",
     "linkedin":       ["data scientist", "graduate data scientist", "junior data scientist"],
     "linkedin_max":   200},
    {"label": "Data Analyst", "category": "Data Analyst",
     "linkedin":       ["data analyst", "junior data analyst", "graduate data analyst",
                        "business analyst", "associate business analyst",
                        "technical business analyst", "business intelligence analyst",
                        "reporting analyst", "systems analyst"],
     "linkedin_max":   400,
     "indeed":         ["junior data analyst", "associate business analyst"]},
    {"label": "IT Support", "category": "IT Support",
     "linkedin":       ["IT support engineer", "IT support analyst",
                        "junior IT support engineer", "graduate IT support",
                        "service desk analyst", "helpdesk analyst",
                        "desktop support engineer", "systems administrator",
                        "IT technician", "network administrator", "IT support specialist",
                        "end user computing engineer"],
     "linkedin_max":   400,
     "indeed":         ["graduate IT support", "IT support analyst"]},
]
CITIES = ["Dublin, Ireland", "Cork, Ireland", "Galway, Ireland", "Limerick, Ireland"]
CATCH_UP_DAYS   = 7       # looking back this far or more is a catch-up run
LINKEDIN_PASSES = 3       # for a group with linkedin_all

# Results per Indeed search where a group sets no maximum of its own.
RESULTS_PER_QUERY = 15

# Added to the LinkedIn searches. Senior titles are dropped anyway (see the
# experience filter), but they used to fill most of a search's limit: 33 of the
# first 60 "software engineer" results on 2026-12-26, and 8 with these words.
# Jobs that only mention them in the description still come back.
NO_SENIOR = " NOT senior NOT lead NOT staff NOT principal NOT manager"

# In these categories a job the company posts again may come back (KnownJobs),
# once the old one has been off the list or No Longer Available this long, or
# this long after he applied or was turned down. Sooner than that it is most
# likely still the same opening.
SOFTWARE_CATEGORIES = {"Java / Backend", "Python", "Full Stack", "Production Support",
                       "AI / ML", "Data Engineer"}
REPOST_AFTER_DAYS  = 30
REAPPLY_AFTER_DAYS = 90

# How many days back each source looks. Daily runs only need a few days (dedup
# skips known jobs); after a gap, run the workflow by hand with a larger
# lookback_days to catch up. Indeed can't go past 14 days.
LOOKBACK_DAYS = max(1, int(os.environ.get("LOOKBACK_DAYS") or 3))

# Where to look (comma-separated): "companies" is their own career sites, the
# rest are job boards. A retry after one board failed can re-run just that board
# instead of paying again for the others; "companies" alone costs nothing.
SOURCES = {s.strip().lower() for s in
           (os.environ.get("SOURCES") or "companies,linkedin,indeed,glassdoor").split(",") if s.strip()}

# Only these LinkedIn searches (comma-separated) instead of all the ones above.
# For a new one: run it alone, 30 days back, before it joins the daily run.
ONLY_SEARCHES = [s.strip() for s in (os.environ.get("ONLY_SEARCHES") or "").split(",") if s.strip()]

# A healthy Glassdoor run takes ~50 s; anything past this is a hung retry loop.
GLASSDOOR_TIMEOUT_SECS = 90

# The LinkedIn actor's own limit is 12 hours, so one search that keeps paging
# (e.g. digging past hundreds of known jobs for new ones) could stall a whole
# run. Allowed per search, up to the maximum for a run with many searches. A
# timed-out run still returns what it collected.
LINKEDIN_TIMEOUT_SECS     = 240
LINKEDIN_MAX_TIMEOUT_SECS = 1500

# Stop starting new searches after this long and move on to saving + resumes,
# so a slow run can never hit GitHub's 6-hour limit and lose everything.
# Searches run in priority order, so only the lowest-priority ones get cut.
SEARCH_BUDGET_MINUTES = int(os.environ.get("SEARCH_BUDGET_MINUTES") or 150)

# Stop starting new searches when the Apify account has less than this left
# for the month. Without it, the monthly hard limit hit mid-run and every
# later search silently returned nothing (Oct 2026). An Indeed and a Glassdoor
# search can charge at most $0.12 together; a LinkedIn run is capped to what is
# left after that (see search_linkedin).
CREDIT_RESERVE_USD = float(os.environ.get("APIFY_CREDIT_RESERVE_USD") or 0.30)

# ── Experience filter ──────────────────────────────────────────────────────────
# Hari has about 3.5 years of experience, so roles asking for more are dropped,
# both by title (Senior, Lead, ...) and by the years the JD asks for.
MAX_YEARS_EXPERIENCE = float(os.environ.get("MAX_YEARS_EXPERIENCE") or 3.5)

# Senior whatever else the title says ("Associate Director", "Senior
# Associate", "Lead Graduate Engineer").
SENIOR_TITLE_KEYWORDS = re.compile(
    r"\b(senior|snr|sr\.?|lead|principal|staff|head\s+of|director|vp\b|vice\s+president"
    r"|chief|cto|cio|architect|leader|expert|experienced|level\s+[4-9]"
    r"|(?:engineer|developer|analyst)\s+(?:iv|v|vi|[4-9])"
    r"|[4-9]\+?\s*years?|[1-9][0-9]\+?\s*years?)\b",
    re.IGNORECASE
)
# Senior-sounding words that a junior keyword outweighs ("Graduate Consultant").
SOFT_SENIOR_TITLE_KEYWORDS = re.compile(r"\b(manager|consultant)\b", re.IGNORECASE)
JUNIOR_TITLE_KEYWORDS = re.compile(
    r"\b(junior|jr\.?|graduate|grad\b|intern|trainee|associate|entry.?level"
    r"|new\s+grad|early\s+career|apprentice|software\s+engineer\s+i{1,2}$"
    r"|engineer\s+i{1,2}$|swe\s+i{1,2}$)\b",
    re.IGNORECASE
)

def is_experience_appropriate(title: str) -> bool:
    if SENIOR_TITLE_KEYWORDS.search(title):
        return False
    if JUNIOR_TITLE_KEYWORDS.search(title):
        return True
    return not SOFT_SENIOR_TITLE_KEYWORDS.search(title)   # neutral titles → include

# Years of experience a JD asks for: "4+ years of experience", "3-5 years'
# experience", "minimum of five (5) years in a similar role", "5 yrs building
# APIs". For a range the lower bound counts ("3-5 years" passes a 3.5 cap),
# also when HTML stripping glued it to the previous word ("Requirements3-5").
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
              "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_NUM = r"(?:\d{1,2}(?:\.\d)?|one|two|three|four|five|six|seven|eight|nine|ten)"
_YEARS_REQ = re.compile(
    rf"(?i)(?<!\d)(?<!\d\.)({_NUM})\)?\s*(?:\+|plus|or more|or above)?\s*"
    rf"(?:(?:-|–|—|to)\s*{_NUM}\s*\+?\s*)?"
    r"(?:years?|yrs?)\b"
    r"(?=[^.;\n]{0,70}?\b(?:experience|exp\b|expertise|background|track record|hands[- ]on"
    r"|commercial|professional|industry|in (?:a |an |the )?(?:similar|relevant|software|engineering"
    r"|development|backend|java|python|devops|cloud|data|it\b|tech|technical|production|support"
    r"|trust|content|moderation|policy|operations|role|position|field)"
    r"|building|developing|working|writing|designing|delivering|programming|coding|using))"
)

# "Bachelor's and 4+ years, or Master's and 2+ years" / "4+ years (BS) or 2+
# years (MS)": Hari has an MSc, so the Master's number is the one he needs.
_MASTERS_OPTION = re.compile(
    rf"(?i)\bor\s+(?:an?\s+)?(?:master\S*|m\.?sc\b)[^.\n]{{0,140}}?\b({_NUM})\s*\+?\s*(?:years?|yrs?)\b"
    rf"|\bor\s+({_NUM})\s*\+?\s*(?:years?|yrs?)\s*\((?:m\.?sc?\b|master)"
)
_LOWER_DEGREE = re.compile(r"(?i)bachelor|\bb\.?sc?\b|\bbeng\b|undergraduate|high school|diploma")

def required_years(description: str) -> float:
    """Largest number of years of experience the JD asks for (0 if none).
    Numbers above 10 are ignored: "over 25 years of experience" is the company
    describing itself, not a requirement."""
    text   = description or ""
    number = lambda tok: float(_NUM_WORDS.get(tok.lower()) or tok)
    found  = [(m.start(), m.end(), number(m.group(1))) for m in _YEARS_REQ.finditer(text)]
    found  = [f for f in found if 1 <= f[2] <= 10]
    for m in _MASTERS_OPTION.finditer(text):
        # The number just before it, in the same sentence and tied to a lower
        # degree, is the same requirement for people without a Master's.
        before = [f for f in found if f[1] <= m.start() <= f[1] + 220]
        if (before and ". " not in text[before[-1][1]:m.start()]
                and _LOWER_DEGREE.search(text[max(0, before[-1][0] - 200):before[-1][1] + 12])):
            found.remove(before[-1])
            found.append((m.start(), m.end(), number(m.group(1) or m.group(2))))
    return max((f[2] for f in found), default=0.0)

def exceeds_max_experience(description: str, max_years: float = MAX_YEARS_EXPERIENCE) -> bool:
    """True if the JD asks for more than max_years of experience (all domains)."""
    return required_years(description) > max_years

# Companies whose listings should never enter the tracker (gig-work / AI-trainer
# spam that floods every search query with hundreds of near-duplicate roles).
COMPANY_BLOCKLIST = {"dataannotation", "data annotation", "joblet", "crewlia", "data robotics"}
# Matched as whole names only (too short to match safely as a substring).
COMPANY_BLOCKLIST_EXACT = {"hired", "begun"}

def is_company_allowed(company: str) -> bool:
    c = (company or "").lower().strip()
    return c not in COMPANY_BLOCKLIST_EXACT and not any(b in c for b in COMPANY_BLOCKLIST)

# Titles that aren't software-engineering roles. Scrapers ingest these because
# generic queries like "graduate engineer" or "junior analyst" match civil/lab/
# admin postings. Drop them at ingestion so the tracker stays SWE-focused.
NON_SWE_TITLE = re.compile(
    r"\b("
    # Construction / civil / mechanical / electrical engineering
    r"civil (engineer|technician)|graduate civil|civil engineering|"
    r"mechanical engineer|graduate mechanical|hvac|"
    r"(graduate )?electrical engineer|power engineer|"
    r"wastewater|geospatial|surveyor|site engineer|construction|landscape (architect|engineer)|"
    r"roads and streets|elec\. engineer|"
    r"chemical engineer|process engineer|quantity surveyor|building services|"
    r"ehs |environmental consultant|heritage consultant|continuous improvement|"
    # Lab / Medical / Biotech / Pharma
    r"medical scientist|laboratory support|lab analyst|biopharma|biomedical|microbiology|"
    r"pharmacology|haematology|qc analyst|complaint investigation|"
    r"(associate|principal) research scientist|pharmaceutical|"
    # Sales / Marketing / Finance / Admin (non-technical)
    r"sales path|sales (graduate|associate)|marketing analyst|"
    r"accounts payable|accounts receivable|patient administrator|"
    r"junior administrator|landscape architect|change analyst|"
    r"project manager- change|graduate sales|business unit coordinator|"
    r"document controller|junior business analyst - revenue|financial analyst(?! .*tech)|"
    r"graduate health (and|&) safety|health (and|&) safety consultant"
    r")\b",
    re.I,
)

def is_swe_title(title: str) -> bool:
    return is_software_role(title) or not NON_SWE_TITLE.search(title or "")

# ── Relevance allow-list ──────────────────────────────────────────────────────
# The boards pad thin searches with whatever they have: on 2026-11-07 the
# "software engineer" searches brought in accountants, supply planners, sales
# and manufacturing roles, and ~80% of the day's 502 new jobs were off-target.
# So a title now has to name a tech role to get in, and role-defining non-tech
# words win even over a tech word ("PLC Programmer", "Manufacturing Automation
# Engineer", "Analog IC Design Engineer").
def _words(*alternatives):
    return re.compile(r"(?i)\b(?:" + "|".join(alternatives) + r")\b")

# A title that plainly names a software job. The industry words below then only
# say what the product is ("Software Engineer, Supply Chain", "Linux Software
# Engineer - Next-Gen Silicon"), except these, which make it another trade.
_SOFTWARE_ROLE = re.compile(
    r"(?i)(?<![\w.])(?:software|sw|web|java|python|golang|full[- ]?stack|back[- ]?end|front[- ]?end"
    r"|mobile|android|ios|react|\.net|c#|c\+\+)\s+(?:software\s+)?(?:development\s+)?(?:engineer|developer)\b"
    r"|\b(?:sde|swe)\b")
_NEVER_SOFTWARE = _words(
    r"plc", r"scada", r"dcs", r"delta ?v", r"mes", r"cnc", r"lims", r"controls? engineer",
    r"analog", r"asic", r"fpga", r"field (?:service|services)", r"ai (?:trainer|training|tutor)",
)

def is_software_role(title: str) -> bool:
    return bool(_SOFTWARE_ROLE.search(title or "")) and not _NEVER_SOFTWARE.search(title or "")

_HARD_NON_TECH = _words(
    # manufacturing, supply chain, logistics, engineering trades
    r"manufactur\w*", r"supply", r"planner", r"procurement", r"purchasing", r"buyers?",
    r"logistics", r"warehouse", r"inventory", r"freight", r"forklift", r"rigger", r"crane",
    r"production (?:operator|technician|supervisor|engineer|planning|planner|co-?ordinator)",
    r"process (?:engineer|development|science|technician)", r"mould\w*", r"mold\w*", r"lean",
    r"npi", r"npd", r"maintenance", r"mechanical", r"electrical", r"civil", r"structural",
    r"chemical", r"drainage", r"rail", r"commissioning", r"cost engineer", r"project engineer",
    r"controls engineer", r"plc", r"scada", r"dcs", r"delta ?v", r"mes", r"cnc", r"cad programmer",
    r"(?<!software )(?<!test )(?<!qa )(?<!cloud )(?<!devops )(?<!network )(?<!it )"
    r"(?<!security )(?<!azure )(?<!aws )(?<!ai )(?<!ai & )(?<!ai and )"
    r"automation (?:engineer|graduate|equipment|technician)",
    r"(?<!software )(?<!data )quality (?:engineer|graduate|technician|specialist|officer|control|validation"
    r"|& compliance|and compliance|& governance|and governance)",
    r"qc", r"pqa", r"csv", r"gmp", r"validation (?:engineer|specialist|analyst)", r"qualified person",
    r"(?<!ai )lab", r"laborator\w*", r"chemist", r"microbiolog\w*", r"technologist", r"clinical",
    r"regulatory affairs", r"health,? (?:and |& )?safety", r"environmental health", r"ehs", r"shesq", r"lims",
    r"data integrity",
    # hardware, electronics, field service
    r"analog", r"asic", r"fpga", r"mixed[- ]signal", r"ic design\w*", r"verification engineer",
    r"semiconductor", r"silicon", r"gpu design", r"rf engineer", r"camera tuning",
    r"characteri[sz]ation", r"optic\w*", r"photonic\w*", r"security systems",
    r"field (?:service|services|technical|engineer|network|customer|safety)",
    # finance and accounting roles
    r"accountants?", r"accounting", r"bookkeep\w*", r"book keeper", r"auditor", r"payroll",
    r"fp&a", r"underwrit\w*", r"credit control\w*", r"transfer agency",
    r"fund (?:accountant|accounting|administrator|administration)",
    # sales, recruitment, customer service
    r"sales", r"account executive", r"business develop\w*", r"merchandis\w*", r"recruit\w*",
    r"talent acquisition", r"customer (?:service|care)", r"receptionist", r"front of house",
    r"showroom", r"aftersales",
    # gig AI-training work and other non-tech roles
    r"company secretar\w*", r"information developer", r"ai (?:trainer|training|tutor)",
    r"data (?:entry|verification|accuracy|assessment|review|reviewer)",
    r"teacher", r"tutor", r"lecturer", r"nurs(?:e|es|ing)", r"care (?:assistant|worker)",
    r"social care", r"youth", r"housing", r"veterinary", r"dental", r"dentistry",
    r"farm\w*", r"ecolog\w*", r"ombudsman", r"hydro\w*", r"critical facilities",
    r"lqa", r"hr (?:business )?partner", r"compensation", r"physical security", r"sprinklers?",
    r"hardware (?:test|validation|verification|design)", r"field applications? engineer",
    r"product designer", r"control systems? engineer", r"implants?", r"estimators?",
)

# Roles that need a language other than English.
_LANGUAGE_ROLE = _words(
    r"speaking", r"speakers?", r"bilingual", r"multilingual", r"fluent",
    r"german", r"french", r"italian", r"spanish", r"portuguese", r"dutch", r"flemish", r"polish",
    r"russian", r"turkish", r"chinese", r"mandarin", r"cantonese", r"japanese", r"korean",
    r"arabic", r"hebrew", r"greek", r"czech", r"slovak", r"hungarian", r"romanian", r"bulgarian",
    r"croatian", r"serbian", r"ukrainian", r"swedish", r"danish", r"norwegian", r"finnish",
    r"nordics?", r"icelandic", r"estonian", r"latvian", r"lithuanian", r"thai", r"vietnamese",
    r"kazakh", r"uzbek", r"azerbaijani", r"armenian", r"georgian", r"mongolian", r"burmese", r"khmer",
    r"tagalog", r"filipino", r"albanian", r"macedonian", r"bosnian", r"slovenian", r"catalan", r"maltese",
    r"somali", r"swahili", r"amharic", r"kurdish", r"pashto", r"afrikaans",
    r"indonesian", r"malay", r"hindi", r"urdu", r"farsi", r"persian", r"benelux", r"dach",
)

# A title with one of these is a tech role.
_STRONG_TECH = _words(
    r"software", r"developers?", r"programmers?", r"dev ?ops", r"devsecops", r"sre",
    r"sw engineer(?:ing)?", r"release engineer", r"bi engineer",
    r"site reliability", r"sde", r"swe", r"sdet", r"full[- ]?stack", r"back[- ]?end",
    r"front[- ]?end", r"web (?:engineer|developer)", r"mobile (?:engineer|developer|app\w*)",
    r"ios", r"android", r"flutter", r"react", r"angular", r"vue(?:\.?js)?", r"node(?:\.?js)?",
    r"java", r"j2ee", r"spring boot", r"python", r"golang", r"kotlin", r"scala", r"typescript",
    r"javascript", r"rust", r"ruby", r"rails", r"php", r"perl",
    r"cloud (?:engineer|developer|architect|support|operations|platform|consultant|administrator)",
    r"cloud native", r"cloud ?ops", r"cloud infrastructure",
    r"(?:cloud|security|azure|aws|ai|ai &|ai and) automation engineer",
    r"aws", r"azure", r"gcp", r"kubernetes", r"k8s", r"terraform", r"ansible",
    r"platform engineer", r"infrastructure (?:engineer|analyst|support)",
    r"data (?:engineer|engineering|scientist|science|modell?er|architect|platform|warehouse)",
    r"data quality engineer",
    r"machine learning", r"ml", r"deep learning", r"nlp", r"llm", r"computer vision", r"mlops",
    r"ai (?:engineer|developer|scientist|researcher|enablement|software|platform|solutions?)",
    r"ai (?:[\w&]+ ){1,3}engineer", r"artificial intelligence (?:engineer|developer|scientist)", r"agentic",
    r"generative ai", r"gen ?ai", r"database", r"dba", r"etl", r"elt", r"snowflake",
    r"databricks", r"sql", r"power ?bi", r"tableau", r"looker",
    r"information technology", r"help ?desk", r"service desk", r"desktop support",
    r"end[- ]user (?:support|computing|services)", r"deskside", r"tech(?:nical)? support",
    r"systems? (?:administrator|admin|engineer|developer|dev(?:elopment)? engineer)", r"sysadmin", r"linux", r"unix",
    r"windows (?:engineer|administrator|support|server)", r"wintel", r"vmware", r"citrix",
    r"active directory", r"m365", r"(?:office|microsoft) 365", r"intune", r"data ?cent(?:er|re)",
    r"network (?:(?:dev\w*|operations|automation|production|service|security) )?engineer",
    r"network (?:administrator|technician|support|analyst)",
    r"applications? (?:support|developer|engineer|analyst)", r"production support",
    r"qa (?:engineer|analyst|tester|automation|test\w*)",
    r"quality assurance (?:engineer|analyst|tester|automation|test\w*)",
    r"testers?", r"test(?:ing)? (?:engineer|analyst|automation)", r"automation test\w*",
    r"security (?:engineer|analyst|operations|test\w*|enablement|researcher)", r"cyber\w*",
    r"soc (?:analyst|engineer)", r"penetration", r"vulnerability", r"infosec", r"incident response",
    r"integrations? (?:engineer|developer)", r"microservices", r"forward deployed",
    r"salesforce", r"service ?now", r"kdb", r"applied ai", r"copilot",
    r"(?:ai|data|technology|analytics)(?:,| &| and)+ (?:ai|data|technology|analytics)",
    r"sap (?:developer|abap|basis|consultant|analyst)", r"abap",
    r"mainframe", r"z/?os", r"db2", r"cobol", r"app ?ops", r"finops",
    r"threat (?:intelligence|detection|hunt\w*|research\w*)", r"firmware", r"rtos", r"iam engineer",
    r"euc engineer", r"accessibility engineer", r"incident management engineer",
    r"network operations cent(?:er|re)", r"level [1-3] engineer", r"managed services engineer", r"dynamics (?:365|crm|developer)",
)
_STRONG_TECH_SYMBOLS = re.compile(r"(?i)(?:\.net\b|\bc#|\bc\+\+)")
_IT_WORD = re.compile(r"\b(?:IT|ICT)\b")     # case-sensitive: not the word "it"

# Non-tech domains: drop the title unless a strong tech word is also there
# ("Java Developer - Financial Services" stays, "Finance Analyst" goes).
_SOFT_NON_TECH = _words(
    r"financ\w*", r"investments?", r"investor", r"insurance", r"claims", r"payments?",
    r"pricing", r"trad(?:er|ing)", r"treasury", r"credit", r"lending", r"banking", r"funds?",
    r"custody", r"derivatives", r"restructuring", r"private (?:credit|markets|equity)",
    r"real (?:estate|assets)", r"compliance", r"regulatory", r"legal", r"solicitor",
    r"paralegal", r"risk", r"aml", r"kyc", r"tax", r"audit\w*", r"actuar\w*",
    r"marketing", r"commercial", r"customer", r"clients?", r"retail", r"brand", r"campaigns?",
    r"call cent(?:er|re)", r"contact cent(?:er|re)",
    r"paid (?:social|media)", r"social media", r"seo", r"copywriter", r"public relations",
    r"communications", r"hr", r"human resources", r"talent", r"resourcing", r"reward", r"people",
    r"admin\w*", r"office", r"operations", r"co-?ordinator", r"executive", r"assistant",
    r"officer", r"secretary", r"project (?:manager|co-?ordinator|executive)", r"programme manager",
    r"product (?:owner|manager|designer|specialist|marketing)", r"proposal", r"bid",
    r"designer", r"ux", r"graphic", r"creative", r"research(?:er)?", r"market", r"strateg\w*",
    r"energy", r"sustainab\w*", r"environmental", r"health", r"safety", r"medical",
    r"healthcare", r"pharma\w*", r"care", r"facilities", r"construction", r"transport", r"cad",
    r"technician",
)

# Tech-leaning titles that are only trusted without a non-tech domain word.
_WEAK_TECH = _words(
    r"business analyst", r"systems? analyst", r"product analyst", r"technical analyst",
    r"engineering analyst",
    r"technology (?:analyst|graduate|programme|program|associate|consultant)",
    r"support (?:engineer|analyst)", r"technical services", r"escalations? engineer",
    r"deployment engineer", r"disaster recovery", r"solutions? engineer",
)

def is_relevant_title(title: str) -> bool:
    """True if the title names a role in one of Hari's domains."""
    t = re.sub(r"(?i)\bengineers\b", "Engineer", title or "")
    if _LANGUAGE_ROLE.search(t):
        return False
    if is_software_role(t):
        return True
    if _HARD_NON_TECH.search(t):
        return False
    if _STRONG_TECH.search(t) or _STRONG_TECH_SYMBOLS.search(t) or _IT_WORD.search(t):
        return True
    if _TS_TITLE.search(t) or strict_category(t, None):
        return True
    if _SOFT_NON_TECH.search(t):
        return False
    return bool(_WEAK_TECH.search(t))

# A title too vague for the lists above ("Automation Engineer", "Graduate
# Engineer", "Ops Engineer") is settled by the job description: a software job
# names several parts of a software stack, the other trades their own tools.
# Tried on the 613 such titles the tracker had turned down by 2026-12-26: about
# 75 get in, nearly all of them software jobs.
_VAGUE_TITLE    = _words(r"engineer(?:s|ing)?", r"automation", r"integration", r"power (?:apps|platform)",
                         r"qa", r"quality assurance")
_SOFTWARE_SIGNS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bjava\b", r"\bpython\b", r"\b(?:java|type)script\b", r"\bc#|\.net\b", r"\bc\+\+",
    r"\b(?:golang|rust|ruby|php|kotlin|scala)\b",
    r"\b(?:react(?:\.?js)?(?! (?:to|quickly|fast))|angular|vue(?:\.?js)?|node\.?js|spring boot|django|flask)\b",
    r"\b(?:sql|postgres\w*|mysql|mongodb|redis|db2|nosql)\b",
    r"\b(?:git|github|gitlab|bitbucket)\b",
    r"\b(?:ci ?/ ?cd|jenkins|continuous (?:integration|delivery|deployment)|azure devops)\b",
    r"\b(?:docker|kubernetes|k8s|openshift)\b", r"\b(?:terraform|ansible|cloudformation)\b",
    r"\b(?:aws|azure(?! devops)|gcp|google cloud)\b", r"\b(?:linux|unix|bash|shell script\w*)\b",
    r"\b(?:apis?|microservices?|graphql)\b",
    r"\b(?:selenium|playwright|cypress|junit|unit test\w*|postman|appium)\b",
    r"\b(?:uipath|rpa|power automate|blue prism)\b",
    r"\b(?:software (?:engineer|develop)\w*|coding|codebase|full[- ]stack|back[- ]?end|front[- ]?end"
    r"|(?<!azure )devops|observability)\b",
    r"\b(?:pytorch|tensorflow|llms?|machine learning)\b",
)]
_OTHER_TRADE_SIGNS = _words(
    r"plc", r"scada", r"hmi", r"hvac", r"c?gmp", r"gxp", r"autocad", r"solidworks", r"revit", r"rockwell",
    r"allen[- ]bradley", r"siemens", r"delta ?v", r"commissioning", r"iq ?/ ?oq", r"mechanical",
    r"electrical", r"instrumentation", r"manufacturing", r"clean ?room", r"pharmaceutical", r"civil",
    r"structural", r"pneumatics?", r"hydraulics?", r"schematics?", r"pcb", r"rtl", r"verilog", r"vhdl",
    r"asic", r"fpga", r"wafer", r"semiconductor", r"cqv", r"capa", r"deviations?", r"qms",
    r"batch (?:records?|release)", r"iso ?(?:9001|13485|14001|17025)", r"medical devices?",
    r"laborator(?:y|ies)", r"sterile", r"haccp", r"good (?:manufacturing|distribution|laboratory|clinical) practice\w*",
    r"building management", r"bms", r"substations?", r"high voltage", r"[hml]v", r"power (?:systems|distribution)",
    r"aircraft",
)
# Other trades use some accepted titles too ("Systems Engineer" in building
# controls, "QA Analyst" in a laboratory). Next to one of these words the title
# is clear enough; without one, the description decides.
_CLEARLY_TECH = _words(
    r"software", r"sw", r"developers?", r"programmers?", r"ai", r"artificial intelligence", r"machine learning",
    r"ml", r"llm", r"data (?:engineer\w*|scien\w*|analy\w*|platform|warehouse|modell?er)", r"analytics",
    r"business intelligence", r"bi", r"business (?:systems? )?analyst", r"systems? analyst", r"cloud",
    r"dev ?ops", r"devsecops", r"sre", r"site reliability", r"network", r"security", r"cyber\w*", r"threat",
    r"penetration", r"desktop", r"help ?desk", r"service desk", r"linux", r"unix", r"windows", r"web", r"sql",
    r"database", r"java", r"python", r"salesforce", r"service ?now", r"aws", r"azure", r"gcp", r"kubernetes",
    r"platform", r"application support", r"embedded", r"firmware", r"information technology",
    r"systems? (?:dev\w*|administrator|admin)", r"forward deployed", r"compiler", r"statistic\w*",
)

def _description_signs(description: str):
    """How many different software and other-trade signs a job description has."""
    text = description or ""
    return (sum(bool(p.search(text)) for p in _SOFTWARE_SIGNS),
            len({w.lower() for w in _OTHER_TRADE_SIGNS.findall(text)}))

def is_other_trade_by_description(title: str, description: str) -> bool:
    """True if an accepted title turns out to be another trade's job."""
    if (is_software_role(title) or _CLEARLY_TECH.search(title) or _STRONG_TECH_SYMBOLS.search(title)
            or _IT_WORD.search(title) or _TS_TITLE.search(title)):
        return False
    software, other = _description_signs(description)
    return other >= 2 and other > software

def is_software_by_description(title: str, description: str) -> bool:
    """True if a vague engineering title turns out to be a software job."""
    if (not _VAGUE_TITLE.search(title or "") or _LANGUAGE_ROLE.search(title)
            or _NEVER_SOFTWARE.search(title) or re.search(r"(?i)\bsales\b", title)):
        return False
    software, other = _description_signs(description)
    return software >= 3 and software > 3 * other

def slug(text):
    text = re.sub(r"[^a-z0-9\s]", "", text.lower().strip())
    return re.sub(r"\s+", "_", text)[:40]

def job_id(company, title):
    return hashlib.md5(f"{slug(company)}_{slug(title)}".encode()).hexdigest()[:10]

def repost_id(company, title):
    """Id for a job that is back after its first row (see KnownJobs): the usual
    one plus the month, so a job can come back at most once a month."""
    return hashlib.md5(f"{slug(company)}_{slug(title)}_{datetime.now():%Y_%m}".encode()).hexdigest()[:10]

# ── Fully remote ──────────────────────────────────────────────────────────────
# Only a company registered in Ireland can apply for an employment permit, and a
# job that can be done from anywhere rarely comes with one. The boards file many
# under "Ireland" or "Dublin", so the ad's text decides. Jobs that have to be done
# from Ireland stay, and so do those with an office there.
_END    = r"(?-i:(?![a-z]))"      # of a word; LinkedIn's texts run lines together ("Remote, IrelandDuration: 6 months")
_REMOTE = re.compile(rf"(?i)\bremote{_END}(?! (?:access|assist|assistance|desktop|diagnostics|hands|infrastructure|it\b|management|monitoring|operations|sensing|services?|support|systems?))")
_IRISH  = rf"(?:ireland|dublin|cork|galway|limerick){_END}"
_IRISH_TIE = re.compile(
    rf"(?i)\bremote(?:ly)?\b[^.\n]{{0,60}}{_IRISH}|{_IRISH}[\s,:|/(–-]*(?:fully |100% )?remote\b|\b(?:anywhere in|outside(?: of)?|from) ireland{_END}"
    rf"|{_IRISH}(?:[ -]based)? (?:office|hub|site|hq|headquarters)\b|\b(?:offices?|hubs?|hq) (?:is |are )?(?:in|at) [^.\n]{{0,60}}{_IRISH}"
)
_FROM_ANYWHERE = re.compile(
    r"(?i)\bremote(?:ly)?\b(?! (?:teams?|workforce)\b)[^.\n]{0,40}\b(?:globally|worldwide|from (?:almost )?anywhere|across the globe)\b"
    r"(?![^.\n]{0,50}\b\w+ (?:calendar |working |business )?(?:days|weeks|months)\b)|\bglobally[ -]remote"      # not "for up to 60 days a year"
    r"|\bhiring remotely\b|(?:fully|100 ?%) remote\b[^.\n]{0,60}\b(?:globe|europe|european union|emea|eu)\b"
)
_FULLY_REMOTE = re.compile(     # unless there's also an office
    rf"(?i)(?<!not )(?<!not a )(?:fully|100 ?%|completely|entirely)[ -]remote{_END}|(?<!not )\bremote[- ]only\b|location: remote{_END}(?! in)|\bfully distributed company\b"
    r"|\bon a (?:full-time, )?remote basis\b|(?<!not a )\bremote (?:role|position|job)\b"
    r"|\bwork from (?:\(?almost!?\)? )?anywhere\b(?!\W{0,3}(?:polic|scheme|program|week|day|for |up to|\d))"
)
_OFFICE = re.compile(r"(?i)\bhybrid\b(?! (?:it\b|cloud|infrastructure|identity|environment|network|deployment|join|exchange|data|or on-prem))"
                     r"|\bon-?site\b|\bin[- ](?:the )?office\b|\bdays? (?:a|per|/|each) ?week\b")

def fully_remote(r):
    """True for a job that can be done from anywhere."""
    title, place, text = r["title"], r.get("location") or "", _s(r.get("description", ""))
    if r.get("company", "").lower().startswith("jobgether"):    # passes on other companies' remote jobs
        return bool(_REMOTE.search(text))
    if re.search(rf"(?i){_IRISH}", title) or _IRISH_TIE.search(text):
        return False
    return bool(_REMOTE.search(title) and "hybrid" not in title.lower()
                or _REMOTE.search(place) and not re.search(rf"(?i){_IRISH}", place)
                or _FROM_ANYWHERE.search(text) or _FULLY_REMOTE.search(text) and not _OFFICE.search(text))

# ── Safe string extractor (guards against scrapers returning dicts) ────────────
def _s(val):
    """Return val if it's a non-empty string, otherwise ''."""
    return val if isinstance(val, str) else ""

# ── Apify RAG browser (fallback for sites without dedicated actors) ────────────

# ── Cross-version helper: apify-client 1.x returns a dict from .call(),
# 2.x returns a Run object. Both expose the dataset ID; this helper grabs it.
def _dataset_id(run):
    if run is None:
        return None
    if hasattr(run, "default_dataset_id"):
        return run.default_dataset_id
    if isinstance(run, dict):
        return run.get("defaultDatasetId")
    return getattr(run, "defaultDatasetId", None)

# apify-client 1.x takes timeout_secs=int; 3.x takes run_timeout=timedelta.
# Passing the wrong name raises TypeError, which callers swallow — so pick
# whichever the installed version actually supports.
def _run_timeout_kwargs(actor_client, secs):
    params = inspect.signature(actor_client.call).parameters
    if "run_timeout" in params:
        return {"run_timeout": timedelta(seconds=secs)}
    if "timeout_secs" in params:
        return {"timeout_secs": secs}
    return {}

# Cap what one actor run may return and charge. Without a cap, a pay-per-event
# actor needs credit for its default maximum (e.g. 1000 LinkedIn jobs) before
# it will start, so runs near the end of the monthly credit were refused.
# Apify rejects caps under $0.05 ("Maximum cost per run is less than the
# allowed minimum"), which killed 83 of 97 LinkedIn searches on 2026-11-05.
MIN_CHARGE_CAP_USD = 0.05

def _charge_cap_kwargs(actor_client, max_items, max_usd):
    params = inspect.signature(actor_client.call).parameters
    kw = {}
    if "max_items" in params:
        kw["max_items"] = max_items
    if "max_total_charge_usd" in params:
        kw["max_total_charge_usd"] = Decimal(str(round(max(max_usd, MIN_CHARGE_CAP_USD), 4)))
    return kw

# Errors a retry can't fix: out of credit, bad token, actor gone.
_NO_RETRY = ("hard limit", "usage limit", "monthly usage", "credit", "insufficient",
             "not enough", "unauthorized", "authentication", "token", "not found")

def _run_field(run, *names):
    """A field of a finished run, under any of the names the apify-client
    versions use (1.x: dict keys, later: object attributes)."""
    for n in names:
        v = run.get(n) if isinstance(run, dict) else getattr(run, n, None)
        if v is not None:
            return v
    return None

# Dollars this run's searches cost, by our own count (see Budget).
SPENT = []

def _run_actor(client, actor_id, run_input, price=0, timeout_secs=None, max_items=None, max_usd=None, info=None):
    """Run an actor and return its dataset items, at `price` dollars each. A
    transient failure (network blip, Apify 5xx) gets one retry instead of losing
    that search. `info` (a dict) receives how the run ended and what it charged
    for."""
    actor = client.actor(actor_id)
    kw = {}
    if timeout_secs:
        kw.update(_run_timeout_kwargs(actor, timeout_secs))
    if max_items is not None:
        kw.update(_charge_cap_kwargs(actor, max_items, max_usd))
    run = None
    for attempt in (1, 2):
        try:
            run = actor.call(run_input=run_input, **kw)
            break
        except Exception as e:
            if attempt == 2 or any(s in str(e).lower() for s in _NO_RETRY):
                raise
            print(f"        ↻  {actor_id.split('/')[-1]}: {str(e)[:120]} (retrying in 15 s)")
            time.sleep(15)
    if run is None:
        return []
    if info is not None:
        info["status"]  = str(getattr(_run_field(run, "status"), "value", _run_field(run, "status")) or "")
        info["charged"] = dict(_run_field(run, "chargedEventCounts", "charged_event_counts") or {})
    for attempt in (1, 2, 3):
        try:
            items = list(client.dataset(_dataset_id(run)).iterate_items())
            SPENT.append(0.001 + len(items) * price + 0.0001 * (info or {}).get("charged", {}).get("job-filtered", 0))
            return items
        except Exception:
            if attempt == 3:
                raise
            time.sleep(5)

_CREDIT_WARNED = False

class ApifyTokenError(RuntimeError):
    """APIFY_TOKEN is missing or rejected: no search can work this run."""

def apify_credit_left():
    """USD left under this Apify account's monthly usage limit, or None if the
    API can't say (the run then carries on without the credit guard)."""
    if not APIFY_TOKEN:
        raise ApifyTokenError("APIFY_TOKEN is not set")
    try:
        req = urllib.request.Request("https://api.apify.com/v2/users/me/limits",
                                     headers={"Authorization": f"Bearer {APIFY_TOKEN}"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)["data"]
        return float(data["limits"]["maxMonthlyUsageUsd"]) - float(data["current"]["monthlyUsageUsd"])
    except urllib.error.HTTPError as e:
        if e.code == 401:
            # On 2026-11-07 a mistyped token made all 130 searches fail and
            # the run still "succeeded" with 0 jobs.
            raise ApifyTokenError(f"Apify rejected APIFY_TOKEN (401 Unauthorized; {token_shape(APIFY_TOKEN)}): "
                                  "update the repo secret with the full token from Apify Console > "
                                  "Settings > API & Integrations")
        return _credit_unknown(e)
    except Exception as e:
        return _credit_unknown(e)

def _credit_unknown(e):
    global _CREDIT_WARNED
    if not _CREDIT_WARNED:      # once per run, not before every search
        print(f"    ⚠  Couldn't read the Apify credit ({str(e)[:100]}); carrying on without the credit check")
        _CREDIT_WARNED = True
    return None

# LinkedIn job IDs already in jobs.json or seen earlier in this run. Sent as
# exclude_job_ids, so overlapping searches and wide catch-up windows only pay
# for new postings. From 2026-12-30 each skipped job costs $0.0001: the old 107
# separate searches skipped 5,400-18,300 a run, mostly the same jobs again and
# again, which is why related searches now share one run. The log shows what
# each run was charged for.
SEEN_LINKEDIN_IDS = set()

# The jobs LinkedIn searches found and the filters turned down lately. A daily
# run looks back over days the last ones covered too, and used to pay $0.00035
# for each of these again. The workflow keeps this file from run to run.
TURNED_DOWN_FILE = os.path.join(ROOT, ".cache", "linkedin_turned_down.json")
TURNED_DOWN_DAYS = 35

def _rules():
    """Changes with the filters (the parts of this file named here): what they
    turned down before may then get in. A rule that only turns more away, like
    the one on remote jobs, doesn't have to be among them."""
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        parts = f.read().split("\n# ── ")
    filters = [p for p in parts if p.startswith(("Experience filter", "Relevance allow-list", "Strict title-driven"))]
    return f"{hashlib.md5(''.join(filters).encode()).hexdigest()} {MAX_YEARS_EXPERIENCE:g}"

def load_turned_down():
    """LinkedIn job id → the day it was turned down."""
    try:
        with open(TURNED_DOWN_FILE) as f:
            saved = json.load(f)
        since = (datetime.now() - timedelta(days=TURNED_DOWN_DAYS)).strftime("%Y-%m-%d")
        return {i: day for i, day in saved["jobs"].items() if day >= since} if saved["rules"] == _rules() else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}

def save_turned_down(turned_down):
    os.makedirs(os.path.dirname(TURNED_DOWN_FILE), exist_ok=True)
    with open(TURNED_DOWN_FILE, "w") as f:
        json.dump({"rules": _rules(), "jobs": turned_down}, f)

_LINKEDIN_JOB_ID = re.compile(r"linkedin\.com/jobs/view/(?:[^/?#]*-)?(\d{6,})")

def linkedin_job_id(url):
    m = _LINKEDIN_JOB_ID.search(url or "")
    return m.group(1) if m else None

def _indeed_date_posted(days):
    """Indeed only accepts 1, 3, 7 or 14 days: round up, capped at 14."""
    for opt in (1, 3, 7, 14):
        if days <= opt:
            return str(opt)
    return "14"

def rag_fetch(client, url, query="software engineer ireland", timeout=120):
    try:
        run   = client.actor("apify/rag-web-browser").call(
            run_input={"startUrls": [{"url": url}], "maxResults": 1, "query": query},
        )
        items = list(client.dataset(_dataset_id(run)).iterate_items())
        if not items:
            return ""
        return items[0].get("text", "") or items[0].get("markdown", "")
    except Exception as e:
        print(f"    ⚠  RAG fetch failed: {e}")
        return ""

# ── 1. LinkedIn — worldunboxer/rapid-linkedin-scraper ────────────────────────
# Whether the scraper understands NO_SENIOR; unknown (None) until the first
# search has shown it. If it ever stops, the rest of the run searches without.
_OPERATORS_WORK = None

def search_linkedin(client, queries, max_results, credit=None, cities=None):
    """
    One run of the LinkedIn scraper for all the given searches, in all of
    Ireland or in each of the given cities; the scraper merges the repeats.
    (LinkedIn's own experience-level filter does nothing for visitors who aren't
    logged in, which is how the scraper sees the site.)
    """
    global _OPERATORS_WORK
    items, info = [], {}
    for operators in ((False,) if _OPERATORS_WORK is False else (True, False)):
        # $0.0001/job + $0.00025 for its details, $0.0001 per known job skipped,
        # plus the start fee. Apify refuses a cap above the credit that's left.
        max_usd = max_results * 0.00035 + len(SEEN_LINKEDIN_IDS) * 0.0001 + 0.02
        if credit is not None:
            max_usd = min(max_usd, credit - 0.15)
        failed = False
        try:
            items = _run_actor(
                client, "worldunboxer/rapid-linkedin-scraper",
                {
                    **({"boolean_search_strings": [q + NO_SENIOR for q in queries]} if operators
                       else {"jobs_titles": list(queries)}),
                    **({"cities": list(cities)} if cities else {"location": "Ireland"}),
                    "jobs_entries":        max_results,
                    "include_job_details": True,   # full description, used for tailoring
                    "job_post_time":       str(LOOKBACK_DAYS * 86400),
                    "exclude_job_ids":     sorted(SEEN_LINKEDIN_IDS),
                },
                price=0.00035, timeout_secs=min(LINKEDIN_TIMEOUT_SECS * len(queries), LINKEDIN_MAX_TIMEOUT_SECS),
                max_items=max_results, max_usd=max_usd, info=info,
            )
        except Exception as e:
            import traceback
            print(f"        ⚠  LinkedIn scraper failed ({', '.join(queries)}): {e}")
            traceback.print_exc()
            if any(s in str(e).lower() for s in _NO_RETRY):
                break
            failed = True
        if items and _OPERATORS_WORK is None:
            _OPERATORS_WORK = operators
        # Once NO_SENIOR is known to work, nothing back simply means nothing new.
        if items or (_OPERATORS_WORK and not failed):
            break
        if operators:
            print("        ↻  LinkedIn gave nothing back; trying again with plain titles")

    jobs = []
    for item in items:
        title   = (_s(item.get("job_title")) or _s(item.get("title")) or "").strip()
        company = (_s(item.get("company_name")) or _s(item.get("company")) or "").strip()
        loc     = (_s(item.get("job_location")) or _s(item.get("location")) or "Ireland").strip()
        url     = item.get("job_url") or item.get("url") or ""
        lid     = linkedin_job_id(url) or (str(item["job_id"]) if item.get("job_id") else None)
        if lid:
            SEEN_LINKEDIN_IDS.add(lid)
        desc    = (_s(item.get("description")) or _s(item.get("job_description")) or
                   _s(item.get("jobDescription")) or _s(item.get("snippet")) or "").strip()
        if title and company and len(title) > 3:
            jobs.append({"title": title, "company": company,
                         "location": loc, "source": "LinkedIn", "url": url,
                         "description": desc[:6000] if desc else ""})
    what = f"{len(queries)} searches in one run" + (f", in each of {len(cities)} cities" if cities else "")
    if info.get("status") not in (None, "", "SUCCEEDED"):
        print(f"        ⚠  LinkedIn run ended as {info['status']}; using what it collected")
    charged = ", ".join(f"{n} {event}" for event, n in sorted(info.get("charged", {}).items()) if n)
    print(f"        LinkedIn   → {len(jobs)} results for {what}{f'  (charged: {charged})' if charged else ''}")
    return jobs

# ── 2. Indeed IE — valig/indeed-jobs-scraper (99.8% success) ─────────────────
def search_indeed(client, query, max_results=RESULTS_PER_QUERY):
    """
    Dedicated Indeed scraper — country=ie for Ireland, last LOOKBACK_DAYS
    (Indeed caps the window at 14 days).
    """
    try:
        items = _run_actor(
            client, "valig/indeed-jobs-scraper",
            {
                "country":    "ie",
                "title":      query,
                "location":   "Ireland",
                "limit":      max_results,
                "datePosted": _indeed_date_posted(LOOKBACK_DAYS),
            },
            # $0.0001/result plus start fees
            price=0.0001, max_items=max_results, max_usd=max_results * 0.00015 + 0.01,
        )
        jobs  = []
        # Since the actor's Sep 2026 update, company/location/description are
        # nested objects (employer.name, location.city, description.text);
        # older runs returned flat strings. Accept both.
        def sub(obj, key):
            return _s(obj.get(key)) if isinstance(obj, dict) else ""
        for item in items:
            title   = (_s(item.get("title")) or _s(item.get("positionName")) or "").strip()
            company = (_s(item.get("company")) or _s(item.get("companyName")) or
                       sub(item.get("employer"), "name") or "").strip()
            loc     = (_s(item.get("location")) or sub(item.get("location"), "city") or "Ireland").strip()
            url     = item.get("url") or item.get("jobUrl") or ""
            desc    = (_s(item.get("description")) or sub(item.get("description"), "text") or
                       _s(item.get("jobDescription")) or _s(item.get("snippet")) or
                       _s(item.get("summary")) or "").strip()
            if title and company and len(title) > 3:
                jobs.append({"title": title, "company": company,
                             "location": loc, "source": "Indeed", "url": url,
                             "description": desc[:6000] if desc else ""})
        print(f"        Indeed     → {len(jobs)} results for '{query}'")
        return jobs
    except Exception as e:
        import traceback
        print(f"        ⚠  Indeed scraper failed ('{query}'): {e}")
        traceback.print_exc()
        return []

# ── 3. Glassdoor — valig/glassdoor-jobs-scraper (99.9% success) ──────────────
def search_glassdoor(client, query, max_results=RESULTS_PER_QUERY):
    """
    Dedicated Glassdoor scraper — Ireland location, last LOOKBACK_DAYS.
    """
    try:
        # Glassdoor's crawler sometimes hangs ~2 min retrying; a timed-out
        # run still returns whatever it collected.
        items = _run_actor(
            client, "valig/glassdoor-jobs-scraper",
            {
                "keywords": query,
                "location": "Ireland",
                "daysOld":  LOOKBACK_DAYS,
                "limit":    max_results,
            },
            timeout_secs=GLASSDOOR_TIMEOUT_SECS,
            # $0.0004/result plus start fees
            price=0.0004, max_items=max_results, max_usd=max_results * 0.0006 + 0.01,
        )
        jobs  = []
        for item in items:
            title   = (_s(item.get("jobTitle")) or _s(item.get("title")) or "").strip()
            _emp = item.get("employer") or item.get("company") or item.get("companyName") or ""
            _name = _emp.get("name", "") if isinstance(_emp, dict) else _emp
            company = (_s(_name) or "").strip()
            loc     = (_s(item.get("location")) or "Ireland").strip()
            url     = item.get("jobUrl") or item.get("url") or ""
            desc    = (_s(item.get("description")) or _s(item.get("jobDescription")) or
                       _s(item.get("jobDescriptionText")) or _s(item.get("snippet")) or "").strip()
            if title and company and len(title) > 3:
                jobs.append({"title": title, "company": company,
                             "location": loc, "source": "Glassdoor", "url": url,
                             "description": desc[:6000] if desc else ""})
        print(f"        Glassdoor  → {len(jobs)} results for '{query}'")
        return jobs
    except Exception as e:
        import traceback
        print(f"        ⚠  Glassdoor scraper failed ('{query}'): {e}")
        traceback.print_exc()
        return []

# ── 4. IrishJobs.ie — dedicated scraper ───────────────────────────────────────
def search_irishjobs(client, query, max_results=RESULTS_PER_QUERY):
    """
    Dedicated IrishJobs.ie scraper — Ireland's #1 local job board.
    Falls back to RAG browser if actor fails.
    """
    try:
        run = client.actor("unfenced-group/irishjobs-ie-scraper").call(
            run_input={
                "keywords":   query,
                "location":   "Dublin",
                "maxResults": max_results,
            },
        )
        items = list(client.dataset(_dataset_id(run)).iterate_items())
        jobs  = []
        for item in items:
            title   = (_s(item.get("title")) or _s(item.get("jobTitle")) or "").strip()
            company = (_s(item.get("company")) or _s(item.get("companyName")) or "").strip()
            loc     = (_s(item.get("location")) or "Ireland").strip()
            url     = item.get("url") or item.get("jobUrl") or ""
            desc    = (_s(item.get("description")) or _s(item.get("jobDescription")) or
                       _s(item.get("fullDescription")) or _s(item.get("summary")) or "").strip()
            if title and company and len(title) > 3:
                jobs.append({"title": title, "company": company,
                             "location": loc, "source": "IrishJobs", "url": url,
                             "description": desc[:6000] if desc else ""})
        print(f"        IrishJobs  → {len(jobs)} results")
        return jobs
    except Exception as e:
        import traceback
        print(f"        ⚠  IrishJobs scraper failed ('{query}'): {e} — trying RAG fallback")
        traceback.print_exc()
        return _irishjobs_rag_fallback(client, query, max_results)

def _irishjobs_rag_fallback(client, query, max_results):
    url  = f"https://www.irishjobs.ie/Jobs/{query.replace(' ', '-')}?JobCategoryId=2,3,5,11"
    # Use site: prefix so Google returns irishjobs.ie results, not indeed.com
    text = rag_fetch(client, url, query=f"site:irishjobs.ie {query}")
    return _parse_generic(text, "IrishJobs", max_results)

# ── 5. Jobs.ie — RAG browser (no dedicated actor) ────────────────────────────
def search_jobsie(client, query, max_results=RESULTS_PER_QUERY):
    terms = query.replace(" ireland", "").replace(" ", "-")
    url   = f"https://www.jobs.ie/jobs/{terms}/ireland/"
    # Use site: prefix so Google returns jobs.ie results, not indeed.com (which 403s)
    text  = rag_fetch(client, url, query=f"site:jobs.ie {query}")
    jobs  = _parse_generic(text, "Jobs.ie", max_results)
    print(f"        Jobs.ie    → {len(jobs)} results")
    return jobs

def _parse_generic(text, source_name, max_results):
    jobs, seen = [], set()
    patterns = [
        r"^([A-Z][^\n]{4,79})\n([A-Z][^\n]{2,60})\n([^\n]*(?:Ireland|Dublin|Cork|Galway|Remote)[^\n]*)",
        r"([A-Z][^\n]{4,79}?)\s+at\s+([A-Z][^\n]{2,60}?)\s*[\n·]\s*([^\n]*(?:Ireland|Dublin|Cork)[^\n]*)",
    ]
    for pattern in patterns:
        for m in re.finditer(pattern, text, re.MULTILINE):
            title   = m.group(1).strip()
            company = m.group(2).strip() if len(m.groups()) > 1 else "Unknown"
            loc     = m.group(3).strip()[:80] if len(m.groups()) > 2 else "Ireland"
            key     = f"{title.lower()[:60]}_{company.lower()[:40]}"
            if key not in seen and 5 < len(title) < 90 and len(company) > 1:
                seen.add(key)
                jobs.append({"title": title, "company": company, "location": loc,
                             "source": source_name, "url": ""})
            if len(jobs) >= max_results:
                return jobs
    return jobs

# ── Helpers ───────────────────────────────────────────────────────────────────
def load_existing_jobs():
    if os.path.exists(JOBS_FILE):
        with open(JOBS_FILE) as f:
            return json.load(f)
    return []

def save_jobs(jobs):
    os.makedirs(os.path.dirname(JOBS_FILE), exist_ok=True)
    with open(JOBS_FILE, "w") as f:
        json.dump(jobs, f, indent=2)

# ── Strict title-driven category classifier ─────────────────────────────────
# The search-query bucket that surfaced a job is a WEAK signal — a
# "junior python developer" search returns plenty of generic "Software
# Engineer" titles that aren't actually Python. So before we trust the
# search-bucket category, run the title through a strict title-based
# classifier and let it override when it has a strong signal.
#
# Order matters: most specific rules first; first match wins.
_STRICT_CATEGORY_RULES = [
    (re.compile(r"(?i)\b(machine learning|\bml\b engineer|\bai\b engineer|deep learning|\bnlp\b|computer vision|\bllm\b|gen[- ]?ai|generative ai|ai agents|mlops|ai/ml|ai engineer|ai (?:agentic|research) engineer|artificial intelligence (?:engineer|developer|scientist)|ml ops|ai software)\b"), "AI / ML"),
    (re.compile(r"(?i)\bdata scientists?\b|\b(bio)?statistician\b|statistical programmer|\bdata science\b"), "Data Scientist"),
    (re.compile(r"(?i)\b(data analyst|bi analyst|business intelligence|reporting analyst|analytics analyst|data analytics|business analyst|product analyst)\b"), "Data Analyst"),
    (re.compile(r"(?i)\b(data engineer(ing)?|etl (developer|engineer)|analytics engineer|big data (engineer|developer)|data platform engineer|data warehouse (engineer|developer)|databricks (engineer|developer)|(pl/?)?sql developer|database developer|data modell?er|snowflake (developer|engineer))\b"), "Data Engineer"),
    (re.compile(r"(?i)\b(helpdesk|help desk|service desk|desktop support|ict support|technical support|it support|l1 support|l2 support|level 1 support|level 2 support|systems? admin|system administrator|data ?cent(er|re)|information technology|it technician|desktop (technician|engineer|analyst)|end[- ]user|deskside|network (engineer|administrator|technician|support)|deployment engineer)\b"), "IT Support"),
    (re.compile(r"(?i)\b(devops|\bsre\b|site reliability|cloud engineer|platform engineer|aws engineer|azure engineer|kubernetes|infrastructure engineer|terraform|application support|production support|reliability engineer|cloud operations|cloud platform|cloud architect|cloud developer|cloud security|cybersecurity|cyber security|security engineer|qa engineer|test automation|support engineer|support analyst|escalations? engineer|technical services engineer|disaster recovery|testers?|test (analyst|engineer)|qa (analyst|tester)|quality assurance (engineer|analyst|tester|automation|test\w*)|sdet)\b"), "Production Support"),
    # Language before stack: "Full Stack Java Developer" is a Java role and
    # "Python Backend Engineer" a Python one; a plain "Backend Engineer" stays
    # under Java / Backend.
    (re.compile(r"(?i)\b(java\b|spring boot|jvm|scala (engineer|developer)|kotlin (engineer|developer))\b"), "Java / Backend"),
    (re.compile(r"(?i)\b(python|django|flask|fastapi|pyspark|airflow developer)\b"), "Python"),
    (re.compile(r"(?i)\b(backend (engineer|developer|software)|back[- ]end (engineer|developer))\b"), "Java / Backend"),
    (re.compile(r"(?i)\b(react|vue|angular|frontend|front[- ]end|\bui\b engineer|\bui\b developer|full[- ]?stack|fullstack|mobile (engineer|developer)|\bios\b engineer|android (engineer|developer)|flutter|web developer|wordpress)\b"), "Full Stack"),
    (re.compile(r"(?i)\b(software engineer|software engineering|software developer|software development|sr software|associate software|junior software|graduate software|software internship|sde|forward deployed|salesforce|servicenow)\b"), "Full Stack"),
]

_TS_TITLE = re.compile(
    r"(?i)\b(trust\s*(&|and)\s*(safety|risk)|content (moderat\w*|review\w*|polic\w*|safety|integrity)"
    r"|moderator|policy enforcement|community (operations|standards|integrity|safety)"
    r"|online safety|user safety|integrity (analyst|specialist|operations|associate)"
    r"|abuse (analyst|investigat\w*|specialist)|safety (analyst|specialist|associate|agent)"
    r"|(video|child|platform|ads?|brand|marketplace) safety|fraud (investigat\w*|analyst|specialist|agent|associate))\b"
)
# SWE roles on T&S teams ("Trust & Safety Software Engineer") stay in their
# engineering domain.
_ENGINEERING_TITLE = re.compile(r"(?i)\b(engineer|developer|scientist|programmer|architect)\b")

def is_ts_search_noise(title: str, bucket: str) -> bool:
    """T&S searches also surface unrelated engineering roles. If no title rule
    claims one, it would inherit the T&S bucket — and get the T&S resume
    format. Drop it; the engineering searches find genuine ones."""
    return (bucket == "Trust & Safety"
            and strict_category(title, fallback=None) is None
            and bool(_ENGINEERING_TITLE.search(title or "")))

def strict_category(title: str, fallback: str) -> str:
    """Return the strict title-driven category, or fallback if no rule matches."""
    if _TS_TITLE.search(title or "") and not _ENGINEERING_TITLE.search(title or ""):
        return "Trust & Safety"
    for pat, cat in _STRICT_CATEGORY_RULES:
        if pat.search(title or ""):
            return cat
    # Java/Python searches also return plenty of generic titles ("Graduate
    # Programme", "Analyst"); without a language signal they're general
    # software roles, not Java or Python ones.
    if fallback in ("Java / Backend", "Python"):
        return "Full Stack"
    return fallback

def make_entry(r, category, next_num, again=False):
    title   = r["title"]
    company = r["company"]
    # Override the search-bucket category with strict title classification.
    # Falls back to the search-bucket category only when no rule matches.
    category = strict_category(title, fallback=category)
    source  = r.get("source", "LinkedIn")
    loc     = r.get("location", "Ireland")
    url     = r.get("url", "")
    if not url:
        if "Indeed" in source:
            url = f"https://ie.indeed.com/jobs?q={title.replace(' ', '+')}&l=Ireland"
        elif "Glassdoor" in source:
            url = f"https://www.glassdoor.com/Jobs/Ireland-{title.replace(' ', '-')}-SRCH_IL.0,7_IN97_KO8,{8+len(title)}.htm"
        elif "IrishJobs" in source:
            url = f"https://www.irishjobs.ie/Jobs/{title.replace(' ', '-')}"
        elif "Jobs.ie" in source:
            url = f"https://www.jobs.ie/jobs/{title.replace(' ', '-')}/ireland/"
        else:
            url = f"https://www.linkedin.com/jobs/search/?keywords={title.replace(' ', '%20')}&location=Ireland"
    entry = {
        "id":        repost_id(company, title) if again else job_id(company, title),
        "num":       next_num,
        "category":  category,
        "company":   company,
        "title":     title,
        "location":  loc,
        "source":    source,
        "posted":    (datetime.strptime(r["published"], "%Y-%m-%d") if r.get("published") else datetime.now()).strftime("%b %Y")
                     + ("" if not again else " (still open)" if source == company_sites.SOURCE else " (re-posted)"),
        "apply_url": url,
        # A job that is back gets its own resume, written for the new posting.
        "resume":    f"hari_{slug(company)}_{slug(title)}"
                     f"{datetime.now().strftime('_%Y_%m') if again else ''}.pdf",
        "status":    "Not Applied",
        "added":     datetime.now().strftime("%Y-%m-%d"),
    }
    # Capture job description if the scraper returned one
    desc = _s(r.get("description", "")).strip()
    if desc:
        entry["description"] = desc[:8000]
    return entry

def rejection_reason(r, category):
    """Why a scraped job stays out of the tracker, or None to keep it."""
    title = r.get("title", "")
    if not is_company_allowed(r.get("company", "")):
        return "blocked company"
    if not is_experience_appropriate(title):
        return "senior title" if SENIOR_TITLE_KEYWORDS.search(title) else "manager or consultant title"
    desc = _s(r.get("description", ""))
    if is_swe_title(title) and is_relevant_title(title):
        if is_other_trade_by_description(title, desc):
            return "off-target role"
    elif not is_software_by_description(title, desc):
        return "off-target role"
    if is_ts_search_noise(title, category):
        return "T&S search noise"
    if exceeds_max_experience(desc):
        return f"JD asks for >{MAX_YEARS_EXPERIENCE:g} yrs"
    return None

# For a job that no search group found: these words mean operations work, any
# other tech title that strict_category() doesn't know is taken for development.
_OPERATIONS_TITLE = _words(
    r"support", r"operations", r"network\w*", r"security", r"cyber\w*", r"threat", r"soc", r"incident", r"detection", r"cloud",
    r"infrastructure", r"systems?", r"linux", r"platform", r"reliability", r"365", r"administrator", r"data ?cent(?:er|re)",
    r"deployment", r"vulnerability", r"penetration", r"finops", r"ci", r"noc", r"iam", r"identity", r"middleware",
    r"observability", r"escalations?", r"euc", r"end user computing", r"(?:level|l) ?[1-3]",
)
_BUILDS_SOFTWARE = _words(r"software", r"embedded", r"firmware", r"develop\w*")

def category_by_title(title):
    operations = _OPERATIONS_TITLE.search(title) and not _BUILDS_SOFTWARE.search(title)
    return strict_category(title, "Production Support" if operations else "Full Stack")

def worth_opening(r):
    """False if a job's title alone already rules it out."""
    title = r["title"]
    return (is_company_allowed(r["company"]) and is_experience_appropriate(title)
            and (is_swe_title(title) and is_relevant_title(title) or bool(_VAGUE_TITLE.search(title))))

# ── Jobs the tracker already holds ─────────────────────────────────────────────
# A company's own site and LinkedIn often name the same job differently: "Toast,
# Inc." and "Toast", "Software Engineer - Dublin" and "Software Engineer".
_COMPANY_EXTRAS = set("the inc incorporated ltd limited plc llc llp lp corp corporation company co gmbh ag sa se bv nv dac uc ab"
                      " group holdings ireland irl uk emea europe international global careers jobs".split())
_TITLE_EXTRAS   = re.compile(r"(?i)\b(?:dublin|cork|galway|limerick|waterford|ireland|irl|remote|hybrid|on-?site|[mfwd]/[mfwd]/[mfwdx]"
                             r"|visas? support(?:ed)?|(?:jr|r|req)[-_ ]?\d{4,})\b")

def same_job(company, title):
    """What a job is called without such extras. Two jobs with the same name here
    are one if either of them comes from the company's own site."""
    c = re.sub(r"\(.*?\)|,? formerly .*|\|.*", " ", company.lower()).replace("amazon web services", "amazon")
    c = "".join(w for w in re.findall(r"[a-z0-9]+", c) if w not in _COMPANY_EXTRAS) or slug(company)
    return c, "".join(re.findall(r"[a-z0-9+#]+", _TITLE_EXTRAS.sub(" ", title.lower().replace("&", " and "))))

class KnownJobs:
    """The jobs the tracker already holds, and which of them may come back.

    A job is recognised by company + title. On its own that blocks every later
    opening with the same title for good: one "Software Engineer" at Cisco from
    May kept out all of Cisco's later ones. On 2026-12-26, 17 of the 61 suitable
    software jobs on LinkedIn's first pages were missing from the dashboard only
    because of a row that was off the list or long since applied to. So a
    software job that a search finds again comes back as a new row if every
    earlier row for it is done with:
      - off the list (taken off in a clean-up, or marked No Longer Available and
        cleared) or still marked No Longer Available, for REPOST_AFTER_DAYS
      - Applied or Rejected, for REAPPLY_AFTER_DAYS
    Any other job on the list stays the only one of its kind. If the dashboard's
    statuses can't be read, nothing comes back.

    On its company's own site a job is certain to be open still, so any kind of
    job comes back from there. But sites show an opening until it's filled: one
    he applied to only comes back if it was published after that.
    """
    def __init__(self, existing, live_rows):
        days_ago  = lambda n: (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")
        self.gone_before    = days_ago(REPOST_AFTER_DAYS)
        self.applied_before = days_ago(REAPPLY_AFTER_DAYS)
        self.live = None if live_rows is None else {j["id"]: j for j in live_rows}
        self.ids  = set()
        self.rows = collections.defaultdict(list)      # company + title → rows
        self.same = collections.defaultdict(list)      # the same, by same_job()
        for j in existing:
            self.add(j)
        for j in live_rows or []:       # added on the dashboard, never in git
            if j["id"] not in self.ids:
                self.add(j)

    def add(self, j):
        self.ids.add(j["id"])
        for key in {j["id"], job_id(j.get("company") or "", j.get("title") or "")}:
            self.rows[key].append(j)
        self.same[same_job(j.get("company") or "", j.get("title") or "")].append(j)

    def _done_with(self, j, published=None):
        """True if this row no longer stands in the way of a new posting (one from
        a company's own site if there is a `published`, its date or '')."""
        if self.live is None:
            return False
        row    = self.live.get(j["id"]) or {}       # {}: off the list
        status = row.get("status")
        # Statuses are only ever changed on the dashboard, which dates them.
        since  = max(j.get("added") or "9999", (row.get("updated_at") or "")[:10])
        if status in ("Applied", "Rejected"):
            return since <= self.applied_before and (published is None or published > since)
        return status in (None, "No Longer Available") and since <= self.gone_before

    def check(self, r, category):
        """'new', 'again' (seen before, but may come back) or 'known'."""
        company, title = r["company"], r["title"]
        own  = r.get("source") == company_sites.SOURCE
        rows = (self.rows.get(job_id(company, title)) or []) + [
            j for j in self.same.get(same_job(company, title)) or [] if own or j.get("source") == company_sites.SOURCE]
        if not rows:
            return "new"
        if ((own or category in SOFTWARE_CATEGORIES) and repost_id(company, title) not in self.ids
                and all(self._done_with(j, r["published"] if own else None) for j in rows)):
            return "again"
        return "known"

    def linkedin_ids_to_skip(self):
        """LinkedIn postings there's no point in fetching again: all of them,
        except software jobs that may come back. (LinkedIn keeps a posting's id
        when the company re-posts it, and shows it as recent only then.) A
        posting he applied to is always skipped: a new opening has a new id."""
        skip = set()
        for rows in self.rows.values():
            for j in rows:
                lid = linkedin_job_id(j.get("apply_url"))
                if lid and lid not in skip and not (
                        self._done_with(j)
                        and (self.live.get(j["id"]) or {}).get("status") not in ("Applied", "Rejected")
                        and strict_category(j["title"], j.get("category")) in SOFTWARE_CATEGORIES
                        and rejection_reason(j, j.get("category")) is None):
                    skip.add(lid)
        return skip

class Budget:
    """Time and Apify credit for one run. Every search asks ok() first; after
    the first no, all remaining searches are skipped."""
    def __init__(self):
        self.started = time.time()
        self.credit  = None
        self.first   = None        # the credit before the first search
        self.stop    = None        # why searching stopped, once it has

    def ok(self):
        if self.stop:
            return False
        if time.time() - self.started > SEARCH_BUDGET_MINUTES * 60:
            self.stop = f"Search time budget ({SEARCH_BUDGET_MINUTES} min) used up"
            return False
        # Stop cleanly before the monthly limit is hit, instead of every
        # remaining search failing. Searches run in priority order.
        try:
            self.credit = apify_credit_left()
        except ApifyTokenError as e:      # token revoked mid-run
            self.stop = str(e)
            return False
        if self.credit is not None:
            # Apify counts a search only some minutes after it: on 2026-12-26 a
            # run told to keep $1.40 went on to $1.05. So count along.
            spent = sum(SPENT)
            if self.first is None:
                self.first = self.credit + spent
            self.credit = min(self.credit, self.first - spent)
        if self.credit is not None and self.credit < CREDIT_RESERVE_USD:
            self.stop = f"Apify credit is down to ${self.credit:.2f} (keeping ${CREDIT_RESERVE_USD:.2f})"
            return False
        return True

def search_board(board, client, group, budget, tried):
    """All of a group's searches on one board, one after another. Notes each
    search in `tried` and on the jobs it found, for the summary in the log."""
    found = []
    def run(name, search):
        if budget.ok():
            try:
                jobs = search()
            except Exception as e:         # keep what the other searches found
                print(f"        ⚠  {board} search '{name}' stopped on an error: {e}")
                return
            for j in jobs:
                j["search"] = f"{board}: {name}"
            tried.append(f"{board}: {name}")
            found.extend(jobs)

    if board == "linkedin":
        most = group["linkedin_max"]
        searches = [(group["label"], group["linkedin"], None)]
        if group.get("linkedin_by_city") and LOOKBACK_DAYS >= CATCH_UP_DAYS:
            searches.append((f"{group['label']}, city by city", group["linkedin_by_city"], CITIES))
        for name, queries, cities in searches:
            for _ in range(LINKEDIN_PASSES if group.get("linkedin_all") else 1):
                before = len(SEEN_LINKEDIN_IDS)
                run(name, lambda: search_linkedin(client, queries, most, budget.credit, cities))
                if len(SEEN_LINKEDIN_IDS) - before < most:      # not full: that was all
                    break
    else:
        search = {"indeed": search_indeed, "glassdoor": search_glassdoor}[board]
        for q in group[board]:
            run(q, lambda: search(client, q, group.get(f"{board}_max", RESULTS_PER_QUERY)))
    return found

# Dropped titles with one of these are listed at the end of the log, so the
# filters can be tuned on what they really dropped.
_ENGINEERING_WORD = re.compile(r"(?i)\b(?:software|sw|developer|engineer|programmer|sde|full[- ]?stack)\b")

# ── Main ───────────────────────────────────────────────────────────────────────
def main():
    print(f"🔍  Multi-platform job search — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"    Sources: {', '.join(sorted(SOURCES))} (Glassdoor: SWE searches only)")
    client       = ApifyClient(APIFY_TOKEN)
    # One client per board: each board's searches run one at a time in its own
    # worker thread, so no client is shared between threads.
    board_client = {b: ApifyClient(APIFY_TOKEN) for b in ("linkedin", "indeed", "glassdoor")}
    pool         = ThreadPoolExecutor(max_workers=3)
    existing     = load_existing_jobs()
    import live_jobs
    known        = KnownJobs(existing, live_jobs.fetch_live_jobs(required=False))
    print(f"    Keeping tech roles that ask for at most {MAX_YEARS_EXPERIENCE:g} years of experience")
    new_jobs     = []
    next_num     = max((j.get("num", 0) for j in existing), default=0) + 1
    dropped      = collections.Counter()
    left_out     = collections.defaultdict(set)     # reason → engineering titles
    tried        = []                               # searches made ...
    added_by     = collections.Counter()            # ... and jobs each one added
    linkedin     = collections.Counter()            # what became of LinkedIn's results
    turned_down  = load_turned_down()

    def take(r, category):
        """Add one scraped job to the tracker, unless it's filtered out."""
        nonlocal next_num
        state  = known.check(r, strict_category(r["title"], category))
        reason = ("already in tracker" if state == "known" else rejection_reason(r, category)
                  or ("fully remote" if fully_remote(r) else None))
        if r.get("source") == "LinkedIn":
            linkedin[reason or "added"] += 1
            if reason and linkedin_job_id(r["url"]):
                turned_down[linkedin_job_id(r["url"])] = datetime.now().strftime("%Y-%m-%d")
        if reason:
            dropped[reason] += 1
            if (reason.startswith(("off-target", "JD asks", "fully remote")) and _ENGINEERING_WORD.search(r["title"])
                    or reason.startswith("manager or") and is_relevant_title(r["title"])):
                left_out[reason].add(f"{r['title']} @ {r['company']}")
            return
        entry = make_entry(r, category, next_num, again=(state == "again"))
        new_jobs.append(entry)
        known.add(entry)
        added_by[r.get("search", r.get("source", "?"))] += 1
        next_num += 1
        print(f"        ✓  [{r.get('source','?')}] {r['title']} @ {r['company']}"
              f"{'  (posted again)' if state == 'again' else ''}")

    # Free, and first: they don't depend on Apify's token or credit.
    if "companies" in SOURCES:
        print("\n  📂  Companies' own career sites")
        try:
            for r in company_sites.search(lambda r: worth_opening(r) and known.check(r, category_by_title(r["title"])) != "known"):
                take(r, category_by_title(r["title"]))
        except Exception as e:
            print(f"        ⚠  Company sites stopped on an error: {type(e).__name__}: {e}")
        save_jobs(existing + new_jobs)

    boards = [b for b in ("linkedin", "indeed", "glassdoor") if b in SOURCES]
    if boards:
        credit = apify_credit_left()    # raises ApifyTokenError for a bad token
        SEEN_LINKEDIN_IDS.update(known.linkedin_ids_to_skip(), turned_down)
        print(f"\n    Lookback: {LOOKBACK_DAYS} days  |  LinkedIn jobs skipped: {len(SEEN_LINKEDIN_IDS)}, "
              f"{len(turned_down)} of them turned down lately")
        if credit is not None:
            print(f"    Apify credit left this month: ${credit:.2f}")
    budget = Budget()
    groups = SEARCH_GROUPS if boards else []
    if groups and ONLY_SEARCHES:
        groups = [{"label": "Only the searches asked for", "category": None,
                   "linkedin": ONLY_SEARCHES, "linkedin_max": 1000, "linkedin_all": True}]
    for group in groups:
        print(f"\n  📂  {group['label']}")
        # The boards are searched at the same time (≈3.2 GB of Apify memory
        # together, well inside the plan's limit), so a group takes as long as
        # its slowest board instead of all three added up.
        futures = {b: pool.submit(search_board, b, board_client[b], group, budget, tried)
                   for b in boards if group.get(b)}
        results = [r for f in futures.values() for r in f.result()]

        # IrishJobs and Jobs.ie are disabled: the IrishJobs actor ignores
        # the "keywords" input (returns the same 15 generic Dublin jobs
        # for every query) and is now 403-blocked, burning residential-
        # proxy credit on retries; Jobs.ie 403s every request. Together
        # they cost ~1.5 min per query for zero usable results.

        for r in results:
            take(r, group["category"] or category_by_title(r["title"]))
        # Save after every group, so a crash later on keeps what was found.
        save_jobs(existing + new_jobs)
        save_turned_down(turned_down)
        if budget.stop:
            print(f"\n  ⏹  {budget.stop}: skipping the remaining searches (jobs found so far are kept)")
            break
    pool.shutdown(wait=True)

    all_jobs = existing + new_jobs
    save_jobs(all_jobs)
    software = sum(j["category"] in SOFTWARE_CATEGORIES for j in new_jobs)
    again    = sum(j["posted"].endswith(")") for j in new_jobs)
    print(f"\n✅  Total jobs: {len(all_jobs)}  |  New today: {len(new_jobs)}"
          f"  ({software} software, support or data engineering; {again} posted again)")
    if dropped:
        print("    Filtered out: " + ", ".join(f"{n} {why}" for why, n in dropped.most_common()))
    if linkedin:
        print(f"    LinkedIn alone: {sum(linkedin.values())} results: "
              + ", ".join(f"{n} {why}" for why, n in linkedin.most_common()))
    print("    Jobs added per search: " + (", ".join(f"{n} {s}" for s, n in added_by.most_common()) or "none"))
    print("    Searches that added none: " + (", ".join(s for s in dict.fromkeys(tried) if s not in added_by) or "none"))
    for why, titles in left_out.items():
        print(f"    Tech titles left out, {why} ({len(titles)}):")
        titles = sorted(titles)[:1200]
        for i in range(0, len(titles), 40):
            print("        " + " ; ".join(titles[i:i + 40]))
    try:
        credit = apify_credit_left() if boards else None
    except ApifyTokenError:       # revoked mid-run: the jobs found still count
        credit = None
    if credit is not None:
        print(f"    Apify credit left: ${credit:.2f}")
    return new_jobs

if __name__ == "__main__":
    main()
