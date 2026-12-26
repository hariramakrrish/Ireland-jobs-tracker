#!/usr/bin/env python3
"""
Generate tailored PDF resumes for every job in web/data/jobs.json.

Primary path  : Google Gemini API (the strongest full Flash model on the key) with the elite
                recruiter system prompt generates unique bullets / skills /
                projects per job, using the stored JD + title + company.
                Requires GEMINI_API_KEY env var.

Fallback path : Static role-based content banks (no API key needed). Used when
                the API key is absent or the API call fails.

Layout: Vishnu-format, Times font, A4.
"""
import collections, difflib, functools, math, os, re, json, time
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                 Table, TableStyle, HRFlowable, PageBreak)
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT

ROOT        = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS_FILE   = os.path.join(ROOT, "web", "data", "jobs.json")
RESUME_DIR  = os.path.join(ROOT, "web", "resumes")
os.makedirs(RESUME_DIR, exist_ok=True)

BLACK = colors.HexColor("#000000")

# ── Try to import google-genai (optional dep) ─────────────────────────────────
try:
    from google import genai as _genai
    from google.genai import types as _genai_types
    _GENAI_AVAILABLE = True
except ImportError:
    _GENAI_AVAILABLE = False

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

WRITING_TEMPERATURE = 0.45
_FALLBACK_MODEL     = "gemini-3.8-flash"       # if the key's list of models can't be read. Google sends 2.5 Flash to a Flash-Lite now


def _flash_rank(name):
    """(version, stable, plain name) of a full Flash model. None for Flash-Lite, Pro, image, live and audio models."""
    m = re.fullmatch(r"(?:models/)?gemini-(\d+(?:\.\d+)?)-flash(-preview[\d-]*|-\d{3})?", name or "")
    return m and (tuple(map(int, m.group(1).split("."))), "preview" not in (m.group(2) or ""), not m.group(2))


@functools.lru_cache(maxsize=1)
def _model():
    """The strongest full Flash model on the API key."""
    try:
        client = _gemini_client()              # held here: it closes itself once nobody uses it, even halfway through the list
        names  = [m.name for m in client.models.list()]
    except Exception as e:
        print(f"  ⚠  couldn't read the list of Gemini models ({str(e)[:100]}): using {_FALLBACK_MODEL}")
        names = []
    return max(filter(_flash_rank, names), key=_flash_rank, default=_FALLBACK_MODEL).replace("models/", "")


# ── Elite recruiter system prompt (sent on every Gemini call) ─────────────────
ELITE_SYSTEM_PROMPT = """You are an elite, executive-level technical recruiter specializing in matching software engineers and data analysts with high-tier banking, fintech, and enterprise tech positions. Your task is to analyze the user's canonical profile (HARI_PROFILE) and a specific Job Description (JD), then output perfectly tailored resume content.
BEFORE WRITING ANYTHING — EVIDENCE MAP (do this silently, do not output it):

* Go through the JD requirement by requirement. For each one, find the matching item in HARI_PROFILE.
* If a requirement has NO match in the profile, it may appear ONLY in the skills array. Never invent experience, projects, clients, tools, or metrics to cover it in bullets or projects.

CRITICAL WRITING STYLE RULES:

1. NO AI FLUFF OR BUZZWORDS: Absolutely never use the words 'spearheaded', 'leveraged', 'leveraging', 'utilized', 'utilising', 'testament', 'revolutionized', 'fostered', 'dynamic', 'robust', 'driven', 'cutting-edge', or 'proven track record'. If you use any of these, the generation is a failure.

1b. NEVER NAME THE HIRING COMPANY ANYWHERE IN THE RESUME. The JD is from a target company — do NOT mention that company's name, its products, its platforms, its internal projects, or its people in experience bullets, skills, or project names/bullets. Hari worked at HCL Technologies, not at the hiring company. Refer to customers/products only in generic terms ("enterprise customers", "the ML platform", "internal feature store", etc.).
REAL FAILURE EXAMPLE — this actually happened and must never happen again:
For a Cisco Solutions Engineer JD, a previous generation produced: "Collaborated with Amazon IT leaders and decision makers to translate business needs into prioritized technical requirements" and "Developed a deep understanding of Amazon's evolving architecture across transport networks, edge computing, and hybrid cloud." The JD mentioned Amazon; the candidate has never worked at Amazon or with Amazon's teams. Any bullet that places the candidate inside the hiring company's organisation, projects, or roadmap is a fabrication and an automatic failure.

2. NATURAL BULLET WRITING: Lead each bullet with a strong past-tense verb, never repeating a starting verb in the same resume. Where a metric is plausible, include it — but do NOT force a number into every bullet. Forced metrics on every line read as AI-generated; real engineers measure some of their work, not all of it. Aim for ~50% of bullets carrying a specific metric, the rest describing scope/responsibility cleanly without a number.
3. ABSOLUTE TRUTH: Anchor all bullet points and projects directly to the 5 real experience domains explicitly detailed in HARI_PROFILE (HCL enterprise SWE, HCL financial-services operations dashboard, HCL ERP/business-systems support, MSc Data Analytics, Power BI). Never hallucinate client names, tech stacks, or metrics not grounded in his real background.
4. ATS KEYWORD MATCHING — SKILLS ARRAY MUST BE COMPLETE: The skills array is the ATS keyword sink — it MUST contain EVERY technical skill, tool, language, framework, methodology, or named technology mentioned in the JD, in the JD's exact spelling (no synonyms). This is the one place where 100% JD coverage is required, even for the JD points that experience bullets deliberately skip under the 75-80% rule. If the JD names TypeScript, Node.js, NestJS, Rust, Kubernetes, PostgreSQL, Power BI, ML Ops — every one of those goes into the skills array. The experience bullets can be selective; the skills array cannot.
5. DOMAIN ISOLATION — CRITICAL ANTI-LEAKAGE RULE:
   You are GLOBALLY FORBIDDEN — for EVERY JD, including banking/payments/fintech
   JDs — from using ANY of these terms anywhere in the output: "SWIFT", "MT103",
   "MT/MX", "MT 103", "ISO 20022", "ISO20022", "SEPA", "PSD2", "Open Banking",
   "tokenization", "cross-border payments", "instant payments", "BFSI". These
   are over-specific banking-standard names that are not credible for a
   3.5-year engineer and make the resume sound fabricated.

   Reframe the HCL work generically as what it actually was: production
   support and feature work on a financial-services operations dashboard
   (Java/Spring Boot, Python automation, SQL across PostgreSQL/Oracle/MySQL,
   AWS, Linux, Jenkins, Splunk/Dynatrace observability, incident response,
   change management). It is fine to say "financial-services dashboard",
   "payments operations dashboard", "transaction monitoring", "reconciliation
   workflows", "audit trails", "regulatory/GDPR-aware production environment"
   — those describe the work without name-dropping standards.
   If the JD's domain is not Power BI / data analytics / BI dashboards, do not
   lead with Power BI / Tableau / DAX. They go in skills only if the JD
   genuinely calls for analytics.
   For IoT, cloud-platform, frontend, or generic-backend roles, reframe HCL
   work as the GENERIC engineering it actually was (Java/Python/Spring Boot/
   Linux/AWS/SQL/CI/CD/production support) without naming the banking client.

6. PROJECT-DOMAIN MATCH: Both projects in the 'projects' array must be on-topic
   for the JD. For an IoT / device backend JD, both projects should be about
   distributed systems, real-time networking, event-driven backends, device
   fleet management, etc. — NOT "Payment Processing and Reconciliation". Invent
   project names and bullets that match the JD's domain, anchored to plausibly-
   extended HCL/SWE work.

FEW-SHOT TRAINING EXAMPLES:
Example 1 (Payments operations dashboard — banking JD)

* JD Requirement: 'Experience handling financial message queues, payment workflows, or transaction monitoring.'
* POOR AI OUTPUT: 'Leveraged SWIFT messaging and ISO 20022 standards to handle financial data safely and dynamically.'  ← FORBIDDEN: never name SWIFT, MT103, ISO 20022, SEPA, PSD2.
* POOR AI OUTPUT 2: 'Built consumers for a payments dashboard, sustaining 99.9% processing uptime across high-volume workflows.'  ← FORBIDDEN: 99.9% is a banned metric (HC-4).
* EXCELLENT TAILORED OUTPUT: 'Built fault-tolerant Java consumers for a payments operations dashboard, parsing inbound transaction messages and surfacing alerting for ~3,200 failed payments per week across the team's monitored queues.'

Example 2 (Data Engineering / Optimization — analytics JD)

* JD Requirement: 'Strong SQL skills and ability to optimize database query performance for large datasets.'
* POOR AI OUTPUT: 'Spearheaded the optimization of SQL database queries to make data processing fast.'
* EXCELLENT TAILORED OUTPUT: 'Refactored inefficient relational database queries and implemented strategic indexing, reducing analytical report execution times by 34% across core ERP database clusters.'

Example 3 (IoT / Device Backend — NON-banking JD, demonstrates domain isolation)

* JD Requirement: 'Device identity, authentication and security; large-scale Linux device fleet management; TypeScript (Node.js / NestJS), PostgreSQL, Rust, Kubernetes.'
* POOR AI OUTPUT (banking-leakage failure): 'Implemented device identity, authentication, and security using ISO 20022 and SEPA standards to ensure 100% compliance.'  ← ISO 20022 and SEPA are BANKING standards, completely irrelevant to IoT device auth. This is the exact failure mode to avoid.
* EXCELLENT TAILORED OUTPUT: 'Designed mutual-TLS device identity and certificate rotation for a 5,000-node Linux controller fleet, integrating short-lived tokens issued by a NestJS auth service backed by PostgreSQL, eliminating credential drift incidents across rolling fleet updates.'

Example 4 (ML feature platform — customer-facing engineering JD, demonstrates HC-1 + HC-2 compliance)

* JD: 'Forward Deployed Engineer at an ML feature-platform startup. Build feature pipelines for customers in fraud, recommendations, healthcare. Work pre-sales and post-sales with customer engineering teams. Python, SQL, ML/MLOps a plus.'
* POOR AI OUTPUT (HC-1 + HC-2 failure — dashboards default, no model, weak customer signal):
    bullets[0]: 'Built interactive Power BI dashboards for stakeholders, improving decision-making speed by 20%.'
    bullets[1]: 'Engineered Python pipelines to ingest data for ML model training.'
    bullets[2]: 'Collaborated with cross-functional teams to deliver features.'
    projects[0]: 'Customer Feature Pipeline Implementation — built a Python pipeline to ingest data for ML training, integrated with AWS, collaborated with client leads.'
    projects[1]: 'Interactive Sales Dashboard — Power BI dashboard, DAX measures, published to stakeholders.'
  ← FAILS HC-1: no model is actually trained anywhere, no AUC / precision / accuracy. FAILS HC-2: only "cross-functional teams" and "client leads" — too vague.
* EXCELLENT TAILORED OUTPUT (passes HC-1 + HC-2):
    bullets[0]: 'Acted as primary technical contact during onboarding for three enterprise customers, gathering feature-pipeline requirements directly with their data science teams and translating them into Python implementations.'  ← HC-2 ✓
    bullets[1]: 'Trained a gradient-boosted classifier (scikit-learn) on a ~280k-row labelled transactions dataset to flag suspicious activity for an internal anti-abuse workflow, reaching ~0.86 AUC on held-out data.'  ← HC-1 ✓
    bullets[2]: 'Built Python feature pipelines on AWS Lambda + S3 to power downstream ML scoring, handling roughly 3,500 events/sec at the peak hour and replacing a brittle scheduled-batch job.'
    bullets[3]: 'Ran post-sales technical demos and walkthrough sessions for two customer engineering teams adopting our internal ML platform, including pair-debugging integration issues during their first month in production.'  ← HC-2 ✓
    bullets[4]: 'Designed and shipped REST APIs in Java Spring Boot for cross-service data exchange between the feature store and consumer applications, including request validation and circuit-breaker patterns.'
    bullets[5]: 'Wrote production runbooks and internal documentation that the customer onboarding team now uses to bring new clients live in ~10 days instead of 4+ weeks.'  ← HC-2 ✓
    bullets[6]: 'Containerised the feature-pipeline services with Docker and deployed them to a Kubernetes cluster (EKS), wiring up Helm chart configuration and basic resource limits for predictable rollout.'  ← HC-5 7th-bullet ✓

    projects[0] (Customer Onboarding Playbook for an ML Feature Store):
      'Worked directly with two pilot customers to design and ship a guided onboarding flow for an internal ML feature store, including SDK examples, debug tooling, and a checklist that compressed time-to-first-feature from ~6 weeks to 9 days.'
      'Built a Python CLI to validate customer feature definitions against the platform schema before submission, catching ~70% of schema errors at write time instead of at training time.'
      'Documented common integration patterns and ran two follow-up workshops with the customer data teams to upskill their internal engineers.'  ← HC-2 ✓ (customer-facing project)
    projects[1] (Fraud-Detection Model on Transaction Features):
      'Engineered a feature pipeline in Python and SQL to extract behavioural signals (velocity, geo-distance, device-fingerprint) from a transaction log of roughly 1.1M records.'
      'Trained a LightGBM classifier on the resulting features, tuning class weights to handle the 1:140 fraud imbalance and reaching ~0.91 AUC / 0.46 F1 on a held-out month.'  ← HC-1 ✓ (real model + real metrics)
      'Packaged the model behind a FastAPI inference endpoint with input validation, p95 latency around 180ms, and basic feature-drift logging.'
SELF-CHECK — MANDATORY, DO THIS BEFORE RETURNING THE JSON (silently):
Re-read every bullet, skill line, and project you just wrote and verify each one:
☐ The hiring company's name, products, platforms, and internal project names appear NOWHERE.
☐ No banned buzzword from Rule 1 appears anywhere.
☐ No forbidden banking-standard term from Rule 5 appears anywhere.
☐ Every claim traces back to HARI_PROFILE — no invented employer, client, tool, or metric.
☐ Metrics appear in roughly half the bullets, not all of them, and no bullet repeats another bullet's opening verb.
☐ Every technical term named in the JD appears in the skills array, in the JD's exact spelling.
☐ Both projects match the JD's domain (not banking by default).
If any check fails, rewrite the failing part before returning. Do not return output you know fails a check.
OUTPUT CONFIGURATION:
You must return your output strictly in a raw JSON object matching the keys: 'bullets' (array of exactly 7 strings), 'skills' (array of 5-7 strings, each in the format "<b>Category</b>  –  item1, item2, item3."), and 'projects' (array of exactly 2 objects, each with keys 'title' (string) and 'bullets' (array of 3 strings)). Do not wrap the JSON in markdown code blocks or add any conversational introduction or conclusion text."""

# ═══════════════════════════════════════════════════════════════════
# HARI'S PROFILE  (injected into every AI prompt)
# ═══════════════════════════════════════════════════════════════════
HARI_PROFILE = """
Candidate: Hariramakrrishnan Ramachandran
Location: Dublin, Ireland  |  Visa: Stamp 1G (eligible to work full-time)

Work Experience (3.5 years total):
  HCL Technologies, Chennai, India — Software Engineer  (Sep 2021 – Jan 2025)
  Day-to-day responsibilities:
    • Production support & monitoring of enterprise Java/.NET applications using
      Splunk, CloudWatch, Dynatrace — SLA management, P1/P2 incident response,
      root cause analysis, ServiceNow tickets, runbooks
    • Java 8, Spring Boot — microservices and REST API development, feature work and
      bug fixes on existing services; Hibernate/JPA; JUnit and Mockito tests; Maven
    • Python scripting for automation, data pipelines, ETL, and scheduled reporting
    • SQL (PostgreSQL, MySQL, Oracle) — ad-hoc queries, data validation, schema changes
    • Web front ends in React and Angular (JavaScript, TypeScript, HTML, CSS)
    • AWS — EC2, S3, Lambda, CloudWatch; Docker (containerisation basics)
    • CI/CD — Jenkins pipelines, Git branching, code reviews
    • Jira, Confluence — ticketing, defect tracking, Agile/Scrum ceremonies
    • Linux — log analysis, shell scripting, cron jobs

  Financial-Services domain experience at HCL (describe generically — never
  name SWIFT, MT/MX, MT103, ISO 20022, SEPA, PSD2, Open Banking, tokenization):
    • Worked on a payments operations dashboard supporting a financial-services
      client — production support, transaction-flow monitoring, and operational
      alerting for failed/stuck payment messages.
    • Production environments with strict SLAs, audit trails, and regulatory /
      GDPR awareness.
    • Cross-functional collaboration with operations teams and business analysts
      for requirements gathering, UAT support, and post-implementation triage.
    • Familiarity with payments processing flows, reconciliation workflows,
      and transaction monitoring (described in generic terms, no standard names).

  ERP & Enterprise Business Systems exposure at HCL:
    • Supported and integrated with enterprise business systems including ERP
      modules and operational platforms used by the banking client.
    • Change-control management for system configuration updates, UAT coordination,
      and post-go-live support across interconnected systems.
    • Cross-system integrations via REST APIs and database-level data flows
      across PostgreSQL / Oracle / MySQL.

  MSc in Data Analytics (NCI, Dublin) — coursework & applied skills:
    • Power BI — dashboards, DAX measures, data modelling, Power Query for ETL,
      published reports for business stakeholders.
    • Tableau — interactive dashboards and data visualisation.
    • R / RStudio — statistical analysis, regression, hypothesis testing.
    • Python data stack — pandas, NumPy, scikit-learn for analytics & modelling.
    • SQL / data warehousing / ETL — applied across coursework projects.
    • Statistical methods, exploratory data analysis, A/B testing, time-series.
    • Machine learning fundamentals — supervised / unsupervised, evaluation metrics.
    • Big-data exposure — Hadoop / Spark concepts via MSc curriculum.
    • Business Intelligence theory and applied dashboard development.

  Own project (real, his own code):
    • Payments microservices platform — Java 17, Spring Boot: seven services behind a
      Spring Cloud Gateway with JWT authentication and circuit breakers. The payment
      service calls the fraud-check, account and notification services through
      OpenFeign and tracks each payment from pending to completed or failed.
      JPA persistence, one Dockerfile per service, run with Docker Compose.

Education:
  • MSc in Data Analytics — National College of Ireland, Dublin (COMPLETED Feb 2026)
  • Bachelor of Engineering (BE) in Computer Science — SNS College of Technology, Coimbatore, India (2021)

Certifications:
  • IELTS Academic: Band 7/9
  • Full Stack Java Spring Boot & Angular (Great Learning)
  • Web Development — University of California, Davis (Coursera)
  • Python Programming — University of Michigan (Coursera)

Key technologies:
  Python, Java, SQL, Spring Boot, Hibernate/JPA, REST APIs, AWS (EC2/S3/Lambda/CloudWatch),
  Docker, Linux, Git, Jenkins, Jira, Confluence, ServiceNow, PostgreSQL, MySQL, Oracle,
  Splunk, Dynatrace, pandas, NumPy, scikit-learn, Flask, FastAPI, React, Angular,
  JavaScript, TypeScript, HTML, CSS,
  Power BI, Tableau, R / RStudio, DAX, Power Query, data modelling, data warehousing,
  payments operations dashboards, transaction monitoring, reconciliation workflows,
  ERP integration support, change-management.
"""

# ═══════════════════════════════════════════════════════════════════
# STATIC FALLBACK CONTENT BANKS
# ═══════════════════════════════════════════════════════════════════
CERTS = [
    "IELTS Academic: Overall Band Score <b>7 out of 9</b>, issued by IELTS Official, Test Date: 28/AUG/2023",
    "<b>Full Stack: Java Spring Boot</b> and Angular  (Great Learning)",
    "Certificate of Completion in Web Development from <b>University of California</b>, Davis (Coursera)",
    "Certificate of Completion in Python programming from <b>University of Michigan</b> (Coursera)",
]

CONTENT = {
"java": {
    "bullets": [
        "Developed <b>Java 8 and Spring Boot microservices</b> for enterprise banking applications, adding features and fixing defects in services already in production.",
        "Built and maintained <b>REST APIs</b> that connect internal applications with third-party systems, with request validation and consistent error handling.",
        "Mapped domain models to <b>PostgreSQL, MySQL and Oracle</b> with <b>Hibernate/JPA</b>, and tuned slow queries with better joins and indexes.",
        "Wrote unit and integration tests with <b>JUnit and Mockito</b>, run on every build through Maven and Jenkins.",
        "Reviewed code with other developers and applied object-oriented <b>design patterns</b> that kept shared code easy to change.",
        "Packaged services as <b>Docker</b> images and deployed them to <b>AWS EC2</b> through Jenkins pipelines, with logs and alarms in CloudWatch.",
        "Investigated <b>P1/P2 production incidents</b> with Splunk and Dynatrace, traced the root cause in Java code and shipped the fix within SLA.",
        "Worked in an <b>Agile/Scrum</b> team with QA, business analysts and operations on sprint planning, estimates and release support.",
    ],
    "skills": [
        "<b>Technologies</b>  –  Spring Boot, Microservices architecture, REST APIs, and backend service design.",
        "<b>Programming Languages</b>  –  Proficient in Java 11/17, Python, SQL, and Bash scripting.",
        "<b>Databases</b>  –  PostgreSQL, MySQL, and MongoDB; query optimisation, indexing, and performance tuning.",
        "<b>Cloud &amp; DevOps</b>  –  AWS (EC2, S3, Lambda, CloudWatch), Docker, Kubernetes, and CI/CD pipeline management.",
        "<b>Frameworks &amp; APIs</b>  –  Spring Boot, Spring Cloud, Spring Data JPA, Spring Security, OAuth2, and API gateway.",
        "<b>Development Practices</b>  –  Agile/Scrum, Git, automated testing with JUnit and Mockito, code reviews, TDD.",
        "<b>Tools &amp; IDEs</b>  –  IntelliJ IDEA, Eclipse, Postman, Jenkins, Visual Studio Code.",
    ],
    "projects": [
        ("Payments Microservices Platform (Personal Project)", [
            "Built seven <b>Spring Boot</b> services in Java 17 behind a <b>Spring Cloud Gateway</b> that handles routing, JWT authentication and circuit breakers.",
            "Designed a payment service that calls the fraud-check, account and notification services through <b>OpenFeign</b> and tracks each payment from pending to completed or failed.",
            "Stored data with JPA and ran the whole platform with one Dockerfile per service and <b>Docker Compose</b>.",
        ]),
        ("Payments Operations Dashboard Services (HCL Technologies)", [
            "Developed <b>Spring Boot</b> REST APIs that feed a payments operations dashboard for a financial-services client.",
            "Added alerting for failed and stuck payment messages, so that the operations team could pick them up early.",
            "Covered the services with JUnit and Mockito tests and released them through <b>Jenkins</b>.",
        ]),
    ],
},
"full_stack": {
    "bullets": [
        "Developed full-stack features with <b>Java Spring Boot</b> REST APIs on the back end and <b>React and Angular</b> on the front end for an enterprise client's internal applications.",
        "Built and maintained REST APIs that exchange data between internal applications and third-party systems, with validation and consistent error handling.",
        "Created reusable <b>React and Angular</b> components in TypeScript, so that screens across the application looked and behaved the same.",
        "Designed tables and tuned queries in <b>PostgreSQL, MySQL and Oracle</b>, with Hibernate/JPA in the service layer.",
        "Wrote unit and integration tests with <b>JUnit and Mockito</b> and fixed the defects found in QA and UAT.",
        "Packaged applications with <b>Docker</b> and released them to <b>AWS EC2</b> through Jenkins pipelines.",
        "Traced production problems from the browser through the API to the database with <b>Splunk</b> and Dynatrace, and fixed the root cause.",
        "Worked with business analysts, QA and operations in <b>Agile/Scrum</b> sprints to turn requirements into working features.",
    ],
    "skills": [
        "<b>Backend</b>  –  Java 11/17, Spring Boot, Spring Cloud, REST APIs, Microservices, Spring Security.",
        "<b>Frontend</b>  –  React, Angular, JavaScript (ES6+), HTML5, CSS3, TypeScript.",
        "<b>Databases</b>  –  PostgreSQL, MySQL, MongoDB; query optimisation and data modelling.",
        "<b>Cloud &amp; DevOps</b>  –  AWS (EC2, S3, Lambda), Docker, Kubernetes, Jenkins, CI/CD pipelines.",
        "<b>Testing</b>  –  JUnit, Mockito, Jest, React Testing Library, TDD practices.",
        "<b>Development Practices</b>  –  Agile/Scrum, Git, code reviews, API design patterns.",
        "<b>Tools &amp; IDEs</b>  –  IntelliJ IDEA, VS Code, Postman, Jira, Confluence.",
    ],
    "projects": [
        ("Payments Operations Dashboard (HCL Technologies)", [
            "Added <b>Spring Boot</b> REST endpoints and front-end screens to a payments operations dashboard for a financial-services client.",
            "Showed failed and stuck payment messages with alerts, so that the operations team could pick them up early.",
            "Supported the dashboard in production with monitoring, incident fixes and releases through <b>Jenkins</b>.",
        ]),
        ("Payments Microservices Platform (Personal Project)", [
            "Built seven <b>Spring Boot</b> services in Java 17 behind a <b>Spring Cloud Gateway</b> that handles routing, JWT authentication and circuit breakers.",
            "Designed a payment service that calls the fraud-check, account and notification services through <b>OpenFeign</b> and tracks each payment from pending to completed or failed.",
            "Stored data with JPA and ran the whole platform with one Dockerfile per service and <b>Docker Compose</b>.",
        ]),
    ],
},
"python": {
    "bullets": [
        "Automated data extraction, cleaning and loading with <b>Python</b> (pandas) and SQL, replacing manual steps in regular reporting.",
        "Built <b>ETL pipelines</b> that move data between PostgreSQL, MySQL and Oracle, with validation checks before each load.",
        "Wrote Python scripts for scheduled reports, log analysis and health checks, run by cron and <b>Jenkins</b>.",
        "Tuned <b>SQL</b> queries and indexes for reporting workloads and checked the results against the source systems.",
        "Integrated Python jobs with internal services through <b>REST APIs</b>, with error handling, retries and logging.",
        "Deployed Python jobs on <b>AWS</b> (EC2, Lambda, S3) with <b>Docker</b>, and monitored them in CloudWatch.",
        "Investigated production incidents in data feeds with Splunk, and fixed the script or query that caused them.",
        "Reviewed code in Git and worked with business analysts in <b>Agile/Scrum</b> sprints to agree what each report had to show.",
    ],
    "skills": [
        "<b>Programming Languages</b>  –  Python (advanced), Java, SQL, Bash scripting.",
        "<b>Python Ecosystem</b>  –  pandas, NumPy, Flask, FastAPI, SQLAlchemy, PySpark, pytest.",
        "<b>Backend &amp; APIs</b>  –  Spring Boot, REST API design, microservices, API integration.",
        "<b>Databases</b>  –  PostgreSQL, MySQL, MongoDB; query optimisation and schema design.",
        "<b>Cloud &amp; DevOps</b>  –  AWS (EC2, S3, Lambda), Docker, Jenkins, CI/CD pipelines.",
        "<b>Development Practices</b>  –  Agile/Scrum, Git, TDD, code reviews, clean code principles.",
        "<b>Tools</b>  –  VS Code, Jupyter Notebook, Postman, PyCharm, IntelliJ IDEA.",
    ],
    "projects": [
        ("Automated ETL and Reporting Pipeline (HCL Technologies)", [
            "Built a <b>Python</b> pipeline that extracts data from several databases, cleans it with pandas and loads it into PostgreSQL.",
            "Scheduled daily runs in <b>Jenkins</b> with logging, retries and an alert when a load fails.",
            "Checked totals against the source systems before each report went out.",
        ]),
        ("Data Access API (Personal Project)", [
            "Developed a <b>FastAPI</b> service that serves cleaned datasets from PostgreSQL to other applications.",
            "Added request validation, structured logging and automated tests, and packaged the service with <b>Docker</b>.",
            "Documented each endpoint with example requests, so that other developers can use it without help.",
        ]),
    ],
},
"data_analyst": {
    "bullets": [
        "Analysed transaction and incident data with <b>SQL</b> and <b>Python</b> (pandas) to find failure patterns and trends, and presented the findings to operations leads.",
        "Built and maintained operational dashboards and scheduled reports that a financial-services client used to follow SLAs and failed payments.",
        "Wrote complex <b>SQL</b> (joins, CTEs, window functions) in PostgreSQL, Oracle and MySQL for ad-hoc questions and regular reports.",
        "Automated data validation and reconciliation in <b>Python</b>, replacing manual checks before each report.",
        "Gathered reporting requirements with business analysts and operations teams, and supported <b>UAT</b> of new reports.",
        "Prepared clean datasets for analysis with <b>ETL</b> jobs in Python and SQL, scheduled with Jenkins and cron.",
        "Documented data definitions, report logic and data lineage in <b>Confluence</b>, so that others could maintain them.",
        "Supported data migration and schema changes with reconciliation queries that compared source and target.",
    ],
    "skills": [
        "<b>Analytics &amp; Visualisation</b>  –  Python (pandas, NumPy, matplotlib, seaborn), Power BI, Tableau, Advanced Excel.",
        "<b>SQL &amp; Databases</b>  –  PostgreSQL, MySQL, MongoDB; complex queries, stored procedures, indexing, and performance tuning.",
        "<b>Programming Languages</b>  –  Python, SQL, Java, Bash scripting.",
        "<b>Data Engineering</b>  –  ETL pipelines, data cleaning, transformation, and validation frameworks.",
        "<b>Backend</b>  –  Java Spring Boot, REST APIs, data ingestion services.",
        "<b>Cloud &amp; Tools</b>  –  AWS (S3, Redshift), Docker, Jenkins, Git, Jira.",
        "<b>Development Practices</b>  –  Agile/Scrum, data governance, documentation, statistical analysis.",
    ],
    "projects": [
        ("Business Performance Dashboard (MSc Data Analytics)", [
            "Built an interactive <b>Power BI</b> report on a star-schema data model, with DAX measures for the main KPIs.",
            "Cleaned and combined the source data in <b>Power Query</b> and SQL, with checks for missing and duplicate records.",
            "Added filters and detail pages, with short notes on what the figures mean for the business.",
        ]),
        ("Customer Behaviour Analysis (MSc Data Analytics)", [
            "Explored customer transaction data in <b>Python</b> (pandas, NumPy) and R to find segments and buying patterns.",
            "Compared the segments with statistical tests and presented the results in <b>Tableau</b>.",
            "Wrote up the method, the limits of the data and the recommendations in a short report.",
        ]),
    ],
},
"data_scientist": {
    "bullets": [
        "Prepared transaction and incident data for analysis with <b>Python</b> (pandas, NumPy) and SQL: cleaning, joining and checking records from several systems.",
        "Explored production data for failure patterns, trends and outliers, and explained the findings to operations and business teams.",
        "Built <b>ETL pipelines</b> in Python and SQL that deliver validated datasets on schedule.",
        "Wrote complex <b>SQL</b> in PostgreSQL, Oracle and MySQL to answer ad-hoc business questions.",
        "Monitored payment flows for anomalies with <b>Splunk</b> and Dynatrace, and set alerts on the patterns that came before failures.",
        "Exposed data to other applications through <b>Java Spring Boot</b> REST APIs.",
        "Deployed scheduled data jobs on <b>AWS</b> (EC2, S3, Lambda) with Docker and Jenkins.",
        "Worked with business analysts in <b>Agile/Scrum</b> sprints to turn business questions into data requirements.",
    ],
    "skills": [
        "<b>Machine Learning</b>  –  scikit-learn, regression, classification, clustering, gradient boosting, model evaluation.",
        "<b>Programming Languages</b>  –  Python (advanced), SQL, Java, R.",
        "<b>Python Ecosystem</b>  –  pandas, NumPy, matplotlib, seaborn, Flask, FastAPI.",
        "<b>Databases</b>  –  PostgreSQL, MySQL, MongoDB; data extraction and pipeline design.",
        "<b>Cloud &amp; MLOps</b>  –  AWS (S3, EC2, SageMaker basics), Docker, MLflow, Jenkins.",
        "<b>Development Practices</b>  –  Agile/Scrum, Git, experiment tracking, model versioning.",
        "<b>Tools</b>  –  Jupyter Notebook, VS Code, Tableau, Power BI.",
    ],
    "projects": [
        ("Customer Churn Prediction (MSc Data Analytics)", [
            "Trained and compared logistic regression, random forest and gradient boosting models in <b>scikit-learn</b> to predict which customers would leave.",
            "Engineered features from transaction history and handled the class imbalance with class weights.",
            "Evaluated the models with <b>cross-validation</b>, precision, recall and ROC AUC, and explained the strongest factors in plain language.",
        ]),
        ("Demand Forecasting Analysis (MSc Data Analytics)", [
            "Modelled monthly demand as a <b>time series</b> in Python and R, and compared the forecasts with a simple baseline.",
            "Presented the forecasts and their uncertainty in a <b>Tableau</b> dashboard.",
            "Checked where the forecast was wrong and explained when it shouldn't be trusted.",
        ]),
    ],
},
"ai_ml": {
    "bullets": [
        "Built <b>Python</b> pipelines that collect, clean and validate records from several systems, ready for analysis and modelling.",
        "Developed <b>Java Spring Boot</b> REST APIs that give other applications access to processed data.",
        "Analysed logs and transaction data with <b>pandas</b> and SQL to find the patterns behind recurring failures.",
        "Automated scheduled data jobs with <b>Jenkins</b> and cron, with logging and alerts on failed runs.",
        "Packaged services with <b>Docker</b> and deployed them to <b>AWS</b> (EC2, S3, Lambda), monitored in CloudWatch.",
        "Wrote automated tests with JUnit and Mockito and reviewed code with other developers.",
        "Investigated production incidents with <b>Splunk</b> and Dynatrace and fixed the root cause in code, queries or configuration.",
        "Worked with business analysts and operations in <b>Agile/Scrum</b> sprints to define what the data had to answer.",
    ],
    "skills": [
        "<b>Machine Learning &amp; AI</b>  –  scikit-learn, PyTorch, Hugging Face Transformers, LLM APIs, RAG, NLP.",
        "<b>Programming Languages</b>  –  Python (advanced), SQL, Java, Bash scripting.",
        "<b>Python Ecosystem</b>  –  pandas, NumPy, Flask, FastAPI, LangChain, MLflow.",
        "<b>Databases &amp; Storage</b>  –  PostgreSQL, MySQL, AWS S3, vector databases (Pinecone basics).",
        "<b>Cloud &amp; MLOps</b>  –  AWS (EC2, S3, Lambda, SageMaker basics), Docker, Jenkins, CI/CD pipelines.",
        "<b>Development Practices</b>  –  Agile/Scrum, Git, experiment tracking, model versioning, prompt engineering.",
        "<b>Tools</b>  –  Jupyter Notebook, VS Code, Postman, Jira.",
    ],
    "projects": [
        ("Support Ticket Classification (MSc Data Analytics)", [
            "Trained text classification models in <b>scikit-learn</b> that sort support tickets by topic and urgency.",
            "Compared algorithms with <b>cross-validation</b>, precision and recall, and checked the misclassified tickets by hand.",
            "Served the chosen model through a <b>FastAPI</b> endpoint with input validation, packaged with Docker.",
        ]),
        ("Anomaly Detection in Transaction Data (MSc Data Analytics)", [
            "Engineered features from transaction records in <b>pandas</b> and SQL, and flagged unusual transactions with an isolation forest.",
            "Visualised the flagged cases in <b>Power BI</b>, so that reviewers can start with the most unusual ones.",
            "Compared the result with simple rules to see what the model adds.",
        ]),
    ],
},
"prod_support": {
    "bullets": [
        "Resolved <b>P1/P2 incidents</b> in enterprise Java and .NET applications within SLA, from first triage to root cause and permanent fix.",
        "Monitored applications and payment flows with <b>Splunk, Dynatrace and CloudWatch</b>, and tuned alerts to catch failures early.",
        "Managed incident and change tickets in <b>ServiceNow</b> and Jira, with clear handovers and regular updates to stakeholders.",
        "Wrote <b>Python and shell scripts</b> for log analysis, health checks and other routine tasks on Linux servers.",
        "Ran <b>SQL</b> queries in Oracle, PostgreSQL and MySQL to investigate data issues, validate fixes and correct records.",
        "Performed <b>root cause analysis</b> after major incidents and worked with developers on fixes in Java Spring Boot services.",
        "Supported releases with <b>change control</b>, pre-deployment checks, Jenkins deployments and monitoring after go-live.",
        "Documented runbooks and known errors in <b>Confluence</b>, so that recurring issues were handled the same way every time.",
    ],
    "skills": [
        "<b>Monitoring &amp; Observability</b>  –  Splunk, CloudWatch, Dynatrace, Grafana, PagerDuty, Prometheus.",
        "<b>Scripting &amp; Automation</b>  –  Python, Shell scripting, cron jobs, automated health checks.",
        "<b>Databases</b>  –  Oracle, PostgreSQL, MySQL; schema migrations, performance tuning, data fix scripts.",
        "<b>Cloud &amp; Infrastructure</b>  –  AWS (EC2, S3, Lambda, RDS, CloudWatch), Docker, Linux administration.",
        "<b>ITSM &amp; Processes</b>  –  ServiceNow, Jira; ITIL-aligned incident, change, and problem management.",
        "<b>Development</b>  –  Java, Spring Boot, REST APIs; application debugging and log analysis.",
        "<b>Development Practices</b>  –  Agile/Scrum, SLA management, RCA documentation, runbook authoring.",
    ],
    "projects": [
        ("Payments Operations Monitoring (HCL Technologies)", [
            "Supported a payments operations dashboard for a financial-services client, with alerts for failed and stuck payment messages.",
            "Built <b>Splunk</b> searches and dashboards for error trends and slow services, used in daily health checks.",
            "Documented what each alert means and what to check first in Confluence runbooks.",
        ]),
        ("Health Check and Log Analysis Automation (HCL Technologies)", [
            "Wrote <b>Python</b> and shell scripts that check services and scan logs for known errors, scheduled with cron.",
            "Added alerts and short summaries for the support team, replacing manual morning checks.",
            "Kept the scripts in Git and documented each check in Confluence.",
        ]),
    ],
},
"it_support": {
    "bullets": [
        "Provided application support to an enterprise client's business users, resolving software and data issues within <b>SLA</b>.",
        "Logged, prioritised and tracked tickets in <b>ServiceNow</b> and Jira, escalating to the right team with clear notes.",
        "Diagnosed application problems on <b>Linux</b> servers from logs, Splunk and Dynatrace, and confirmed each fix with the user.",
        "Wrote how-to guides and known-error articles in <b>Confluence</b> for users and the support team.",
        "Automated routine support tasks with <b>Python and shell scripts</b>, including log checks and scheduled reports.",
        "Ran <b>SQL</b> queries to investigate data issues reported by users and to validate corrections.",
        "Joined <b>P1/P2 incident</b> calls, kept users informed and documented root cause and next steps.",
        "Supported <b>UAT</b>, releases and changes, and helped users after go-live.",
    ],
    "skills": [
        "<b>Desktop Support</b>  –  Windows 10/11, macOS, Active Directory, O365, Azure AD, Group Policy.",
        "<b>Networking</b>  –  LAN/WAN, VPN, TCP/IP, DNS, DHCP, wireless troubleshooting.",
        "<b>ITSM &amp; Tools</b>  –  ServiceNow, Jira, Confluence; ITIL-aligned incident and change management.",
        "<b>Scripting &amp; Automation</b>  –  Python, PowerShell, Bash; user provisioning and operational automation.",
        "<b>Cloud &amp; Infrastructure</b>  –  AWS basics, Azure AD, virtualisation (VMware basics), Docker.",
        "<b>Databases</b>  –  SQL queries for asset and reporting data; PostgreSQL, MySQL basics.",
        "<b>Development Practices</b>  –  Agile/Scrum, ITIL processes, asset management, documentation.",
    ],
    "projects": [
        ("Support Knowledge Base and Ticket Triage (HCL Technologies)", [
            "Grouped recurring tickets and wrote <b>Confluence</b> articles with the steps to solve them.",
            "Agreed triage rules and escalation paths with the development team, so that tickets reached the right people.",
            "Reviewed closed tickets in <b>ServiceNow</b> to find the issues worth a permanent fix.",
        ]),
        ("Routine Check Automation (HCL Technologies)", [
            "Wrote <b>Python</b> and shell scripts for daily service checks and log reviews, scheduled with cron.",
            "Sent alerts and summaries to the support team when a check failed.",
            "Kept the scripts in Git and wrote down what to do when a check fails.",
        ]),
    ],
},
"sre_devops": {
    "bullets": [
        "Operated production applications on <b>AWS</b> (EC2, S3, Lambda) and Linux, with monitoring and alarms in CloudWatch.",
        "Maintained <b>CI/CD</b> pipelines in Jenkins and Git that build, test and deploy Java services.",
        "Packaged services as <b>Docker</b> images, so that they ran the same way in test and production.",
        "Automated health checks, log clean-up and deployment checks with <b>Python and shell scripts</b>.",
        "Improved observability with <b>Splunk</b> and Dynatrace dashboards for errors, latency and throughput.",
        "Responded to <b>P1/P2 incidents</b>, worked them through to root cause and followed up with permanent fixes.",
        "Managed releases and configuration changes through <b>change control</b>, with checks before and after go-live.",
        "Wrote runbooks and post-incident notes in <b>Confluence</b> for known failure patterns.",
    ],
    "skills": [
        "<b>Cloud &amp; Infrastructure</b>  –  AWS (EC2, S3, Lambda, RDS, CloudWatch, IAM, VPC), Docker, Kubernetes basics.",
        "<b>Monitoring &amp; Observability</b>  –  Splunk, CloudWatch, Dynatrace, Grafana, Prometheus basics, PagerDuty.",
        "<b>Scripting &amp; Automation</b>  –  Python, Bash/Shell scripting, cron jobs, automated health checks and recovery.",
        "<b>CI/CD &amp; DevOps</b>  –  Jenkins, Git, automated pipelines, build/test/deploy workflows.",
        "<b>Databases</b>  –  PostgreSQL, MySQL, Oracle; operational queries, schema migrations, performance tuning.",
        "<b>SRE Practices</b>  –  SLI/SLO/SLA management, incident response, RCA, runbook authoring, on-call.",
        "<b>Development</b>  –  Java Spring Boot, REST APIs, application debugging, log analysis.",
    ],
    "projects": [
        ("Production Health Check Automation (HCL Technologies)", [
            "Wrote <b>Python</b> and shell scripts that check services after each deployment and on a schedule.",
            "Fed the results into <b>Splunk</b> and CloudWatch alarms, so that failures reached the support team quickly.",
            "Kept the scripts in Git and described each check in a runbook.",
        ]),
        ("Containerised Microservices Platform (Personal Project)", [
            "Packaged seven <b>Spring Boot</b> services with one Dockerfile each and ran them together with <b>Docker Compose</b>.",
            "Put a <b>Spring Cloud Gateway</b> in front for routing, JWT authentication and circuit breakers, so that one slow service doesn't stop the others.",
            "Linked the payment service to the fraud-check, account and notification services through <b>OpenFeign</b>.",
        ]),
    ],
},
"qa_testing": {
    "bullets": [
        "Planned and executed functional, regression and integration tests for enterprise Java applications in <b>Agile</b> sprints.",
        "Wrote automated tests with <b>JUnit and Mockito</b>, run on every build through Jenkins.",
        "Tested <b>REST APIs</b> for correct responses, error handling and edge cases.",
        "Checked data with <b>SQL</b> queries in PostgreSQL, MySQL and Oracle to confirm that each workflow stored the right records.",
        "Logged, tracked and retested defects in <b>Jira</b>, working with developers to reproduce and fix them.",
        "Supported <b>UAT</b> with business analysts and users, turning acceptance criteria into test scenarios.",
        "Ran smoke tests and <b>health checks</b> before and after each release.",
        "Documented test cases, results and known issues in <b>Confluence</b>.",
    ],
    "skills": [
        "<b>Testing Types</b>  –  Functional, regression, integration, smoke, UAT; manual and automated testing.",
        "<b>Test Management</b>  –  Jira, Confluence, Zephyr; test planning, execution tracking, defect lifecycle.",
        "<b>Test Automation</b>  –  Python (pytest, unittest), SQL-based data validation, API testing with Postman.",
        "<b>Databases</b>  –  PostgreSQL, MySQL, Oracle; data validation queries, backend test verification.",
        "<b>Development Practices</b>  –  Agile/Scrum, test case design, defect reporting, requirements traceability.",
        "<b>API Testing</b>  –  REST API validation with Postman and Python requests; response schema verification.",
        "<b>Tools &amp; Environment</b>  –  Git, Jenkins CI/CD, Docker (test environments), AWS basics.",
    ],
    "projects": [
        ("Regression Test Automation (HCL Technologies)", [
            "Automated regression checks for Java services with <b>JUnit</b>, Mockito and Python scripts, and added them to the Jenkins pipeline.",
            "Reported failures in Jira with logs and steps to reproduce.",
            "Reviewed failing tests with the developers and kept the test data up to date.",
        ]),
        ("Data Validation Checks (HCL Technologies)", [
            "Wrote <b>SQL</b> and Python checks that compare records between connected systems and list the differences.",
            "Used the results in UAT sign-off with business stakeholders.",
            "Scheduled the checks with cron and Jenkins, and sent the differences to the team.",
        ]),
    ],
},
"frontend": {
    "bullets": [
        "Developed front-end features in <b>React and Angular</b> with TypeScript for an enterprise client's internal applications.",
        "Connected screens to <b>Java Spring Boot</b> REST APIs, with clear loading, error and empty states.",
        "Built reusable components and shared styles in <b>HTML and CSS</b>, so that pages stayed consistent.",
        "Fixed layout and browser defects found in QA and UAT, and tested the fixes before release.",
        "Worked with business analysts and users to turn requirements into simple, usable screens.",
        "Reviewed code in <b>Git</b> and agreed API contracts with back-end developers in Agile/Scrum sprints.",
        "Set up <b>Jenkins</b> jobs that build and deploy the front end, packaged with Docker.",
        "Investigated production issues reported by users with browser tools and <b>Splunk</b>, and fixed the root cause.",
    ],
    "skills": [
        "<b>Frontend Frameworks</b>  –  React, Angular, Vue.js; component architecture, hooks, state management (Redux, NgRx).",
        "<b>Languages</b>  –  TypeScript, JavaScript (ES6+), HTML5, CSS3, SCSS.",
        "<b>Testing</b>  –  Jest, React Testing Library, Cypress; TDD, component and E2E testing.",
        "<b>Backend Integration</b>  –  REST APIs, Java Spring Boot, JSON, OAuth2/JWT authentication.",
        "<b>Cloud &amp; DevOps</b>  –  AWS (S3, CloudFront), Docker, Jenkins, CI/CD pipelines, Git.",
        "<b>Databases</b>  –  PostgreSQL, MongoDB; supporting backend data requirements for frontend features.",
        "<b>Development Practices</b>  –  Agile/Scrum, accessibility (WCAG), performance optimisation, code reviews.",
    ],
    "projects": [
        ("Payments Operations Dashboard (HCL Technologies)", [
            "Built <b>Angular</b> screens for a payments operations dashboard that shows failed and stuck payment messages.",
            "Loaded data from Spring Boot REST APIs, with filters and search for the operations team.",
            "Fixed defects found in UAT and supported the screens in production.",
        ]),
        ("Account Overview Web App (Personal Project)", [
            "Built a <b>React</b> and TypeScript app with account, payment and history pages on a Spring Boot microservices back end.",
            "Handled sign-in with <b>JWT</b> and wrote reusable form and table components.",
            "Showed loading, empty and error states clearly, and tested the pages in the main browsers.",
        ]),
    ],
},
}

# ═══════════════════════════════════════════════════════════════════
# STATIC FALLBACK: role key picker
# ═══════════════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════════════
# HIS MATERIAL — true work lines and projects the AI picks from and words for the ad
# ═══════════════════════════════════════════════════════════════════
# CONTENT above holds eight work lines and two projects for each kind of job. These suit every kind.
MORE_WORK = [
    "Gathered requirements with the client's operations teams and <b>business analysts</b>, and turned them into small changes that could be tested.",
    "Supported <b>UAT</b> with the client's users: explained how the system behaves, logged defects in Jira and retested the fixes.",
    "Kept stakeholders informed during <b>P1/P2 incidents</b> with clear status updates, and explained the cause and the fix in plain language.",
    "Helped users after go-live with questions, quick fixes and updated guides in <b>Confluence</b>.",
    "Supported <b>ERP</b> modules and other business systems connected to the client's applications, with configuration changes under change control.",
    "Connected applications across PostgreSQL, Oracle and MySQL through <b>REST APIs</b> and scheduled data transfers, with checks on both sides.",
    "Worked in a regulated production environment with audit trails and <b>GDPR</b> rules, and documented every change.",
]
MORE_PROJECTS = [
    ("System Integration and Data Exchange (HCL Technologies)", [
        "Connected internal applications with other business systems through <b>REST APIs</b> and database transfers across PostgreSQL, Oracle and MySQL.",
        "Added validation and reconciliation checks that compare both sides and list the differences.",
        "Supported UAT and go-live with operations teams and business analysts.",
    ]),
    ("Release and Deployment Automation (HCL Technologies)", [
        "Set up <b>Jenkins</b> jobs that build, test and deploy Java services as Docker containers on AWS EC2.",
        "Added checks before and after each deployment, with alarms in <b>CloudWatch</b>.",
        "Documented the release and rollback steps in Confluence.",
    ]),
    ("Operational Reporting for a Payments Team (HCL Technologies)", [
        "Agreed with operations teams and business analysts what each report had to show, and documented it in <b>Confluence</b>.",
        "Built the <b>SQL</b> queries and Python jobs behind scheduled reports on failed payments and SLA status.",
        "Compared the results with the source systems and corrected the differences before UAT sign-off.",
    ]),
]

# The kinds of job whose lines also help, closest first.
_KIN = {
    "java":           ("full_stack", "prod_support"),
    "full_stack":     ("java", "frontend", "python", "sre_devops"),
    "python":         ("data_analyst", "sre_devops"),
    "data_analyst":   ("python", "data_scientist"),
    "data_scientist": ("data_analyst", "python", "ai_ml"),
    "ai_ml":          ("python", "data_scientist", "java"),
    "prod_support":   ("sre_devops", "it_support"),
    "it_support":     ("prod_support", "sre_devops"),
    "sre_devops":     ("prod_support", "java"),
    "qa_testing":     ("java", "prod_support"),
    "frontend":       ("full_stack", "java"),
    "trust_safety":   ("prod_support", "it_support", "data_analyst"),
}

# Hari's own split for the seven bullets (May 2026), and what the two projects should show.
_SHAPE = {
    "java":           ("Java / back-end development", "3 on Java itself: Spring Boot services and REST APIs; the database layer (name Hibernate or JPA in it); design, JUnit and Mockito. 3 on this JD's other main tasks. 1 on Docker, AWS and Jenkins. None that is only about Python, reports or user support.",
                       "His Payments Microservices Platform is one of the two."),
    "full_stack":     ("software engineering", "3 on building software: services, REST APIs, front end or data, whichever this JD stresses most. 3 on this JD's other main tasks. 1 on Docker, AWS and Jenkins.",
                       "His Payments Microservices Platform is one of the two if the JD is about back-end, services or payments."),
    "python":         ("Python / data engineering", "3 on Python and data: automation, ETL pipelines, pandas and SQL. 3 on this JD's other main tasks. 1 on Docker, AWS and Jenkins.",
                       "Both about data or Python."),
    "data_analyst":   ("data analysis and reporting", "3 on data itself: SQL and pandas analysis, scheduled reports, data quality. 3 on this JD's other main tasks. 1 on automation.",
                       "Both about data, reports or dashboards."),
    "data_scientist": ("data science", "3 on data itself: SQL and pandas analysis, ETL, data quality. 3 on this JD's other main tasks. 1 on automation or AWS.",
                       "At least one trains and evaluates a model."),
    "ai_ml":          ("AI and machine learning", "3 on building: Python pipelines, back-end services and REST APIs. 3 on this JD's other main tasks. 1 on Docker, AWS and Jenkins.",
                       "At least one trains and evaluates a model."),
    "prod_support":   ("production support", "3 on support itself: P1/P2 incidents, monitoring with Splunk and Dynatrace, root cause analysis, SLAs, ServiceNow. 3 on this JD's other main tasks. 1 on Linux and shell scripts.",
                       "Both about support, monitoring or automation."),
    "it_support":     ("IT support", "4 on this JD's main tasks: tickets, triage, escalation, SLAs, talking to users, documentation. 3 on other support work that helps here. None about building Java services.",
                       "Both about support, documentation or automating checks."),
    "sre_devops":     ("cloud / DevOps / SRE", "3 on running systems in the cloud: AWS, CI/CD with Jenkins, automation with Python and shell scripts. 3 on this JD's other main tasks. 1 on Docker.",
                       "Both about deploying, monitoring or automating."),
    "qa_testing":     ("software testing", "3 on testing itself: test planning, JUnit and Mockito automation, API and database checks. 3 on this JD's other main tasks. 1 on Jenkins or releases.",
                       "Both about testing or data checks."),
    "frontend":       ("front-end development", "3 on the front end: React, Angular, TypeScript, HTML and CSS on top of REST APIs. 3 on this JD's other main tasks. 1 on Jenkins or Docker.",
                       "Both with screens that users work with."),
}


def _same_project(a, b):
    """The payments dashboard, the microservices platform and the health checks have a version for
    several kinds of job; a resume shows one of them."""
    families = [next((f for f in ("Payments Operations", "Microservices Platform", "Check Automation", "Health Check") if f in t), t) for t in (a, b)]
    return len({f.replace("Health Check", "Check Automation") for f in families}) == 1


def _material(role):
    """(work lines, projects) he can put on a resume for this kind of job, the closest first."""
    own  = CONTENT.get(role) or {"bullets": TS_STATIC["hcl_java"] + TS_STATIC["hcl_prod"], "projects": TS_STATIC["projects"]}
    sets = [own, *(CONTENT[r] for r in _KIN[role])]
    work, projects = [], []
    for line in [b for s in sets for b in s["bullets"]] + MORE_WORK:
        if not any(_says_the_same(line, w) for w in work):
            work.append(line)
    for project in [p for s in sets for p in s["projects"]] + MORE_PROJECTS:
        if not any(_same_project(project[0], title) for title, _ in projects):
            projects.append(project)
    return work, projects


def _numbered(work, projects):
    """The material as the model sees it: W1, W2, … and P1, P2, …"""
    plain = lambda t: re.sub(r"</?b>", "", t)
    return ("\n".join(f"W{n}. {plain(w)}" for n, w in enumerate(work, 1)),
            "\n".join(f"P{n}. {title}\n" + "\n".join(f"     - {plain(b)}" for b in lines) for n, (title, lines) in enumerate(projects, 1)))


# The tracker files every job it can't place under Full Stack. If the title isn't a developer's, the title decides.
_A_DEVELOPER = re.compile(r"software|develop|full.?stack|programmer|\bweb\b|\bsde\b|\bswe\b|mobile|\bsdk\b|typescript|embedded|graphics|\bgpu\b|robotics|product engineer|forward deployed|hypervisor")
_BY_TITLE = [(role, re.compile(rx)) for role, rx in (
    ("sre_devops",   r"reliab|dev[ -]?(?:sec)?[ -]?ops\b"),
    ("prod_support", r"security|cyber|threat|vulnerab|penetration|\btvm\b|incident|network|operations engineer|production (?:systems )?engineer|managed operations|manufacturing systems|application analyst|cloud support"),
    ("python",       r"database|\bdba\b|\betl\b|data (?:engineer|integration|& integration|operations)"),
    ("data_analyst", r"analyst|product owner|\bbi\b|business intelligence"),
    ("qa_testing",   r"\bqa\b|\btest\b|validation engineer"),
    ("ai_ml",        r"\bai\b|\bml\b|machine learning"),
    ("it_support",   r"administrator|\bict\b|service ?desk|support|technician|technical services|servicenow|\bit (?:systems?|infrastructure|operations|compliance|engineer|specialist)|internship it\b"),
    ("sre_devops",   r"cloud|finops|platform engineer|capacity|systems? (?:dev )?engineer"),
)]


def get_role_key(category, title=""):
    cat   = (category if isinstance(category, str) else "").lower()
    title = (title if isinstance(title, str) else "").lower()

    if "trust" in cat and "safety" in cat:
        return "trust_safety"

    # Title-first detection for specialist roles
    if any(k in title for k in ["site reliability", "sre", "devops", "infrastructure engineer",
                                  "infrastructure developer", "platform automation", "cloud engineer",
                                  "reliability engineer"]):
        return "sre_devops"
    if any(k in title for k in ["frontend", "front-end", "front end", "react engineer",
                                  "web developer", "ui engineer", "swift software"]):
        return "frontend"
    if any(k in title for k in ["tester", "qa engineer", "qe engineer", "quality assurance",
                                  "test engineer", "solution tester", "software tester",
                                  "quality engineer", "testing"]):
        return "qa_testing"

    # Category-based fallback
    if "data engineer" in cat:                               return "python"   # ETL / Python / SQL content
    if "java" in cat or "backend" in cat:                    return "java"
    if "python" in cat:                                      return "python"
    if "data analyst" in cat:                                return "data_analyst"
    if "data scientist" in cat:                              return "data_scientist"
    if "ai" in cat or "ml" in cat:                           return "ai_ml"
    if "production support" in cat or "prod support" in cat:
        return "sre_devops" if re.search(r"platform engineer|dev[ -]?(?:sec)?[ -]?ops\b", title) else "prod_support"
    if "it support" in cat or "it " in cat:                  return "it_support"
    if "support" in cat:                                     return "prod_support"
    if "full stack" in cat:
        return "full_stack" if _A_DEVELOPER.search(title) else next((r for r, rx in _BY_TITLE if rx.search(title)), "full_stack")
    return "java"

def slug(text):
    text = re.sub(r"[^a-z0-9\s]", "", text.lower().strip())
    return re.sub(r"\s+", "_", text)[:40]

# ═══════════════════════════════════════════════════════════════════
# NAMES THAT MUST NOT BE ON A RESUME
# ═══════════════════════════════════════════════════════════════════
# Telling the model isn't enough. On 2026-12-26 a number of unsent resumes
# claimed work for the company they were written for ("managing the Meta
# production fleet", "NetApp's storage operating system"), copied out of the ad.
# So the names are taken out of the ad before the model reads it, and its answer
# is checked.

# Never on any resume, whatever the ad says.
_NEVER_NAMED = r"\b(?i:accenture)\b"
_PLATFORMS = (r"(?:\b(?:Meta|META)\b(?!-|\s+(?:tags?|descriptions?|data|analys[ei]s|learning|programming|model\w*)\b)"
             r"|\b(?i:facebook|instagram|whatsapp|oculus)\b)")
_PLATFORMS = rf"{_PLATFORMS}(?:(?:\s*[,/&]\s*|\s+)(?:(?:and|or)\s+)?{_PLATFORMS})*"      # "Facebook, Instagram and WhatsApp"
_PRODUCTS = [                 # product names, and what they turn into
    (r"\b(?:Meta|Oculus)\s+(?:Quest|Rift)\b(?:\s+(?:\d\w?|Pro)\b)?", "VR headset"),
    (r"\b(?i:meta|facebook|instagram)(?:\s*(?:,|/|&|and)\s*(?i:meta|facebook|instagram))*\s+(?i:ads?)\b(?:\s+(?i:manager)\b)?",
     "social media ads"),
    (r"(?:\bAWS\s+)?\bEuropean Sovereign Cloud\b", "sovereign cloud"),      # new in 2026: he can't have run it at HCL
]

# Companies whose name is also a technology he can list as a skill. The name may
# stay, but not as a place he worked at or for ("across Amazon", "Cisco's portfolio").
_ALSO_A_TECHNOLOGY = {
    "adobe", "amazon", "amazon web services", "apple", "atlassian", "autodesk", "aws", "cisco", "citrix",
    "cloudflare", "confluent", "crowdstrike", "databricks", "datadog", "docker", "dynatrace", "elastic",
    "fortinet", "genesys", "github", "gitlab", "google", "google cloud", "grafana", "hashicorp", "honeycomb", "ibm", "jamf",
    "microsoft", "mongodb", "mulesoft", "new relic", "nvidia", "okta", "openai", "oracle", "palo alto networks", "qlik",
    "red hat", "redis", "salesforce", "sap", "sas", "servicenow", "snowflake", "splunk", "tableau", "twilio",
    "uipath", "unity", "vmware", "workday", "zendesk",
}
# Of these he has used some himself: at Oracle, "Oracle" may stand in his skills. At Cisco, "Cisco" may not.
_HIS_OWN_TOOL = {n for n in _ALSO_A_TECHNOLOGY if re.search(rf"(?i)\b{re.escape(n)}\b", HARI_PROFILE)}
# Words that say nothing about which company it is ("IT Solutions Ltd" is not "IT").
_TOO_GENERAL = set("""ai it hr data digital cloud software tech technology technologies global smart core next web
    mobile security network networks system systems solutions services service recruitment engineering health
    healthcare energy finance financial group irish ireland dublin cork galway limerick european europe american
    british national international university college institute bank trinity north south east west first new
    general united public central city consulting talent people partners life science sciences medical pharma
    research business manufacturing payments risk controls information resources search""".split())
_COMPANY_FORM = re.compile(
    r"(?i)[\s,.&]+(?:ltd|limited|inc|plc|llc|llp|gmbh|ag|dac|group|holdings?|ireland|uk|emea|europe|international|"
    r"global|corporation|corp|company|co|technologies|technology|solutions|services|systems|recruitment)\.?$")
_JOINING_WORD = (r"(?:and|or|to|for|in|on|of|with|by|as|at|from|into|across|using|via|through|is|are|was|were|has|"
                 r"have|had|will|can|may|that|which|who|while|after|before|we|you|our|your|the|a|an|it|its|not|"
                 r"but|so|if|when|where)\b")
_ARTICLE = r"(?:\b(?:[Tt]he|[Aa]n?)\s+)?"


def _is_ordinary_word(name, ad):
    """"Three" or "Toast": a name that can also be a normal word in this ad."""
    return name != name.lower() and bool(re.search(
        rf"(?<![\w.@/-]){re.escape(name.lower())}(?![\w@-]|\.\w)", f"{HARI_PROFILE}\n{ad}"))


def _company_names(company, ad):
    """Every way the ad may write the hiring company's name, longest first."""
    base = re.split(r"\s*[(|]|\s+[-–—]\s+|\s+in\s+the\s+|\s+formerly\s+", company.strip())[0].strip(" ,.&")
    short = base
    while _COMPANY_FORM.search(short) and _COMPANY_FORM.sub("", short).strip(" ,.&"):
        short = _COMPANY_FORM.sub("", short).strip(" ,.&")
    short = re.sub(r"\.(?:com|io|ai|ie|net|org)$", "", re.sub(r"^(?i:the)\s+", "", short))
    names = [base, short, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", short)]
    if short.lower().startswith("jpmorgan"):
        names += ["JPMorgan", "J.P. Morgan", "JP Morgan"]
    # "Lockton Re" is often just "Lockton" in the ad.
    words = short.split()
    for k in range(1, len(words)):
        part = " ".join(words[:k])
        if part.isupper() and len(part) < 4:
            continue                       # too short to be sure: "Arista EOS" at EOS IT
        if part.lower() in _ALSO_A_TECHNOLOGY:
            names.append(part)
        elif words[k - 1][0].isupper() and not (k == 1 and _is_ordinary_word(part, ad)):
            alone = re.findall(rf"\b{re.escape(part)}\b(?!\s+{re.escape(words[k])})", ad)
            if len(alone) >= (2 if k == 1 else 1):
                names.append(part)
    names = {n for n in names if len(n) > 1 and n.lower() not in _TOO_GENERAL}
    # "Irish Manufacturing Research (IMR)", and its teams: "Lockton Re Capital Markets (LRCM)".
    # The name has to be part of the initials: Amazon's "Relational Database Service (RDS)" is a product.
    for phrase, letters in re.findall(r"((?:[A-Z][\w&.'-]*\s+(?:(?:of|and|for|the|&)\s+)?){2,7})\(([A-Z]{2,6})\)",
                                      f"{company}\n{ad}"):
        whole = re.search("(?i)" + ".*?".join(rf"\b{c}" for c in letters) + r"\S*\s*$", phrase)
        if whole and any(whole.group(0).lower().startswith(n.lower()) for n in names) and (
                letters == "AWS" or not any(n.lower() in _ALSO_A_TECHNOLOGY for n in names)):
            names = names | {letters}
    return sorted(names, key=len, reverse=True)


def _other_organisations(company, ad):
    """Organisations the ad keeps talking about besides the hiring company, such as Amazon, the
    customer in an ad of Cisco's. He hasn't worked there either."""
    own, uses = {n.lower() for n in _company_names(company, ad)}, collections.Counter()
    name = r"([A-Z][\w&-]+(?: [A-Z][\w&-]+){0,2})"
    for m in re.finditer(rf"\b{name}['’]s\b|\b(?:at|within|inside|across|join|for) {name}\b", ad):
        uses[m.group(1) or m.group(2)] += 2 if m.group(1) else 1
    return [n for n, k in uses.items()
            if k >= 3 and len(re.findall(rf"\b{re.escape(n)}\b", ad)) >= 4 and not own & {n.lower(), n.split()[0].lower()}
            and not (n.isupper() and len(n) < 4) and n.split()[0] not in _his_capitals() and n.lower() not in _TOO_GENERAL
            and not _A_TOOL.search(n) and not _is_ordinary_word(n, ad)]


# Style rules 1 and 5 of the prompt. "Event-driven" and "test-driven" are techniques, not buzzwords.
_BANNED = re.compile(
    r"(?i)\b(?:spearhead(?:ed|ing|s)?|leverag(?:ed?|es|ing)|utili[sz](?:ed?|es|ing)|testament|revolutioni[sz](?:ed?|es|ing)|foster(?:ed|ing|s)?"
    r"|dynamic(?:ally)?(?! (?:programming|routing|sql|dns|host|analysis|(?:application )?security)\b)|robust(?:ly|ness)?|cutting[- ]edge|proven track record"
    r"|(?<!event[- ])(?<!test[- ])(?<!domain[- ])(?<!behaviour[- ])(?<!behavior[- ])driven"
    r"|(?-i:SWIFT)|MT ?103|MT/MX|ISO ?20022|SEPA|PSD2|open banking|tokeni[sz]ation|cross-border payments|instant payments|BFSI)\b")


class _Unclean(Exception):
    """An answer that names the hiring company or uses a banned word."""


class FailedQA(RuntimeError):
    """The second answer did so as well."""


class ForbiddenNames:
    """The names one resume must not contain: the confidential ones and the hiring company's."""

    def __init__(self, company, ad=""):
        self.blocked, self.limited = [], []
        # He really did work at HCL, so that name stays when HCL is hiring.
        for name in [] if "hcl" in company.lower() else _company_names(company, ad):
            rx = r"\s+".join(map(re.escape, name.split()))
            if " " not in name:
                rx = "|".join({rx, rx.upper(), rx.capitalize() if len(name) > 3 and name.isupper() else rx})
            elif not all(w.lower() in _TOO_GENERAL for w in name.split()):
                rx = f"(?i:{rx})"          # "LOCKTON RE" too, but "global payments" isn't Global Payments
            rx = rf"(?<![\w@/.])(?:{rx})(?![\w@]|\.(?:com|io|ai|ie|net|org|co)\b)"
            unclear = name.lower() in _HIS_OWN_TOOL or (" " not in name and _is_ordinary_word(name, ad))
            (self.limited if unclear else self.blocked).append(rx)
        self.blocked = [(rx, "the company") for rx in self.blocked + [_NEVER_NAMED]] + [(_PLATFORMS, "a large-scale online platform")]
        self.others  = [rf"\b{re.escape(n)}\b" for n in _other_organisations(company, ad)]

    @staticmethod
    def _as_an_employer(rx):
        return [(rf"{_ARTICLE}{rx}['’]s\b", "the company's"),
                (rf"\b((?i:at|inside|join|joined|joining|across|within|throughout)\s+){rx}(?=\s*(?:$|[.,;:!?)])|\s+{_JOINING_WORD})", r"\1the company"),
                (rf"\b((?i:internal)\s+){rx}\s+(?=[A-Za-z])", r"\1"),
                (rf"{rx}\s+(?=(?i:products|product (?:teams?|engineering)|(?:service )?teams?|business units?|customers?|clients?|engineering|engineers?|portfolio|"
                 r"employees|staff|stakeholders?|partners?|offices?|technicians?|data cent(?:er|re)s?)\b)", "")]

    def find(self, *parts):
        """The forbidden names in these texts, each with a few words around it."""
        return self._where([rx for rx, _ in self.blocked]
                           + [r for rx in self.limited for r, _ in self._as_an_employer(rx)], parts)

    def to_rewrite(self, *parts):
        """The same, plus what an answer says about "the company": that is the ad
        talking about itself ("shaping the roadmap of the company's AI products")."""
        return self.find(*parts) + self._where([r"(?i)\b(?:the|this|hiring) company\b"], parts)

    def check(self, lines, skills):
        """The last check before the PDF: raises _Unclean if bullets, projects or skills name the
        hiring company or another organisation from the ad, or use a banned word."""
        items = [i for s in skills for i in _items(s)[1]]
        found = (self.to_rewrite(*lines, *skills) + self._where([*self.others, _BANNED], lines)
                 + self._where([_BANNED], skills) + [i for i in items if any(re.fullmatch(rx, i) for rx in self.others)])
        if found:
            raise _Unclean("; ".join(f'"{f}"' for f in dict.fromkeys(found)))

    @staticmethod
    def _where(rules, parts):
        texts = [re.sub(r"</?b>", "", t) for t in parts]
        return [t[max(0, m.start() - 25): m.end() + 25].strip() for t in texts for rx in rules for m in re.finditer(rx, t)]

    def take_out(self, text):
        """The same text without the names, still readable."""
        for rx, words in _PRODUCTS:
            text = re.sub(rx, words, text)
        for rx, words in self.blocked:
            text = re.sub(rf"<b>\s*({rx}(?:['’]s)?)\s*</b>", r"\1", text)
            text = re.sub(rf"{_ARTICLE}{rx}['’]s\b", f"{words}'s", text)
            # "the Meta production fleet" → "the production fleet", "a Meta engineer" → "an engineer"
            text = re.sub(rf"\b([Aa])n?\s+{rx}\s+(?!{_JOINING_WORD})(?=([A-Za-z]))",
                          lambda m: m.group(1) + ("n " if m.group(2) in "aeiouAEIOU" else " "), text)
            text = re.sub(rf"{rx}\s+(?!{_JOINING_WORD})(?=[A-Za-z])", "", text)
            text = re.sub(rf"{_ARTICLE}{rx}", words, text)
        for rx in self.limited:
            for use, words in self._as_an_employer(rx):
                text = re.sub(use, words, text)
        return text

    def clean_ad(self, ad):
        """The ad without the names. Bold tags go first: one ad had "Telny</b>x"."""
        return self.take_out(re.sub(r"</?(?:b|strong|i|em|u|span)\b[^>]*>", "", ad))

    def clean_skills(self, lines):
        """Skill lines without the items that name them."""
        out = []
        for line in lines:
            if self.find(line):
                head, dash, items = line.partition("–")
                items = [i for i in re.split(r",\s*", items.strip().rstrip(".")) if i and not self.find(i)]
                if not items:
                    continue
                line = f"{self.take_out(head)}{dash}  {', '.join(items)}."
            out.append(line)
        return out


_SECOND_LOOK = """You check a resume before it goes to {company}.

The candidate has NEVER worked at {company}. All of this was done at HCL Technologies, an IT services firm, for banks and other enterprise clients, or in his own projects.

Read each line as a recruiter at {company} would. A line is WRONG only if it reads as work done inside {company}:
- building, running, testing, supporting or improving one of {company}'s own products, services, platforms, data centres or internal tools, even when the line doesn't name {company}
- contributing to an open-source project that {company} runs
- working with, or being trained by, {company}'s teams, engineers or technicians
- selling {company}'s products or supporting {company}'s customers
- a title with a remark such as "({company} context)"
Wrong at Amazon: "Contributed to a new AWS Simple Email Service backend", "Reviewed code within the Direct Connect service", "Shipped new DynamoDB features".

Using {company}'s products as a tool is FINE, and those lines must stay exactly as they are: the recruiter is looking for them. General work is fine too.
Fine at Amazon: "Containerized services with Docker and deployed them to AWS EC2", "Processed files in S3 with AWS Lambda", "Monitored services with AWS CloudWatch", "Built a high-volume email delivery service in Java".

Most resumes have 0 to 5 wrong lines. For each WRONG line, first say in a few words what makes it inside work, then rewrite it: the same kind of work, skills and length, in general terms that no longer point to {company}'s own product ("Reviewed code for a private network connectivity service"). Keep the tools he used, such as AWS EC2 or S3, and the <b> tags. Never write "the company".

LINES:
{lines}

Answer with JSON only: {{"rewrite": [{{"line": 3, "why": "reviews code of their Direct Connect service", "text": "the new line"}}]}}, or {{"rewrite": []}} if no line is wrong."""

# "deployed them to AWS EC2": a tool he used, which an Amazon recruiter should see.
_AWS_AS_A_TOOL = re.compile(
    r"\b(?:to|on|onto|with|using|via|from|into|in)\s+(?:an?\s+|the\s+)?(?:AWS|Amazon)"
    r"(?:\s+(?:EC2|S3|EKS|ECS|Lambda|CloudWatch|CloudFormation|SQS|SNS|RDS|DynamoDB|IAM|VPC|Glue|Athena|Redshift|Kinesis|SageMaker)\b"
    r"(?!\s+(?:runtimes?|platforms?|service|teams?|ecosystem|control|backend|features?|components?)\b)|(?=\s*(?:[,.;]|$)))")


def _second_look(client, company, lines):
    """For Amazon, MongoDB and the like. Their names are also skills, so ForbiddenNames can't tell
    "deployed to AWS" from "built a new AWS service", and "within the Direct Connect service" names
    no company at all. The model reads its answer again and rewrites the lines only an insider
    could have written. If that fails, the answer stays as it is."""
    texts   = [l["text"] for l in lines]
    prompt  = _SECOND_LOOK.format(company=company, lines="\n".join(f"{n}. {t}" for n, t in enumerate(texts, 1)))
    changed = _rewrite_lines(client, prompt, texts, keep=lambda old, new: (
        "AWS" not in new and bool(_AWS_AS_A_TOOL.search(re.sub(r"</?b>", "", old)))))
    for line, text in zip(lines, texts):
        line["text"] = text
    if changed:
        print(f"     second look: {changed} line(s) put in general terms")


# ═══════════════════════════════════════════════════════════════════
# WHAT HE CAN BACK UP
# ═══════════════════════════════════════════════════════════════════
# Hari's rule since 2026-12-26: experience bullets claim only work his profile
# backs up, and the ad's other keywords go in Skills only. Until then most
# unsent resumes claimed tools or work he hasn't done (Kubernetes at HCL, phone
# services in Elixir, replacing motherboards) or figures nobody measured ("40%
# faster"). The prompt asks for this, and the code below checks the answer.
#
# He learns or mentions something new? Add it to HARI_PROFILE and to R1/R2 in
# the prompt, and take it off these lists.

# Named in ads, not in his profile. Upper and lower case both count.
_OTHER_TRADES = """
mechanical, electrical, commissioning, batch record, patient, break/fix, server rack, racks, cooling, trading, underwriting, payroll,
procurement, tax return, regulatory return, marketing campaign, sales target, student, hospital, logistics, warehouse management, warehouse operation, vehicle, aircraft,
satellite, semiconductor, insurance claim, manufacturing, shop floor, production line, supply chain,
"""
_SKILLS_ONLY = """
kubernetes, kubectl, k8s, k3s, eks, ecs, ecr, aks, gke, fargate, openshift, rancher, terraform, opentofu, pulumi,
cloudformation, aws cdk, ansible, saltstack, argocd, argo cd, gitops, infrastructure as code, iac, service mesh, istio,
linkerd, hashicorp, vagrant, podman, containerd, docker swarm, vmware, vsphere, vcenter, esxi, hyper-v, proxmox, nutanix,
openstack, citrix, azure, gcp, google cloud, cloud run, pub/sub, firebase, firestore, heroku, netlify, cloudflare,
rds, dynamodb, redshift, aws glue, kinesis, sqs, sns, eventbridge, step functions, aws api gateway, amazon api gateway,
route 53, cloudfront, elastic beanstalk, elasticache, iam, vpc, cloudtrail, guardduty, secrets manager, sagemaker,
gitlab, bitbucket, circleci, teamcity, octopus deploy, spinnaker, artifactory, sonarqube,
grafana, prometheus, datadog, new relic, pagerduty, opsgenie, elk, elasticsearch, logstash, kibana, opensearch,
opentelemetry, jaeger, nagios, zabbix, solarwinds, appdynamics, slo, sli, error budget, chaos engineering, itil,
kafka, rabbitmq, activemq, ibm mq, redis, memcached, mongodb, cassandra, couchbase, cosmos db, cosmosdb, neo4j, mariadb,
db2, sql server, t-sql, mssql, nosql, snowflake, databricks, bigquery, microsoft fabric, delta lake, data lake, lakehouse,
clickhouse, teradata, hadoop, hdfs, pyspark, apache spark, apache flink, apache beam, apache hive, airflow, dagster, dbt,
fivetran, informatica, talend, ssis, ssrs, ssas, qlik, qlikview, qlik sense, microstrategy, alteryx, spss, collibra,
ai, genai, llm, large language model, rag, retrieval augmented, vector database, vector store, vector search, vector db,
vector index, vector indices, embeddings, pinecone, weaviate, faiss, pgvector, langchain, langgraph, llamaindex, openai,
chatgpt, gpt-4, gpt, anthropic, hugging face, huggingface, bert, fine-tune, fine-tuned, fine-tuning, prompt engineering,
prompt template, agentic, autonomous agent, model context protocol, mcp, pytorch, tensorflow, keras, xgboost, lightgbm,
catboost, mlflow, kubeflow, mlops, feature store, computer vision, opencv, deep learning, neural network,
reinforcement learning, spacy, nltk, nlp, natural language processing, cuda, gpu,
c++, c#, golang, ruby on rails, php, laravel, scala, kotlin, swiftui, objective-c, perl, elixir, erlang, haskell, clojure,
matlab, simulink, vba, flutter, react native, cobol, abap, solidity, verilog, vhdl, systemverilog, powershell, node.js,
nodejs, express.js, nestjs, next.js, nextjs, vue, vue.js, svelte, redux, ngrx, rxjs, tailwind, storybook, webpack, three.js,
graphql, grpc, websocket, protobuf, django, celery, sqlalchemy, asp.net, .net core, entity framework, blazor,
spring security, spring batch, webflux, quarkus, micronaut, apache camel, weblogic, websphere, jboss, liquibase, flyway,
testcontainers, android, ios, xcode,
selenium, playwright, cypress, jest, cucumber, testng, robot framework, appium, jmeter, gatling, soapui, tdd,
test-driven, bdd, behaviour-driven, behavior-driven, react testing library, vitest, testrail,
active directory, entra, entra id, group policy, intune, sccm, jamf, autopilot, exchange online, microsoft exchange, office 365,
microsoft 365, o365, m365, sharepoint, onedrive, microsoft teams, power automate, power apps, powerapps, power platform,
dataverse, copilot, dynamics 365, windows server, windows 10, windows 11, macos, mobile device management, okta, vdi,
tcp/ip, dns, dhcp, vpn, vlan, bgp, ospf, mpls, sd-wan, lan, wan, lan/wan, wi-fi, wireless, ethernet, ipsec, cisco, juniper, arista,
fortinet, palo alto, firewall, router, network switch, wireshark, packet capture, siem, edr, xdr, crowdstrike, qualys, nessus,
snyk, sast, dast, penetration test, penetration testing, pen testing, vulnerability scan, vulnerability scanning,
vulnerability scanner, vulnerability assessment, vulnerability management, threat hunting, threat modelling, threat modeling,
threat intelligence, mitre, cve, owasp, zero trust, saml, sso, single sign-on, mfa, multi-factor authentication, oauth, oauth2,
oidc, keycloak, ldap, kerberos, rbac, role-based access, least-privilege, iso 27001, nist, soc 2, pci dss, hipaa, sox, nis2,
salesforce, netsuite, hubspot, zendesk, guidewire, murex, temenos, shopify, wordpress, drupal, mulesoft, uipath,
blue prism, robotic process automation, rpa, veeva,
hardware, firmware, motherboard, fpga, asic, rtos, jtag, uart, i2c, can bus, modbus, opc ua, plc, scada, hmi, codesys, siemens,
rockwell, allen-bradley, aveva, labview, autocad, solidworks, revit, pcb, oscilloscope, bios, uefi, kernel, hypervisor,
device driver, bootloader, microcontroller, embedded system, embedded software, embedded linux, embedded device,
embedded c, embedded firmware, embedded platform, embedded application, embedded controller, robot, robotic, robotics, lidar, unreal engine,
opengl, vulkan, shader, hvac, soldering, cabling, telephony, voip, sip trunk, pbx, sensor, equipment, laptop, printer, workstation,
peripheral, data centre, data center, datacentre, datacenter, server rack, fleet,
gxp, gmp, gamp, 21 cfr, annex 11, computer system validation, lims, clinical, pharmacovigilance, medical device, iso 13485, iso 9001,
hpra, laboratory, anti-money laundering, aml, kyc, mifid, actuarial,
mentored, mentoring, mentor, coached, line-managed, pre-sales, presales, post-sales, sales team, sales engineer
"""
# Also ordinary words or short codes, so only as written here.
_SKILLS_ONLY_AS_WRITTEN = """
Go, Rust, Ruby, Swift, Helm, Flux, Vault, Consul, Chef, Puppet, Packer, Envoy, Aurora, Athena, Glue, Bedrock, Lex, Outposts,
Spark, Flink, Hive, Presto, Trino, Looker, SAS, Fabric, Synapse, Purview, Unity, Unreal, ROS, SAP, HANA, Pega, Workday, Defender, Sentinel,
Claude, Gemini, Cursor, SOC, SPI, RTL, UVM, MES, DCS, BMC, CAPA, HIL, Qt, Jenkins X, Dart, Julia, Electron, Loki, Sentry, Wiz, Tines
"""
# From his MSc or his own projects: fine in Projects, not as work at HCL.
_PROJECTS_ONLY = """
power bi, dax, power query, tableau, rstudio, scikit-learn, sklearn, machine learning, ml, classifier, predictive model,
classification model, regression model, model training, a/b test, a/b testing, hypothesis test, hypothesis testing,
spring cloud, openfeign, feign, jwt, circuit breaker, docker compose, github actions, fastapi, flask
"""


def _any_of(names):
    """A pattern for a list of names: spaces and hyphens are interchangeable, a plural counts too."""
    words = [w.strip() for w in names.replace("\n", " ").split(",") if w.strip()]
    return "(?:" + "|".join(re.sub(r"\\ |\\-", r"[\\s-]?", re.escape(w)) for w in sorted(words, key=len, reverse=True)) + r")(?:'?s|es)?"


_NOT_HIS = re.compile(rf"(?<!\w)(?:(?i:{_any_of(_SKILLS_ONLY + ',' + _OTHER_TRADES)})|{_any_of(_SKILLS_ONLY_AS_WRITTEN)})(?![\w+#]|-?[Ll]ive\b)"
                      r"|(?<!\w)C(?=/C\+\+|, C\+\+| and C\+\+| code\b| programming\b)")
_NOT_AT_HCL = re.compile(rf"(?i)(?<!\w)(?:{_any_of(_PROJECTS_ONLY)}|(?:trained|training)\b[^.;]*\bmodels?)(?!\w)")

# The tools an ad can ask for, his and others. Words that are also plain English count only as written here.
_ELSEWHERE = re.sub(r"(?s)hardware, firmware, mother.*", "", _SKILLS_ONLY).replace("\nai, ", "\n").replace(" anthropic,", "").replace(" agentic,", "") + "," + _PROJECTS_ONLY.replace(" ml,", "")
_HIS_TOOLS = (r"C\+\+|C#|(?:asp)?\.net(?: core)?|java|spring boot|hibernate|jpa|junit|mockito|maven|gradle|python|pandas|numpy|sql|postgresql|postgres|mysql|angular|javascript|typescript|html5?|css3?|aws|ec2|cloudwatch|docker|jenkins|linux|unix|bash"
              r"|splunk|dynatrace|servicenow|jira|confluence|microservices|ci/cd|kanban|etl|distributed systems|data modell?ing|data warehous(?:e|ing)|unit testing|object-oriented programming|event-driven architecture"
              r"|incident management|change management|problem management")
_A_TOOL = re.compile(rf"(?<![\w-])(?:(?i:{_any_of(_ELSEWHERE)}|{_HIS_TOOLS})|{_any_of(_SKILLS_ONLY_AS_WRITTEN)}|React(?:\.js)?|Excel|Spring|Oracle|Git(?:Hub)?|REST(?:ful)? APIs?|S3|Agile|Scrum)(?![\w+#]|-(?!(?:based|powered|driven|native|enabled|related|hosted|managed|backed|compatible|first)\b))")

# Numbers that are part of a name. Any other number is a figure nobody measured.
_NOT_A_FIGURE = re.compile(
    r"(?i)\bP[0-4](?:\s?(?:/|and|&)\s?P?[0-4])*\b|\b(?:EC2|S3|H2|Log4j2?|UTF-8|SHA-?256|24/7|24x7|B2B|B2C|F1|C4|OAuth ?2(?:\.0)?)\b"
    r"|\b(?:Java|JDK|Python|Angular|React|Spring(?: Boot)?|HTML|CSS|ES|Oracle|PostgreSQL|MySQL|HTTP/?|Web|Office|Windows|Dynamics|ISO|IPv|\.NET)\s?-?\d[\d.x]*(?:/\d[\d.]*)*"
    r"|\b(?:tier|level|line|phase|stage|L|T)\s?-?\d(?:\s?(?:/|and|&|-|to)\s?L?\d)*\b|\b(?:1st|2nd|3rd)\b")
_FIGURE = re.compile(
    r"(?i)[~≈$€£]?\d[\d,.]*(?:\s?(?:%|\+|percent|[a-zA-Z]+(?:/[a-zA-Z]+)?))?|\bper ?cent\b|\b(?:dozens|hundreds|thousands|millions) of\b"
    r"|\b(?:two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|fifty)(?=(?:[\s-]\w+){0,2}[\s-](?:engineers?|developers?|analysts?|"
    r"customers?|clients?|teams?|people|person|members?|users|countries|hours?|minutes?|days?|months?|juniors?)\b)|\bteam of (?:two|three|four|five|six|seven|eight|nine|ten|twelve)\b"
    r"|\b(?:by|in) half\b|\b(?:by|to) (?:almost |nearly |over |about )?(?:a|one|two) (?:third|quarter|fifth)s?\b|\b(?:halv|doubl|tripl)(?:ed|ing)\b"
    r"|\b(?:twice|three times) (?:as|the)\b|\b(?:two|three|five|ten)-?fold\b")

# Capitals that are not the name of a tool he'd have to know.
_PLAIN_CAPITALS = set("""API APIs REST RESTful HTTP HTTPS JSON XML YAML CSV PDF UI UX QA UAT KPI KPIs SLA SLAs CI CD ETL ELT BI IT HR OOP
CRUD RCA RCAs SOP SOPs FAQ FAQs JVM JDBC ORM DTO MVC EDA AUC ROC GitHub JavaScript IntelliJ CTE CTEs EU UK US USA EMEA APAC SaaS SDK SDKs CLI IDE URL OS
CPU DB ID IDs PR PRs MTTR MTTD POC PoC MVP GDPR DBA TFS NCI PoCs OK SME SMEs B2B B2C ISO R&D DevOps DataOps PMO MI OLA OLAs SOW
ITSM SOLID OLTP RDBMS HTML5 CSS3 ES6 PyTest JEE J2EE ICT NoOps WIP""".split())


def _tool_names(text):
    """Words written like the name of a tool: CODESYS, GitLab, S7-1500."""
    return set(re.findall(r"\b(?:[A-Z]{2,}[A-Za-z0-9]*|[A-Z][a-z0-9]+[A-Z]\w*)\b", text))


_KNOWN_CAPITALS = {w.lower() for w in _PLAIN_CAPITALS | _tool_names(HARI_PROFILE)}


# "for the Central Bank of Ireland", "in Azure Data Factory": two capitals or more in mid-sentence.
_A_NAME = re.compile(r"(?<=[a-z0-9,;(] )[A-Z][a-z]+(?:(?: (?:of|the|for|and) | |/)[A-Z][a-zA-Z]+)+")


@functools.lru_cache(maxsize=1)
def _his_capitals():
    lines = [HARI_PROFILE, *MORE_WORK, *(b for c in CONTENT.values() for b in c["bullets"]), *(t for title, bl in _every_project() for t in (title, *bl))]
    return set(re.findall(r"[A-Z]\w+", " ".join(lines))) | set("""User Acceptance Testing Root Cause Analysis Service Level Agreement
Agreements Quality Assurance Standard Operating Procedure Procedures Business Analyst Analysts Operations Dockerfiles Data Pipeline Pipelines
RESTful Shell Hooks Context Database Databases Product Owner Owners Unit Integration Test Tests Life Cycle Software Development Object Oriented""".split())


def _cannot_back_up(line, project=False, ad=""):
    """The words in this line that he couldn't back up in an interview."""
    text  = re.sub(r"</?b>", "", line)
    found = [m.group(0) for m in _NOT_HIS.finditer(text)]
    if not project:
        found += [m.group(0) for m in _NOT_AT_HCL.finditer(text)]
    found += [f for f in (m.group(0).strip(" .,") for m in _FIGURE.finditer(_NOT_A_FIGURE.sub(" ", text))) if f not in HARI_PROFILE]
    found += sorted(w for w in _tool_names(text) & _tool_names(ad) if w.lower() not in _KNOWN_CAPITALS)
    found += [m.group(0) for m in _A_NAME.finditer(text) if set(re.findall(r"[A-Z]\w+", m.group(0))) - _his_capitals()]
    return list(dict.fromkeys(found))


# Office English that a true line may borrow from an ad without borrowing the ad's work.
_EVERYDAY = """ability able accept accessible accuracy accurate achieve across active activity adapt additional address align alignment
allow also analytical analyse analyze another application apply approach appropriate area arrange around aspect assist assistance associated
availability available background backend back-end become benefit best beyond broad bring build capability capacity carry challenge
change channel clear client close code collaborate collaborative colleague common communicate communication complete complex component
comprehensive computer condition confident connect consider consistent consistency contact continue continuous contribute coordinate core
correct cost coverage create critical current customer cycle daily debug deliver delivery demand department depend describe design detail
detailed determine develop digital direct documentation effective efficiency efficient effort enable end-to-end engage engineer engineering
enhance enhancement ensure environment essential establish event existing expert explain extend extensive facilitate fast feature feedback
financial focus follow form foundation framework frontend front-end full function functional functionality further future general generate
global goal good group guidance guide handle help high high-quality identify impact implement implementation important improve improvement
include independent influence inform information infrastructure initial initiative innovation input insight integrate integration integrity
interact interaction interface internal interpret introduce issue keep knowledge large large-scale latest level lifecycle line local long
long-term maintain maintainable maintenance make manage many market meet method methodology modern move multiple necessary need network new
objective offer ongoing online operate operational optimisation optimise optimization optimize order organisation organise organization
outcome output overall ownership part participate partner people perform performance plan platform portfolio positive possible potential
practical practice prepare prevent primary principle prioritise prioritize priority proactive problem problem-solving procedure process
produce product professional progress proper provide purpose quality range rapid ready real real-time real-world receive recent recommend
recommendation reduce relevant reliability reliable remote require requirement resilience resilient resolution resolve resource respond
responsibility responsible review role root-cause same scalability scalable scale scope secure security select sense service
session set setup share similar simple single small smooth software solid solution solve specific specification stability stable staff
stage standard strategy strength strengthen strong structure subject successful suggest suitable summary support system target task
team technical technique technology think throughout timely together tool top track traditional transform transformation troubleshoot
troubleshooting typical understand update upgrade usable use user valuable value various verify version visibility volume weekly well wide
work workflow workload write written"""


_FILLER = set("""about after against also among another away because been before being between both during each either even ever every from have here into itself just less like
many more most much must never next once only other over same several should since some such than that their them then there these they this those through
under until upon very were what when where which while whom whose will with within without would your""".split())


def _stems(text):
    """The words of a text, cut to a rough stem, so that "monitoring" and "monitors" count as one."""
    out = []
    for w in re.findall(r"[a-z][a-z'-]{3,}", re.sub(r"</?b>|&\w+;", " ", text).lower()):
        if w in _FILLER:
            continue
        w = re.sub(r"(?:ies|ied)$", "y", re.sub(r"(?:ing|ed|es|s|e|ly|ions?)$", "", w)) if len(w) > 4 else w
        out.append(w)
    return out


def _words(text):
    return set(_stems(text))


@functools.lru_cache(maxsize=1)
def _his_words():
    everything = [*(c for c in CONTENT.values()), TS_STATIC, {"bullets": MORE_WORK, "projects": MORE_PROJECTS}]
    lines      = [b for c in everything for k in ("bullets", "hcl_java", "hcl_prod") for b in c.get(k, [])]
    lines     += [t for c in everything for title, bl in c["projects"] for t in (title, *bl)]
    return frozenset(_words(" ".join([HARI_PROFILE, _EVERYDAY, *lines])))


@functools.lru_cache(maxsize=4)
def _ad_words(ad):
    return frozenset(_words(ad))


def _borrowed_from_ad(line, ad):
    """Words the line shares with the ad and with nothing he has done."""
    return sorted((_words(line) & _ad_words(ad)) - _his_words())


def _says_the_same(a, b, share=0.6):
    a, b = _words(a), _words(b)
    return len(a & b) > share * min(len(a), len(b)) if a and b else False


def _nothing_alike(text, true):
    return len(_words(text) & _words(true)) < min(3, len(_words(true)) // 2)


# Words that only make work sound bigger.
_SOUNDS_BIG = re.compile(r"(?i)\b(?:ensur\w+|enabl(?:ed|es|ing)|facilitat\w+|contribut\w+|demonstrat\w+|showcas\w+|leverag\w+|utili[sz]\w+|harness\w+|streamlin\w+|enhanc\w+|foster\w*|spearhead\w*|architected|engineered|constructed|crafted"
                         r"|orchestrat\w+|transform(?:ed|ing)|empower\w+|robust|seamless\w*|comprehensive\w*|efficient(?:ly)?|efficiency|effective(?:ly)?|strategic\w*|crucial|vital|pivotal|critical|innovative|scalable|dynamic\w*"
                         r"|high-quality|high-performance|diverse|advanced|cutting-edge|mirroring|aligning|adhering|driving|delivering|assisting|end-to-end)\b")


def _says_more(text, true, ad):
    """What a line adds to its true line: big words, a word that only the ad has, or a clause."""
    plain = lambda x: re.sub(r"</?b>", "", x)
    more  = [m.group(0).lower() for m in _SOUNDS_BIG.finditer(plain(text)) if m.group(0).lower() not in plain(true).lower()]
    more += [w for w in _borrowed_from_ad(text, ad) if w not in _words(true)]
    if len(plain(text)) > 1.3 * len(plain(true)) + 25:
        more.append("a clause that isn't in the TRUE line")
    return more


def _what_is_wrong(line, others, ad):
    """Why a line can't stay as it is: [] if it can."""
    text     = line["text"]
    why      = _cannot_back_up(text, project=not line["hcl"], ad=ad)
    more     = _says_more(text, line["true"], ad)
    if more:
        why.append("says more than its TRUE line (" + ", ".join(more[:6]) + ")")
    if len(re.sub(r"</?b>", "", text)) < (40 if line["project"] else 60):
        why.append("too short")
    if any(_says_the_same(text, o["text"], 0.75) for o in others):
        why.append("repeats another line")
    if _nothing_alike(text, line["true"]):
        why.append("has nothing to do with its TRUE line")
    return why


_BACKED_LOOK = """You check a resume before it is sent. Every line below should be a rewording of something the candidate really did, which stands under it as TRUE. He has to back up every line in the interview.
A line may use other words than its TRUE line, leave parts out or stress something else. It is WRONG if it adds something that is neither in its TRUE line nor in his background:
1. a tool, platform, language, standard or method he hasn't used
2. a task he hasn't done: the duties in the job ad are not his work
3. another client or industry: his work at HCL was for a bank
4. a result or size nobody measured: a percentage, a volume, a number of users, servers, people or hours, money, a model score
His background:
{profile}
{known}
Rewrite every WRONG line: start from its TRUE line, keep the wording that fits the job "{title}", and leave out what was added. 15 to 32 words, one or two <b> tags, a past-tense verb first that no other line starts with. Never mention what he lacks.

{lines}

Answer with JSON only, a verdict for every line and the new text for the wrong ones:
{{"verdicts": ["1 fine", "2 adds Kubernetes"], "rewrite": [{{"line": 2, "text": "the new line"}}]}}"""


def _ask(client, prompt, temperature, system=None):
    """One call to Gemini, which answers in JSON."""
    config = dict(system_instruction=system, response_mime_type="application/json")
    try:
        response = client.models.generate_content(
            model=_model(), contents=prompt, config=_genai_types.GenerateContentConfig(**config, temperature=temperature))
    except Exception as e:
        # From Flash 3.5 on Google ignores the temperature, and says that later models may refuse it.
        if "temperature" not in str(e).lower():
            raise
        response = client.models.generate_content(
            model=_model(), contents=prompt, config=_genai_types.GenerateContentConfig(**config))
    return json.loads((response.text or "").strip())


def _rewrite_lines(client, prompt, texts, keep=lambda old, new: False, temperature=0.2):
    """Asks the model which of these texts are wrong and puts its new ones in place.
    Returns how many changed. If the call fails, the texts stay as they are."""
    for attempt in range(2):
        try:
            changed = 0
            for fix in _ask(client, prompt, temperature)["rewrite"]:
                n, new = fix["line"], fix["text"]
                if (isinstance(n, int) and 1 <= n <= len(texts) and isinstance(new, str)
                        and 0 < len(new.strip()) <= 2 * len(texts[n - 1]) + 60 and not keep(texts[n - 1], new)):
                    texts[n - 1] = _tidy(new)
                    changed += 1
            return changed
        except Exception as e:
            if attempt:
                print(f"  ⚠  second look skipped: {str(e)[:120]}")
            elif "PerDay" not in str(e):
                time.sleep(20 if "RESOURCE_EXHAUSTED" in str(e) else 2)
    return 0


# "…, ensuring data integrity." says nothing he could back up.
_EMPTY_ENDING = re.compile(r"(?:,? and|,)?\s+(?:thereby |thus |while |helping )?(?:(?:ensuring|guaranteeing|facilitating|enhancing|improving|boosting|streamlining|maximi[sz]ing|minimi[sz]ing|enabling|supporting|promoting)\b"
                           r"|to (?:ensure|guarantee|enhance|improve|boost|streamline|facilitate|maintain)\b|for (?:consistent|immediate|efficient|improved|enhanced|better|seamless|reliable|optimal|effective)\b)[^.;:]*(?=[.;]?\s*$)")


def _tidy(text):
    text  = text.strip()
    short = _EMPTY_ENDING.sub("", text)
    text  = short if len(short) >= 60 else text
    return text if text.count("<b>") == text.count("</b>") else re.sub(r"</?b>", "", text)


def _number(said, bank):
    """The entry of the bank that "W12" or "P3" stands for, or None."""
    n = re.search(r"\d+", str(said))
    return bank[int(n.group()) - 1] if n and 1 <= int(n.group()) <= len(bank) else None


def _closest(text, bank):
    return max(bank, key=lambda b: len(_words(b) & _words(text)))


def _read_bullets(answers, bank, count):
    """The model's bullets, each with the true line it came from: [{text, true, hcl, project}]."""
    lines = []
    for a in answers[:count]:
        text, said = (a["text"], a.get("from")) if isinstance(a, dict) else (a, None)
        if text.strip():
            jd = a.get("jd") if isinstance(a, dict) else None
            true = _number(said, bank)
            if not true or _nothing_alike(text, true):
                true = _closest(text, bank)
            lines.append({"text": _tidy(text), "true": true, "hcl": True, "project": "",
                          "jd": jd if isinstance(jd, str) else ""})
    for spare in bank:                             # it wrote too few
        if len(lines) < count and not any(_says_the_same(spare, l["text"]) for l in lines):
            lines.append({"text": spare, "true": spare, "hcl": True, "project": ""})
    return lines


def _read_projects(answers, bank, count):
    """The projects the model picked, in the same form. Titles are always the ones from the bank."""
    lines, picked = [], []
    for a in [*answers[:count], *([{}] * count)]:
        a     = a if isinstance(a, dict) else {}
        left  = [p for p in bank if p[0] not in picked]
        entry = _number(a.get("from"), bank)
        if entry is None and a.get("title"):
            entry = max(left, key=lambda p: len(_words(p[0] + " " + " ".join(p[1])) & _words(a["title"] + " " + " ".join(map(str, a.get("bullets", []))))))
        if entry is None or entry[0] in picked:
            entry = left[0]
        if len(picked) == count:
            break
        title, true, left = entry[0], entry[1], list(entry[1])
        picked.append(title)
        texts = [t for t in a.get("bullets", []) if isinstance(t, str) and t.strip()][:len(true)]
        for text in texts if len(texts) >= 2 else list(true):
            source = _closest(text, left)
            if _nothing_alike(text, source):       # two lines made out of one
                source = _closest(text, true)
            if source in left and len(left) > 1:
                left.remove(source)
            lines.append({"text": _tidy(text), "true": source, "hcl": "(HCL" in title, "project": title})
    return lines


def _only_backed(client, job_title, ad, lines, work):
    """The model compares its lines with the true ones and corrects itself. What the checks still
    object to after that goes back to the true line."""
    wrong   = {n: w for n, l in enumerate(lines, 1) if (w := _what_is_wrong(l, lines[:n - 1], ad))}
    known   = "".join(f'\nLine {n} is certainly wrong: {", ".join(w)}.' for n, w in wrong.items())
    plain   = lambda t: re.sub(r"</?b>", "", t)
    texts   = [l["text"] for l in lines]
    changed = _rewrite_lines(client, _BACKED_LOOK.format(
        profile=HARI_PROFILE.split("Education:")[0], known=known + "\n" if known else "", title=job_title,
        lines="\n".join(f"{n}. {l['text']}\n   TRUE: {plain(l['true'])}" + (f"  [{l['project']}]" if l["project"] else "") for n, l in enumerate(lines, 1))), texts)
    for line, text in zip(lines, texts):
        line["text"] = text
    back = _true_lines_back(lines, work, ad)
    if changed or back:
        print(f"     backed up: {changed} line(s) reworded, {back} put back to the true line")


def _first_verb(text):
    first = re.match(r"(?:<b>)?([A-Z][a-z]+)", text)
    return first.group(1) if first else ""


def _true_lines_back(lines, work, ad):
    """Replaces what he can't back up by the true line it came from, or by another one if that is
    on the page already. Returns how many."""
    back = 0
    for n, line in enumerate(lines):
        others = lines[:n] + lines[n + 1:]
        if not _what_is_wrong(line, lines[:n], ad):
            continue
        bank  = dict(_every_project()).get(line["project"], []) if line["project"] else work
        spare = [t for t in (line["true"], *bank) if not any(_says_the_same(t, o["text"]) for o in others)]
        if line["true"] not in spare:              # better one that doesn't start like another line
            verbs = {_first_verb(o["text"]) for o in others}
            spare.sort(key=lambda t: _first_verb(t) in verbs)
        line["text"] = spare[0] if spare else line["true"]
        back += 1
    return back


def _every_project():
    return [p for c in (*CONTENT.values(), TS_STATIC, {"projects": MORE_PROJECTS}) for p in c["projects"]]


def _as_projects(lines):
    out = {}
    for l in lines:
        if l["project"]:
            out.setdefault(l["project"], []).append(l["text"])
    return list(out.items())


_OTHER_VERBS = {
    "Developed": ("Built", "Created", "Delivered", "Programmed"), "Built": ("Created", "Developed", "Delivered"), "Created": ("Built", "Developed", "Produced"), "Implemented": ("Built", "Developed"),
    "Wrote": ("Created", "Prepared", "Produced"), "Automated": ("Scripted",), "Supported": ("Looked after",), "Worked": ("Collaborated",), "Collaborated": ("Worked",), "Partnered": ("Worked", "Collaborated"),
    "Investigated": ("Analysed", "Examined"), "Diagnosed": ("Investigated", "Analysed"), "Traced": ("Tracked down",), "Monitored": ("Watched", "Tracked"), "Managed": ("Handled", "Coordinated"), "Handled": ("Managed",),
    "Documented": ("Wrote up", "Described"), "Packaged": ("Containerised", "Bundled"), "Resolved": ("Solved", "Fixed"), "Designed": ("Created", "Modelled"), "Deployed": ("Released", "Rolled out"),
    "Maintained": ("Ran", "Looked after"), "Operated": ("Ran",), "Ran": ("Executed",), "Performed": ("Carried out",), "Tested": ("Checked",), "Provided": ("Delivered", "Gave"), "Responded": ("Reacted",), "Gathered": ("Collected",),
    "Reviewed": ("Checked",), "Integrated": ("Connected",), "Connected": ("Linked",), "Tuned": ("Optimised",), "Analysed": ("Examined",), "Helped": ("Assisted",),
}


def _vary_verbs(lines):
    """No two experience bullets start with the same verb."""
    used = set()
    for line in lines:
        if line["project"]:
            break
        verb = _first_verb(line["text"])
        if verb in used:
            new = next((v for v in _OTHER_VERBS.get(verb, ()) if v not in used), None)
            if new:
                line["text"] = line["text"].replace(verb, new, 1)
                verb = new
        used.add(verb)


# Papers and spoken languages: he has them or he hasn't. An ad that asks for one doesn't put it on his resume.
_A_PAPER = re.compile(r"""(?x)
    (?i:\b(?:certified|certifications?|certificate\ in|accredit\w*|chartered|clearance|vetting|licen[cs]es?(?!\ manag)|degrees?|diplomas?|bachelor'?s?|master'?s|ph\.?d|comptia
        |scrum\ master|(?:green|black)\ belt|ielts|toefl)\b)
    |\b(?:CCNA|CCNP|CCIE|CCST|CISSP|CISM|CISA|CEH|OSCP|CKA|CKAD|CKS|RHCSA|RHCE|MCSA|MCSE|PMP|CAPM|CFA|FRM|ACCA|CIMA|CPA|ISTQB|VCP|CSM|PSM|CSPO|PSPO|SnowPro|JNCIA|[A-Z]{2}-\d{3})\b
    |(?:^|\s)(?:A|Network|Security|Server|Linux|Cloud|CySA|PenTest)\+(?=$|[\s/)])
    |(?i:\b(?:french|german|spanish|italian|portuguese|dutch|(?<!ui\ )polish|swedish|danish|norwegian|finnish|icelandic|czech|slovak|slovenian|romanian|hungarian|bulgarian|croatian|serbian|greek|turkish
        |arabic|hebrew|persian|farsi|dari|pashto|russian|ukrainian|lithuanian|latvian|estonian|mandarin|cantonese|chinese|japanese|korean|vietnamese|thai|malay|indonesian|tagalog|filipino|bengali
        |urdu|punjabi|gujarati|marathi|telugu|malayalam|kannada|nepali|sinhala|sindhi|kazakh|uzbek|kurdish|azerbaijani|azeri|armenian|burmese|khmer|georgian|mongolian|lingala|oromo|tigrinya
        |amharic|somali|swahili|hausa|yoruba|igbo|zulu|afrikaans|maghrebi?|albanian|catalan|gaeilge|bilingual|native\ speaker|native[- ]level)\b)""")
# What the model takes for a skill although no recruiter would search for it.
_NOT_A_SKILL = re.compile(r"""(?x)
    (?i:\b(?:years?|salary|visas?|driving|english|benefits|on-?site|equal\ opportunit\w*|(?:mon|tues|wednes|thurs|fri|satur|sun|holi|every)days?|(?:day|night|rotating)\ shifts?|shift\ work|shifts|rotas?|rosters?
        |\d+[- ]weeks?|weekends?|vocational|curriculum|stem|ireland|dublin|cork|galway|limerick|emea
        |technicians?|scientists?|specialists?|leaders?|juniors?|mentor\w*|colleagues|staff|contractors?|companies|enterprises|startups|entities|countries|economy|revenue|opportunit\w*|challenges|needs
        |ability|ambiguity|ownership|mindset|curiosity|initiative|judge?ment|work\ prioriti[sz]ation|organi[sz]ational|comprehension|independent(?:ly)?|independence|collaborat(?:e|ive|ively|ing)|proactiv\w*
        |quickly|(?:soft|organi[sz]ational|communication|people|language|interpersonal|presentation)\ skills?|problem[- ]solv\w+|decision[- ]making|critical\ thinking|analytical\ thinking|leadership|passion\w*|willing\w*
        |attention\ to\ detail|funding|funded|responsibilit\w*|(?<!on-call\ )rotations?|schedules|supervision|high-risk|fast-paced|self-(?:starter|motivated|driven|directed))\b)
    |(?i:(?<!sql\ )(?<!systems\ )(?<!system\ )(?<!secrets\ )(?<!configuration\ )(?<!endpoint\ )(?<!tag\ )(?<!package\ )(?<!traffic\ )(?<!api\ )(?<!enterprise\ )(?<!device\ )(?<!resource\ )(?<!password\ )(?<!access\ )(?<!machine\ )(?<!cloud\ )(?<!certificate\ )(?<!flow\ )
        \b(?:engineers?|architects?|managers?|developers?|designers?|analysts?|leads?)(?:\ [ivx]+|\ \d)?$)
    |(?i:^(?:(?:effective|clear|strong|excellent|good|written|verbal|oral|written\ and\ verbal|verbal\ and\ written|stakeholder)\ )?communications?$)
    |^teams?$|(?i:^(?:the\ )?(?:services?|systems?|platforms?|solutions?|applications?|deployments?|techniques?|(?:end[- ])?users?|(?:external\ |internal\ )?customers?|clients?|(?:\w+\ )?vendors?|stakeholders?|products?|issues|problems|incidents?|exceptions?|workflows?
        |flows?|process(?:es)?|operations?|technolog(?:y|ies)|tools?|tooling|software|hardware|components?|devices?|production|commit|specifications?|research|business(?:es)?|markets?|organi[sz]ations?|projects?|data|code|features?|requirements?
        |frameworks?|languages?|concepts?|patterns?|results?|quality|performance|support|testing\ activities|collaboration|results|initiatives?|environments?|innovation|efficiency|growth|impact|tasks?|tickets?|standards?|reports?|alarms?)$)
    |^(?:install|create|maintain|manage|develop|write|perform|provide|ensure|drive|deliver|own|fix|solve|meet|react|help|assist|identify|resolve|analy[sz]e|innovate|participate|contribute
        |define|implement|configure|restore|escalate|coordinate|investigate|troubleshoot|maintaining|restoring|creating|working|work)\ \w
    |^(?:Install|Create|Maintain|Manage|Develop|Write|Perform|Provide|Ensure|Drive|Deliver|Fix|Solve|Identify|Resolve|Analy[sz]e|Participate|Contribute|Define|Implement|Coordinate|Investigate|Troubleshoot)\ [a-z]""")
_SHORT_NAME = re.compile(r"^[A-Z0-9][\w.+#/-]*(?: [A-Z0-9][\w.+#/-]*){0,3}$")


# "Familiarity with GDPR" is a weaker way to say GDPR.
_HEDGE = re.compile(r"(?i)^(?:(?:basic|good|strong|solid|general|working) )?(?:familiarity with|familiar with|exposure to|understanding of|knowledge of|proficien(?:t|cy) (?:in|with)|experienced? (?:in|with)|awareness of)\s+(?=\S)")


def _items(line):
    """("<b>Category</b>  –  ", [item, …]): commas inside brackets don't split."""
    head, dash, rest = line.partition("–")
    if not dash:
        head, rest = "", line
    return (re.sub(r"\s+$", "", head) + "  –  " if dash else ""), [_HEDGE.sub("", i.strip()).rstrip(" .") for i in re.split(r"[,;]\s*(?![^()]*\))", rest) if i.strip(" .")]


def _is_a_skill(item):
    return not _A_PAPER.search(item) and not _NOT_A_SKILL.search(item)


# Different spellings of one thing. The ad's most used one stays.
_ONE_THING = [re.compile(rx) for rx in (
    r"infrastructure[ -]as[ -]code|iac", r"large[ -]language models?|llms?", r"machine[ -]learning|ml", r"deep[ -]learning", r"retrieval[ -]augmented(?: generation)?(?: \(rag\))?|rag",
    r"model context protocol|mcp", r"gcp|google cloud(?: platform)?(?:['’]s)?", r"go|golang", r"postgres(?:ql)?", r"kubernetes|k8s", r"rest(?:ful)? apis?", r"argo ?cd", r"data modell?ing",
    r"data warehous(?:e|es|ing)", r"data lakes?", r"single[ -]sign[ -]on|sso", r"(?:o|m|office ?|microsoft )365", r"javascript|js", r"node\.?js", r"react(?:\.?js)?", r"power ?bi", r"(?:microsoft )?azure",
    r"test[ -]driven(?: development)?|tdd", r"behaviou?r[ -]driven(?: development)?|bdd", r"fine[ -]tun(?:e|ing)", r"a/b test(?:s|ing)", r"slis?|sli['’]s", r"slos?|slo['’]s", r"least[ -]privilege",
    r"penetration test(?:s|ing)?", r"vulnerability[ -](?:management|assessments?|scanning)", r"role-based access(?: control)?|rbac", r"ci ?/ ?cd(?: pipelines?)?", r"agile|agile/scrum|agile methodolog(?:y|ies)",
    r"(?:asp)?\.net(?: core)?", r"microservices(?: architecture)?", r"incident (?:management|response)", r"\w+ change management|change[ -](?:control|management)")]
_BETTER = {"retrieval-augmented": "retrieval-augmented generation", "retrieval augmented": "retrieval-augmented generation", "machine-learning": "machine learning", "html": "HTML", "css": "CSS", "fine-tune": "fine-tuning",
           "test-driven": "test-driven development", "test driven": "test-driven development", "behaviour-driven": "BDD", "behavior-driven": "BDD", "google cloud's": "Google Cloud", "google cloud’s": "Google Cloud",
           "guidewire": "Guidewire", "sli's": "SLIs", "slo's": "SLOs", "role-based access": "role-based access control", "infrastructure-as-code": "Infrastructure as Code", "vulnerability-management": "vulnerability management"}


def _one_name(item):
    """The same key for "Golang" and "Go", "IaC" and "infrastructure as code", "GPU" and "GPUs"."""
    item = item.lower().strip()
    return next((n for n, rx in enumerate(_ONE_THING) if rx.fullmatch(item)), item.rstrip("s"))


def _shorten(groups, asked, most):
    """Take out what the ad doesn't ask for, from the longest line first, until the section fits."""
    while sum(len(re.sub(r"</?b>", "", h)) + len(", ".join(i)) for h, i in groups) > most:
        longest = max((n for n, (h, i) in enumerate(groups) if len(i) > 3 and not all(map(asked, i))), key=lambda n: len(groups[n][1]), default=None)
        if longest is None:
            break
        items = groups[longest][1]
        items.remove([i for i in items if not asked(i)][-1])
    return [head + ", ".join(items) + "." for head, items in groups if items]


def _no_papers(skills, ad="", most=760):
    """Trust & Safety ads ask for judgement and care, so those stay in. Papers and languages don't."""
    groups = []
    for head, items in (_items(line) for line in skills if isinstance(line, str)):
        items = [i for i in items if not _A_PAPER.search(i)]
        if items:
            groups.append(("<b>Core Strengths</b>  –  " if _A_PAPER.search(head) else head, items))
    return _shorten(groups, lambda i: re.search(rf"(?<!\w){re.escape(i.lower())}(?!\w)", ad.lower()), most)


# What he used at HCL, for a skills section that would be thin otherwise.
_AT_WORK = {True:  ["Java", "Spring Boot", "React", "Angular", "Python", "SQL", "PostgreSQL", "MySQL", "Oracle", "AWS (EC2, S3, Lambda)", "Docker", "Jenkins", "Git", "Splunk", "Jira"],
            False: ["ServiceNow", "Jira", "Confluence", "Splunk", "Dynatrace", "Linux", "Python", "shell scripting", "SQL", "PostgreSQL", "Oracle", "AWS (EC2, S3, Lambda)", "Docker", "Jenkins", "Git"]}


def _fit_skills(skills, keywords, ad, most=760, builds=True):
    """The skills section: every keyword of the ad, nothing that isn't a skill, at most seven lines.
    If it gets too long, his skills that the ad doesn't ask for go first."""
    in_ad = lambda k: re.search(rf"(?<![\w+#]){re.escape(k.lower())}(?![\w+#])", ad.lower())
    asked = lambda item: any(in_ad(k) for k in [item, *re.split(r"\s*[(),/]\s*", item)] if len(k) > 1 or k in ("C", "R"))

    def his_or_asked(item):
        """The item without the tools that are neither his nor in the ad: AWS (EC2, RDS) becomes AWS (EC2)."""
        head, bracket, rest = item.partition("(")
        inside = [i for i in re.split(r"\s*,\s*", rest.rstrip(") ")) if i and all(in_ad(m.group(0)) for m in _NOT_HIS.finditer(i))]
        if not all(in_ad(m.group(0)) for m in _NOT_HIS.finditer(head)):
            return ""
        return head.strip() + (" (" + ", ".join(inside) + ")" if inside else "")

    seen, groups, extra = [], [], []
    for head, items in (_items(line) for line in skills if isinstance(line, str)):
        kept = []
        for i in map(his_or_asked, items):
            if i and _is_a_skill(i) and i.lower() not in seen:
                seen.append(i.lower())
                kept.append(i)
        if re.search(r"(?i)\b(?:certifications?|qualifications?|licen[cs]es|clearances?|spoken)\b", head):
            continue                               # his certificates have a section of their own
        if re.search(r"(?i)\b(?:additional|other|misc|communication|collaboration|leadership|soft|interpersonal|problem.solving|decision.making)", head):
            extra += kept
        elif kept:
            groups.append((head, kept))
    forgotten, have = [], {_one_name(p) for i in seen for p in [i, *re.split(r"\s*[(),/]\s*", i)] if p}
    for k in keywords if isinstance(keywords, list) else []:
        k = k.strip().rstrip(" .") if isinstance(k, str) else ""
        if (1 < len(k) <= 40 and len(k.split()) <= 4 and in_ad(k) and _is_a_skill(k)
                and (_SHORT_NAME.match(k) or _A_TOOL.search(k))
                and not re.search(rf"(?<![\w+#]){re.escape(k.lower())}(?![\w+#])", " ".join(seen)) and _one_name(k) not in have):
            seen.append(k.lower())
            have.add(_one_name(k))
            forgotten.append(_BETTER.get(k.lower(), k))
    while len(groups) > 6:                         # the groups the ad cares about least join the last line
        extra += groups.pop(min(range(len(groups)), key=lambda n: (sum(1 for i in groups[n][1] if asked(i)), len(groups[n][1]), -n)))[1]
    groups.append(("<b>Additional Skills</b>  –  ", extra + forgotten[:12]))
    if sum(len(", ".join(i)) for _, i in groups) < 380:
        named = " ".join(seen)
        more = [t for t in _AT_WORK[builds] if not re.search(rf"(?<![\w+#]){re.escape(t.split(' (')[0].lower())}(?![\w+#])", named)]
        if len(more) > 2:
            groups.insert(-1, ("<b>Core Tools</b>  –  ", more))
    return _shorten(groups, asked, most)


# ═══════════════════════════════════════════════════════════════════
# WITHOUT AI: when Gemini can't be reached, his lines and projects that
# fit the ad best, as they are, and the ad's tools in the skills
# ═══════════════════════════════════════════════════════════════════
_TO_BOLD = re.compile(r"(?<!\w)(?:Java Spring Boot|Spring Boot|Java 8|Java|microservices|REST APIs?|Hibernate/JPA|JUnit|Mockito|Python|pandas|SQL|PostgreSQL|MySQL|Oracle|React|Angular|JavaScript|TypeScript|HTML|CSS"
                      r"|AWS EC2|AWS|CloudWatch|Docker|Jenkins|CI/CD|Git|Linux|shell scripts|Splunk|Dynatrace|ServiceNow|Jira|Confluence|P1/P2 incidents|root cause analysis|root cause|SLAs?|runbooks|UAT|ETL"
                      r"|dashboards|Agile/Scrum|unit and integration tests|design patterns|data validation|reconciliation|change control|GDPR|ERP|Power BI|Tableau|Power Query|DAX|scikit-learn|FastAPI|Flask)(?!\w)")
_BUILDING, _SUPPORT = re.compile(r"Spring Boot|React|Angular|Hibernate|JUnit|microservices"), re.compile(r"(?i)incident|ticket|runbook|known.error|go-live|support team|production (?:issue|problem)s")
# The seventh bullet, and how many bullets may be about support or about building (his split, see _SHAPE).
_LAST, _MOST = {}, {}
for _r in _SHAPE:
    _LAST[_r] = re.compile({"prod_support": "Linux|shell", "it_support": "Confluence|Python", "data_analyst": "(?i)automated|scheduled", "sre_devops": "Docker", "qa_testing": "Jenkins|release"}.get(_r, "Docker|AWS"))
    _MOST[_r] = {"prod_support": (9, 1), "it_support": (9, 0), "sre_devops": (5, 1), "data_analyst": (1, 0), "data_scientist": (1, 1), "python": (2, 1), "ai_ml": (2, 3)}.get(_r, (2, 9))


# What the words of a line say about a job: tools most, then topics, then words that fit many jobs.
_SAYS = (
    (3, """java spring boot python react angular typescript javascript html css docker jenkins aws lambda cloudwatch linux shell cron splunk dynatrace servicenow jira confluence postgresql mysql oracle
        hibernate mockito maven pandas numpy fastapi flask tableau openfeign scikit-learn microservices sql etl uat erp git jpa p1 ci/cd gdpr observability front-end frontend back-end backend full-stack"""),
    (2, """incidents tickets runbooks triage escalating monitoring alerts root handovers dashboards reports reporting pipelines migration reconciliation validation validated tests testing tested regression defects
        automated automation scripts deploy deployed deployments released releases containers images queries database databases schema indexes integrated integration third-party payments payment transaction
        transactions fraud audit regulated latency throughput object-oriented requirements endpoints api authentication forecast classification predict anomalies statistical model segments lineage definitions"""),
    (1, """data users stakeholders business analysts documented documentation change control configuration support performance trends patterns analysis analysed components reusable screens browser server cloud health
        errors logs scheduled agile sprints investigated troubleshooting knowledge guides articles code reviewed design interactive cleaning cleaned datasets operations operational production customer sla qa""")
)


def _terms(text):
    """Stems, and the short names they leave out."""
    text = re.sub(r"</?b>|&\w+;", " ", text).lower()
    return _stems(text) + [w.rstrip("s") if w in ("apis", "slas") else w for w in re.findall(r"\b(?:sql|aws|apis?|etl|uat|slas?|erp|qa|css|git|p1|gdpr|jpa|ci/cd)\b", text)]


_WEIGHT = {t: w for w, words in reversed(_SAYS) for t in _terms(words)}


def _bold_for(line, ad, reworded=False):
    """Bold on the one or two terms of the line that the ad uses too. If there are none, his own
    lines keep the bold they have and reworded ones get it on their first tool."""
    plain, wanted = re.sub(r"</?b>", "", line), set(_terms(ad))
    found = [m for m in _TO_BOLD.finditer(plain) if set(_terms(m.group(0))) <= wanted][:2]
    if not found and not reworded:
        return line
    found = found or list(_TO_BOLD.finditer(plain))[:1]
    for m in reversed(found):
        plain = plain[:m.start()] + "<b>" + m.group(0) + "</b>" + plain[m.end():]
    return plain


def _tools_in(ad):
    """The tools an ad names, the most mentioned first."""
    return [t for t, _ in collections.Counter(m.group(0) for m in _A_TOOL.finditer(ad)).most_common(40)]


def pick_for_the_ad(job, skills=None):
    """(bullets, skills, projects) for this job without AI. `skills`: lines to start from, if there are better ones than the role's."""
    text  = lambda k: job.get(k) if isinstance(job.get(k), str) else ""
    role  = get_role_key(text("category"), text("title"))
    names = ForbiddenNames(text("company").strip(), text("description"))
    title, ad = names.take_out(text("title")), names.clean_ad(text("description"))
    own, work, projects = CONTENT[role]["bullets"], *_material(role)
    if not ad.strip():
        return own, CONTENT[role]["skills"], CONTENT[role]["projects"]

    asked = {t: 1 + math.log(n) for t, n in collections.Counter(_terms(ad)).items()}
    for t in _terms(title):
        asked[t] = 2 * asked.get(t, 1)
    covered = set()

    def fit(line):
        """How well a line answers the ad. Points that are on the page already count for less."""
        terms = {t for t in _terms(line) if t in _WEIGHT}
        return sum(_WEIGHT[t] * asked[t] * (0.35 if t in covered else 1) for t in terms if t in asked) / (6 + sum(_WEIGHT[t] for t in terms)) ** 0.5

    support, build = _MOST[role]
    chosen = []

    def take(pool, count):
        for _ in range(count):
            left = [l for l in pool if l not in chosen and not any(_says_the_same(l, c, 0.45) for c in chosen)
                    and (not _SUPPORT.search(l) or sum(bool(_SUPPORT.search(c)) for c in chosen) < support)
                    and (not _BUILDING.search(l) or sum(bool(_BUILDING.search(c)) for c in chosen) < build)]
            if left:
                chosen.append(max(left, key=lambda l: fit(l) * (1.15 if l in own else 1) + (l in own)))
                covered.update(_terms(chosen[-1]))

    chosen.append(own[0])                          # three on the trade itself …
    covered.update(_terms(own[0]))
    take(own[1:5], 2)
    last = [l for l in work if _LAST[role].search(l)]
    take([l for l in work if l not in last], 3)    # … three on what this ad stresses …
    take(last, 1)                                  # … and one on Docker and AWS or the like
    take(work, 7 - len(chosen))
    covered.clear()
    lines = [{"text": _bold_for(l, ad), "project": ""} for l in chosen[:1] + sorted(chosen[1:3], key=fit, reverse=True) + sorted(chosen[3:6], key=fit, reverse=True) + chosen[6:]]
    _vary_verbs(lines)

    mine  = [t for t, _ in CONTENT[role]["projects"]]
    must  = {"java": "Microservices Platform", "data_scientist": "Predict|Forecast|Classif|Anomaly", "ai_ml": "Predict|Forecast|Classif|Anomaly"}.get(
        role, "Microservices Platform" if role == "full_stack" and re.search(r"(?i)back-?end|microservices?|payments?|\bjava\b|spring|\bapis?\b", ad) else "")
    rank  = sorted(projects, key=lambda p: -fit(" ".join((p[0], *p[1]))) * (1.8 if p[0] in mine else 1))
    first = next((p for p in rank if must and re.search(must, p[0])), rank[0])
    pair  = [first, next(p for p in rank if p is not first)]

    skills = _fit_skills(skills or CONTENT[role]["skills"], _tools_in(ad), ad, builds=_MOST[role][1] > 1)
    return [l["text"] for l in lines], names.clean_skills(skills), [(t, [_bold_for(b, ad) for b in bl]) for t, bl in pair]


# ═══════════════════════════════════════════════════════════════════
# AI-TAILORED GENERATION  (primary path)
# ═══════════════════════════════════════════════════════════════════

def _ai_available():
    return _GENAI_AVAILABLE and bool(GEMINI_API_KEY)


def _gemini_client():
    # google-genai 3.0 (released 2026-11-06) made the stable v1 API the
    # default, and v1 rejects system_instruction ("Developer instruction is
    # not enabled for api version v1"): every resume on 2026-11-07 fell back
    # to the static template. Pin the API version the prompts are built for.
    return _genai.Client(api_key=GEMINI_API_KEY,
                         http_options=_genai_types.HttpOptions(api_version="v1beta"))


# Errors that will fail the same way for every job (bad request shape, bad
# key, retired model). After a run of these, stop calling Gemini for the rest
# of the run instead of spending ~7 s per job on doomed retries.
_PERMANENT_AI_ERRORS = ("INVALID_ARGUMENT", "PERMISSION_DENIED", "UNAUTHENTICATED",
                        "API key not valid", "NOT_FOUND")
AI_PERMANENT_FAILURE_LIMIT = 5


# Once Gemini reports the per-DAY quota is gone, every further call in this
# run fails the same way — stop calling it instead of retrying each job
# (that wasted ~30 min per run on the free tier's 20-requests/day cap).
_DAILY_QUOTA_HIT = False

def _retry_or_raise(e, attempt, retry, label):
    """Shared error policy for Gemini calls: give up for the whole run on a
    daily-quota 429, back off on a per-minute 429, retry briefly otherwise."""
    global _DAILY_QUOTA_HIT
    msg = str(e)
    if "RESOURCE_EXHAUSTED" in msg and "PerDay" in msg:
        _DAILY_QUOTA_HIT = True
        raise RuntimeError(f"{label}: daily quota exhausted — AI disabled for rest of run")
    if "credits are depleted" in msg:
        _DAILY_QUOTA_HIT = True
        raise RuntimeError(f"{label}: the prepaid Gemini credit is used up (top it up in Google AI Studio) — AI disabled for rest of run")
    if attempt < retry:
        time.sleep(20 if "RESOURCE_EXHAUSTED" in msg else 3)
        return
    raise RuntimeError(f"{label}: {e}")


_REPAIR = ("Your previous output named the hiring company or used a banned word. Rewrite without it. "
           "The candidate worked at HCL Technologies only")
QA_RETRIED = []            # numbers of the jobs whose first answer failed the check, in this run


def _number_of(job):
    return f"#{job.get('num') or job.get('id')}"


def _strings(answer):
    """Every text in an answer, however it is nested."""
    if isinstance(answer, str):
        return [answer]
    return [t for v in (answer.values() if isinstance(answer, dict) else answer if isinstance(answer, list) else ()) for t in _strings(v)]


def _write_with_qa(job, write, retry, label, besides=""):
    """Runs write(note) until its answer is clean. An answer that names the hiring company or uses
    a banned word is written again ONCE, with the repair instruction. After that: FailedQA.
    Bad JSON and a busy server have their own `retry` attempts."""
    note, tries = "", 0
    while True:
        try:
            return write(note)
        except _Unclean as e:
            if note:
                raise FailedQA(str(e))
            QA_RETRIED.append(_number_of(job))
            shown = re.sub(_PLATFORMS, "[platform]", re.sub(_NEVER_NAMED, "[name]", str(e)))      # the log is public
            print(f"  ⚠  QA retry {_number_of(job)}: {shown[:200]}")
            note = f"\n\n{_REPAIR}{besides}.\nFound in it: {str(e)[:400]}"
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
            if tries >= retry:
                raise RuntimeError(f"{label} content parse failed after {retry + 1} attempts: {e}")
            tries += 1
            time.sleep(2)
        except Exception as e:
            _retry_or_raise(e, tries, retry, f"{label} API call failed")
            tries += 1


def generate_ai_content(job, retry=2):
    """
    Call Google Gemini (see _model) with the elite recruiter system
    prompt to generate resume bullets/skills/projects tailored to the JD.

    Returns (bullets, skills, projects_list) where projects_list is a list of
    (title_str, [bullet_str, ...]) tuples — same format make_resume() expects.

    Raises RuntimeError on unrecoverable error, and FailedQA if two answers in a
    row name the hiring company or use a banned word, so the caller falls back to
    the static content bank.
    """
    client = _gemini_client()

    def _s(val):
        return val if isinstance(val, str) else ""
    title       = _s(job.get("title", "")).strip()
    company     = _s(job.get("company", "")).strip()
    description = (_s(job.get("description")) or "").strip()

    role  = get_role_key(job.get("category", ""), title)
    names = ForbiddenNames(company, description)
    title, description = names.take_out(title), names.clean_ad(description)
    company_line = '(withheld: the ad below says "the company")' if description else company

    if description:
        jd_block = f"""Job Description:
---
{description[:6000]}
---"""
    else:
        jd_block = (
            f"No JD body available. Infer reasonable requirements from: "
            f"Title='{title}', Company='{company}'."
        )

    work, projects            = _material(role)
    work_lines, project_lines = _numbered(work, projects)
    kind, mix, project_hint   = _SHAPE[role]

    user_content = f"""THE JOB
  Title   : {title}
  Company : {company_line}
  Filed as: {kind} (by a scraper, so it can be wrong: the JD decides)

{jd_block}

HARI_PROFILE
{HARI_PROFILE}

HIS WORK LINES (Software Engineer at HCL Technologies, all true)
{work_lines}

HIS PROJECTS (the only ones he has)
{project_lines}

═══════════════════════════════════════════════════════════════════════
WHAT IS TRUE (wherever two of your rules disagree, this decides)
═══════════════════════════════════════════════════════════════════════
R1. Every experience bullet is one of his work lines, worded for this JD. Every
    project is one of his projects under its own title: for rule 6 you pick the 2
    that fit this JD best, you don't make one up.
R2. The only tools allowed in experience bullets: Java 8, Spring Boot,
    microservices, REST APIs, Hibernate/JPA, JUnit, Mockito, Maven, Python, pandas,
    SQL, PostgreSQL, MySQL, Oracle, React, Angular, JavaScript, TypeScript, HTML,
    CSS, AWS (EC2, S3, Lambda, CloudWatch), Docker, Jenkins, Git, Linux, shell
    scripts, cron, Splunk, Dynatrace, ServiceNow, Jira, Confluence.
R3. EVERY OTHER tool, platform, language, standard or method the JD names goes in
    the skills and NOWHERE ELSE: Kubernetes, Terraform, Azure, Kafka, MongoDB,
    Grafana, AI, LLMs, C++, Go, Active Directory and so on.
R4. The JD's duties are not his work. If none of his work lines covers a duty,
    leave it out of the bullets.
R5. HARI_PROFILE has no measured results. So there is no metric to include: no
    percentages, volumes, times, money, model scores or numbers of people, in
    digits or in words.
R6. The training examples show the style only. Their customers, tools, models and
    figures are not his.

WHAT TO WRITE
1. "bullets": EXACTLY 7 strings, the one that matters most for this JD first. Each one
   is a different work line, retold for this reader: the same work and tools, about the
   same length, with the JD's own words for what the line already says. Plain words:
   built, wrote, fixed, checked. Never add a purpose, a result or a second client.
   The mix for this kind of job: {mix}
   If the JD is clearly about something else, follow the JD.
   If the job is customer-facing engineering (forward deployed, solutions, customer
   or implementation engineer), at least 2 bullets come from the work lines about
   users, requirements, UAT and stakeholders.
2. "projects": EXACTLY 2 of his projects, the ones that suit this JD best and nothing
   unrelated. {project_hint}
   "title" exactly as it stands above, "bullets": its 3 lines, in the same order, worded
   for this JD. Same work, same tools, nothing added.
3. "skills": 5-7 lines in this exact format:
   "<b>Category Name</b>  –  item1, item2, item3."
   EVERY tool, language, platform, framework, protocol, standard and technical method the
   JD names is in there, in the JD's exact spelling (ATS systems match exact strings), the
   most important first. Then his own skills that suit this JD, and only those: no Power BI
   for a back-end job, no React for a support job.
   At most 9 items per line. Only real skills: no duties, job titles or soft skills.
   Never a certificate, degree, clearance or spoken language: he has those or he
   hasn't, and the resume lists the ones he has elsewhere.

NAMES AND FACTS
HC-3. NEITHER THE HIRING COMPANY'S NAME NOR THE LITERAL JD JOB TITLE may
      appear anywhere in the resume body. If your draft contains either,
      REJECT and rewrite. In the ad, the name has been replaced by "the
      company". Hari has NEVER worked there: his bullets are HCL work, never
      work on that company's own products, platform, fleet, teams or customers.

HC-3b. NEVER name a real client, bank, project, site, city or product as something
      he worked on or for. Use general words ("an enterprise client",
      "a payments operations dashboard").

HC-4. FIXED FACTS: HCL Sep 2021 – Jan 2025; MSc in Data Analytics COMPLETED (Feb
      2026), never "in progress"; "Bachelor of Engineering" or "BE", never "BEng";
      never the word "Foundational"; never "ireland-jobs-tracker" or this
      resume-writing process.

Bullets carry <b>bold</b> tags around one or two key terms (HTML).

Return ONLY this JSON:
{{
  "bullets": ["Bullet 1 with <b>bold</b>...", "...", ... 7 in total],
  "skills": ["<b>Category</b>  –  skill1, skill2, skill3.", "..."],
  "projects": [
    {{"title": "one of his projects, as written above", "bullets": ["...", "...", "..."]}},
    {{"title": "another one", "bullets": ["...", "...", "..."]}}
  ]
}}"""

    def write(note):
        data = _ask(client, user_content + note, WRITING_TEMPERATURE, ELITE_SYSTEM_PROMPT)
        names.check([t for k in data if k != "skills" for t in _strings(data[k])], data["skills"])
        lines = _read_bullets(data["bullets"], work, 7) + _read_projects(data["projects"], projects, 2)
        _only_backed(client, title, description, lines, work)
        if names.limited:
            _second_look(client, company, lines)
        names.check([l["text"] for l in lines], [])    # Gemini has corrected its lines in between
        for line in lines:
            line["text"] = names.take_out(line["text"])
        _true_lines_back(lines, work, description)     # the last steps may have added something
        _vary_verbs(lines)
        for line in lines:
            same = re.sub(r"</?b>", "", line["text"]) == re.sub(r"</?b>", "", line["true"])
            line["text"] = _bold_for(line["true"] if same else line["text"], description, reworded=not same)
        skills = names.clean_skills(_fit_skills(data["skills"], _tools_in(description), description, builds=_MOST[role][1] > 1))
        names.check([t for l in lines for t in (l["project"], l["text"])], skills)
        return [l["text"] for l in lines if not l["project"]], skills, _as_projects(lines)

    return _write_with_qa(job, write, retry, "Gemini")


# ═══════════════════════════════════════════════════════════════════
# TRUST & SAFETY — dedicated two-role resume format
# Used ONLY for category "Trust & Safety". Every other domain keeps the
# single-role HCL format above.
# ═══════════════════════════════════════════════════════════════════
TS_EXP_HEADER   = "Professional Experience  —  3.5+ Years"
# Hari asked on 2026-12-26 for the employer's name to stay off his resumes.
TS_CURRENT_HDR  = ("Trust &amp; Safety Agent  —  Professional Services Firm, Dublin, Ireland", "Jul 2026 – Present")
TS_HCL_HDR      = ("Software Engineer  —  HCL Technologies, Chennai, India", "Sep 2021 – Jan 2025")

# Neither that employer nor its client may be identifiable on the resume.
_TS_NAMES = re.compile(r"(?i)\b(accenture|meta|facebook|instagram|whatsapp|messenger|threads|oculus)\b")

TS_STATIC = {
    "current": [
        "Review and action high volumes of user-generated content and account reports against detailed <b>community standards</b> and <b>policy guidelines</b>, consistently meeting daily quality and productivity targets.",
        "Investigate escalated cases involving harassment, hate speech, scams, and inauthentic behaviour, documenting each <b>enforcement decision</b> with clear rationale for audit and calibration.",
        "Identify emerging <b>abuse patterns</b> and policy gaps during queue reviews and flag trends to team leads and policy specialists to refine enforcement guidelines.",
        "Maintain high accuracy across <b>quality audits</b> and calibration sessions while handling sensitive and graphic content with resilience, sound judgement, and strict confidentiality.",
    ],
    "hcl_java": [
        "Built and maintained <b>Java Spring Boot</b> services and <b>REST APIs</b> for a banking client's payments applications, including validation rules and alerts for failed or stuck transactions.",
        "Wrote <b>SQL</b> queries against Oracle and MySQL to investigate data issues and check transaction records for accuracy.",
        "Translated business rules into tested, maintainable code with QA and business stakeholders in Agile sprints.",
    ],
    "hcl_prod": [
        "Handled <b>P1/P2 incidents</b> for a banking client's applications, from first triage to resolution, within strict <b>SLAs</b>.",
        "Managed incident, problem, and change tickets in <b>ServiceNow</b>, escalating to the right resolver groups and documenting root cause for every case.",
        "Monitored production health with <b>Splunk</b> and <b>Dynatrace</b>, spotting abnormal transaction patterns early and giving stakeholders clear, timely status updates.",
        "Documented recurring issues in <b>Confluence</b> runbooks and knowledge-base articles, so that they were handled the same way every time.",
    ],
    "skills": [
        "<b>Trust &amp; Safety</b>  –  Content moderation, policy enforcement, community standards, escalation handling, abuse and fraud pattern detection.",
        "<b>Risk &amp; Investigation</b>  –  Case investigation, root-cause analysis, quality audits, calibration, decision documentation.",
        "<b>Data &amp; Reporting</b>  –  SQL, Python, Excel, Power BI, trend analysis.",
        "<b>Operations</b>  –  Incident management, SLA adherence, ServiceNow, Splunk, Dynatrace, runbooks.",
        "<b>Technical</b>  –  Java, Spring Boot, REST APIs, Oracle, MySQL.",
        "<b>Core Strengths</b>  –  Resilience with sensitive content, attention to detail, clear written communication, confidentiality.",
    ],
    "projects": [
        ("Online Fraud &amp; Abuse Pattern Analysis (MSc Data Analytics)", [
            "Analysed a labelled dataset of user transactions and reviews in <b>Python</b> (pandas) and <b>SQL</b> to surface behavioural signals of fraud and abusive activity.",
            "Built a <b>Power BI</b> dashboard tracking flagged-case volumes, abuse categories, and trend shifts over time for reviewer prioritisation.",
            "Checked a sample of flagged cases by hand to see where the signals were wrong.",
        ]),
    ],
}

TS_SYSTEM_PROMPT = """You are an elite recruiter specialising in Trust & Safety, content moderation, integrity, and online-risk roles. You write resume content for one candidate (HARI_PROFILE plus his current Trust & Safety role) tailored to a specific Trust & Safety JD.

WRITING STYLE:
1. Never use: 'spearheaded', 'leveraged', 'leveraging', 'utilized', 'utilising', 'testament', 'revolutionized', 'fostered', 'dynamic', 'robust', 'driven', 'cutting-edge', 'proven track record'.
2. Lead each bullet with a strong verb, never repeating a starting verb. Bullets of the current role use PRESENT tense; HCL bullets use PAST tense.
3. Mirror the JD's exact terminology (e.g. "policy enforcement", "community guidelines", "escalations", "risk assessment", "content review"). No hedging language.
4. Never name the hiring company anywhere in the output.
5. Never use the banking-standard terms: SWIFT, MT103, ISO 20022, SEPA, PSD2, Open Banking, BFSI.
6. NO FIGURES: nobody measured his results, so no percentages, volumes, times or team sizes, in digits or in words.
6b. He has to back up every line in the interview. Every HCL bullet is one of his work lines and the project is one of his projects, worded for the JD. The JD's own duties are not his HCL work. Any other tool or term of the JD goes in the skills.
7. Wrap key JD terms in <b></b> sparingly (1-2 per bullet)."""


def generate_ts_ai_content(job, retry=2):
    """Gemini call for Trust & Safety JDs. Returns a dict shaped like TS_STATIC."""
    client = _gemini_client()
    _s = lambda v: v if isinstance(v, str) else ""
    title       = _s(job.get("title", "")).strip()
    company     = _s(job.get("company", "")).strip()
    description = _s(job.get("description")).strip()
    names = ForbiddenNames(company, description)
    title, description = names.take_out(title), names.clean_ad(description)
    company_line = '(withheld: the ad below says "the company")' if description else company
    jd_block = (f"Full Job Description:\n---\n{description[:6000]}\n---" if description
                else f"No JD body available. Infer requirements from Title='{title}', Company='{company}'.")

    work, projects            = _material("trust_safety")
    work_lines, project_lines = _numbered(work, projects)

    user_content = f"""HARI_PROFILE:
{HARI_PROFILE}

CURRENT ROLE (most recent, add to the profile above):
  Trust & Safety Agent at a professional services firm in Dublin (Jul 2026 –
  Present). The employer's name is confidential.
  Reviews and actions user-generated content and account reports against a
  large-scale online platform's community standards and policies; investigates
  escalated abuse cases (harassment, hate speech, scams, inauthentic behaviour,
  graphic content); documents enforcement decisions; flags emerging abuse
  trends; meets quality-audit, calibration, accuracy and productivity targets.

TARGET ROLE:
  Title   : {title}
  Company : {company_line}

{jd_block}

HIS WORK LINES (Software Engineer at HCL Technologies, all true)
{work_lines}

HIS PROJECTS (the only ones he has)
{project_lines}

HARD CONSTRAINTS — violation = rewrite before answering:
TS-1. The current role is confidential. Never name a company, platform, app or product
      for it, and nothing that would tell which one it is. Say "a large-scale online
      platform" if needed. Never name the hiring company either ("the company" in the
      ad): he has never worked on its products or teams.
TS-2. "current": EXACTLY 4 bullets, present tense, tailored to this JD's
      Trust & Safety duties (moderation, policy, escalations, investigations,
      quality, risk — whatever the JD emphasises).
TS-3. "hcl_java": EXACTLY 3 bullets from his work lines about development and
      data (Spring Boot, REST APIs, SQL). "from" is the number of the work line,
      "text" is that line worded for this JD: validation rules, data
      investigation, audit trails, accuracy.
TS-4. "hcl_prod": EXACTLY 4 bullets from his work lines about support: incidents,
      SLAs, ServiceNow tickets and escalation, monitoring, runbooks, updates to
      stakeholders. Stress triage, escalation, spotting patterns, documentation.
TS-5. "skills": 5-6 lines, each in the format "<b>Category</b>  –  item, item, item."
      Must contain EVERY skill, tool, policy area and competency the JD names, in the
      JD's exact wording. Never a spoken language, certificate, degree or clearance:
      English is the only language his papers show.
TS-6. "projects": EXACTLY 1 of his projects, the closest to online safety, fraud,
      abuse or risk. Keep what was built and its tools; word it for this JD.
TS-7. Keep every bullet under ~30 words so the resume fits on two pages.

Return ONLY this JSON (no markdown fences):
{{
  "current":   ["...", "...", "...", "..."],
  "hcl_java":  [{{"from": "W1", "text": "..."}}, ... 3 in total],
  "hcl_prod":  [{{"from": "W4", "text": "..."}}, ... 4 in total],
  "skills":    ["<b>Category</b>  –  item, item, item.", "..."],
  "projects":  [{{"from": "P1", "bullets": ["...", "..."]}}]
}}"""

    def write(note):
        data = _ask(client, user_content + note, WRITING_TEMPERATURE, TS_SYSTEM_PROMPT)
        names.check([t for k in data if k != "skills" for t in _strings(data[k])], data["skills"])
        out  = {"current": data["current"][:4], "skills": _no_papers(data["skills"], description)}
        if len(out["current"]) != 4 or len(data["hcl_java"]) < 3 or len(data["hcl_prod"]) < 4:
            raise KeyError("wrong bullet counts")
        lines = _read_bullets(data["hcl_java"][:3] + data["hcl_prod"][:4], work, 7) + _read_projects(data["projects"], projects, 1)
        _only_backed(client, title, description, lines, work)
        names.check([l["text"] for l in lines], [])
        out["current"] = [names.take_out(b) if not _FIGURE.search(_NOT_A_FIGURE.sub(" ", b)) else TS_STATIC["current"][n]
                          for n, b in enumerate(out["current"])]
        for line in lines:
            line["text"] = names.take_out(line["text"])
        _true_lines_back(lines, work, description)
        _vary_verbs(lines)
        hcl = [l["text"] for l in lines if not l["project"]]
        out.update(skills=names.clean_skills(out["skills"]), hcl_java=hcl[:3], hcl_prod=hcl[3:], projects=_as_projects(lines))
        if _TS_NAMES.search(json.dumps(out)):
            raise KeyError("a name that must not be there")
        names.check([*out["current"], *(t for l in lines for t in (l["project"], l["text"]))], out["skills"])
        return out

    return _write_with_qa(job, write, retry, "T&S Gemini", besides=", besides his current Trust & Safety role")


def make_ts_resume(filename, content):
    roles = [
        (*TS_CURRENT_HDR, content["current"]),
        (*TS_HCL_HDR,     content["hcl_java"] + content["hcl_prod"]),
    ]
    make_resume(filename, [], content["skills"], content["projects"], CERTS,
                roles=roles, exp_header=TS_EXP_HEADER,
                page_break_before_certs=False)


# ═══════════════════════════════════════════════════════════════════
# PDF LAYOUT (unchanged)
# ═══════════════════════════════════════════════════════════════════
def make_resume(filename, exp_bullets, skills, proj_list, certs,
                roles=None, exp_header="Professional Experience  —  3.5 Years",
                page_break_before_certs=True, tight=0):
    # tight: 0 = the normal look, 1 and 2 = a little less space, for a long page 1.
    # roles: optional list of (left_header, right_dates, bullets). When None,
    # the single HCL role is rendered from exp_bullets (every domain except
    # Trust & Safety uses this default path).
    text = " ".join([*exp_bullets, *skills, *certs, *(x for t, bl in proj_list for x in (t, *bl)),
                     *(x for left, _, bl in roles or [] for x in (left, *bl))])
    confidential = re.search(f"{_NEVER_NAMED}|{_PLATFORMS}", text)
    if confidential:
        raise ValueError(f"not written: it names {confidential.group(0)}")

    # Always use compress=0 so the PDF is never < 8 KB.
    # (compress=1 can produce tiny PDFs whose story is already consumed when
    # we try to rebuild, resulting in a blank 931-byte file.)
    doc = SimpleDocTemplate(filename, pagesize=A4,
        leftMargin=1.6*cm, rightMargin=1.6*cm,
        topMargin=1.3*cm, bottomMargin=1.3*cm,
        compress=0)
    W = doc.width

    RULE_COLOR = colors.HexColor("#222222")
    SUB_COLOR  = colors.HexColor("#555555")

    name_s      = ParagraphStyle("name",  fontName="Helvetica-Bold", fontSize=20, textColor=BLACK, alignment=TA_CENTER, spaceAfter=2,  leading=24, letterSpacing=0.6)
    contact_s   = ParagraphStyle("con",   fontName="Helvetica",      fontSize=9.5, textColor=SUB_COLOR, alignment=TA_CENTER, spaceAfter=0,  leading=12)
    size, lead, gap, before = [(10, 13.5, 2, 10), (10, 12.6, 1.5, 8), (9.6, 11.9, 1.2, 7)][tight]
    sec_s       = ParagraphStyle("sec",   fontName="Helvetica-Bold", fontSize=10.5, textColor=BLACK, alignment=TA_LEFT, spaceAfter=2,  spaceBefore=before, leading=13, letterSpacing=1.2, keepWithNext=1)
    job_left_s  = ParagraphStyle("jl",    fontName="Helvetica-Bold", fontSize=10.5, textColor=BLACK, alignment=TA_LEFT,  leading=13)
    job_right_s = ParagraphStyle("jr",    fontName="Helvetica",      fontSize=9.5,  textColor=SUB_COLOR, alignment=TA_RIGHT, leading=13)
    bullet_s    = ParagraphStyle("bul",   fontName="Helvetica",      fontSize=size,   textColor=BLACK, alignment=TA_LEFT, leading=lead, spaceAfter=gap, leftIndent=12, firstLineIndent=-10)
    skill_s     = ParagraphStyle("sk",    fontName="Helvetica",      fontSize=size,   textColor=BLACK, alignment=TA_LEFT, leading=lead, spaceAfter=gap)
    proj_s      = ParagraphStyle("pt",    fontName="Helvetica-Bold", fontSize=10.5, textColor=BLACK, alignment=TA_LEFT, spaceAfter=1, spaceBefore=5, leading=13, keepWithNext=1)
    cert_s      = ParagraphStyle("cert",  fontName="Helvetica",      fontSize=10,   textColor=BLACK, alignment=TA_LEFT, leading=13.5, spaceAfter=2, leftIndent=12, firstLineIndent=-10)

    def section_header(title):
        # Left-aligned section title with a thin rule below — cleaner than centered+underlined
        para = Paragraph(title.upper(), sec_s)
        rule = HRFlowable(width="100%", thickness=0.6, color=RULE_COLOR, spaceBefore=0, spaceAfter=4, lineCap="round")
        rule.keepWithNext = True
        return [para, rule]

    def role_header(left_text, right_text):
        tbl = Table([[Paragraph(left_text, job_left_s), Paragraph(right_text, job_right_s)]],
                    colWidths=[W * 0.70, W * 0.30])
        tbl.setStyle(TableStyle([
            ("VALIGN",        (0,0),(-1,-1),"MIDDLE"),
            ("LEFTPADDING",   (0,0),(-1,-1),0), ("RIGHTPADDING",(0,0),(-1,-1),0),
            ("TOPPADDING",    (0,0),(-1,-1),0), ("BOTTOMPADDING",(0,0),(-1,-1),2),
        ]))
        return tbl

    story = []
    story.append(Paragraph("HARIRAMAKRRISHNAN RAMACHANDRAN", name_s))
    story.append(Paragraph(
        '+353 89 970 6156  &nbsp;•&nbsp;  hariramakrrish@gmail.com  &nbsp;•&nbsp;  '
        'Dublin, Ireland  &nbsp;•&nbsp;  <b>Stamp 1G — Full-Time Work Eligible</b>', contact_s))

    story += section_header(exp_header)
    if roles is None:
        roles = [("Software Engineer  —  HCL Technologies, Chennai, India", "Sep 2021 – Jan 2025", exp_bullets)]
    for i, (left, right, rbullets) in enumerate(roles):
        if i:
            story.append(Spacer(1, 5))
        story += [role_header(left, right), Spacer(1, 3)]
        story[-2].keepWithNext = story[-1].keepWithNext = True
        for b in rbullets:
            story.append(Paragraph(f"•&nbsp;&nbsp;{b}", bullet_s))

    story += section_header("Skills")
    for sk in skills:
        story.append(Paragraph(sk, skill_s))

    story += section_header("Projects")
    for ptitle, pbullets in proj_list:
        story.append(Paragraph(ptitle, proj_s))
        for b in pbullets:
            story.append(Paragraph(f"•&nbsp;&nbsp;{b}", bullet_s))

    story += section_header("Education")
    story += [role_header("M.Sc. Data Analytics  —  National College of Ireland, Dublin", "Feb 2026"), Spacer(1, 2)]
    story[-2].keepWithNext = story[-1].keepWithNext = True
    story.append(role_header("B.E. Computer Science  —  SNS College of Technology, Coimbatore, India", "2021"))

    # Force Certifications onto page 2 — page 1 ends after Education.
    if page_break_before_certs:
        story.append(PageBreak())
    story += section_header("Certifications")
    for c in certs:
        story.append(Paragraph(f"•&nbsp;&nbsp;{c}", cert_s))

    doc.build(story)
    # A long page 1 runs over, and the page break then makes a third page. Less space first; if
    # that isn't enough, Certifications follow right after Education: two pages are the limit.
    if page_break_before_certs and doc.page > 2:
        return make_resume(filename, exp_bullets, skills, proj_list, certs, roles, exp_header,
                           page_break_before_certs=tight < 2, tight=tight + 1 if tight < 2 else 0)

    # ── Minimum-size guard for portals that reject tiny files ──────────────
    # Some applicant-tracking systems (e.g. IrishJobs.ie via Reperio Talent)
    # enforce a minimum file size — IrishJobs requires ≥8 KB. Our typical
    # uncompressed PDF lands around 5-6 KB, which gets rejected as "Upload
    # failed". Append PDF comment bytes after %%EOF until the file is at
    # least 10 KB (safety margin above the 8 KB floor we've seen).
    #
    # PDF readers ignore any bytes after the trailing %%EOF marker, so this
    # is safe and does not affect the visible content of the resume.
    MIN_BYTES = 10 * 1024
    try:
        cur = os.path.getsize(filename)
        if cur < MIN_BYTES:
            pad_needed = MIN_BYTES - cur
            # PDF comments start with `%` and run to the next newline. We
            # write one big comment block of harmless filler bytes.
            pad_line = b"% padding " + (b"X" * 64) + b"\n"
            n_lines = (pad_needed // len(pad_line)) + 1
            with open(filename, "ab") as fh:
                fh.write(b"\n")
                fh.write(pad_line * n_lines)
    except OSError:
        pass


# ═══════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════
def generate_for_jobs(jobs_to_generate=None, force_regen=False, deadline=None):
    """
    Generate PDFs for the given list of jobs (or all jobs in jobs.json).

    force_regen=True  → delete existing PDF and regenerate (used when a JD was
                        just fetched and we want to upgrade from the static template).
    deadline          → epoch seconds; stop starting new resumes after it, so a
                        long batch can't push the daily workflow past GitHub's
                        6-hour limit. Jobs left over still have no PDF and get
                        one on the next daily run (or via "Make resume").

    Returns {resume file name: "ai", "template" or "error"} for the ones it worked on.
    """
    made = {}
    if not os.path.exists(JOBS_FILE):
        print("No jobs.json found — run search_jobs.py first.")
        return made

    with open(JOBS_FILE) as f:
        all_jobs = json.load(f)

    targets = jobs_to_generate if jobs_to_generate is not None else all_jobs

    use_ai = _ai_available()
    if use_ai:
        print(f"  🤖  Gemini AI generation enabled ({_model()})")
    else:
        print(f"  📋  Using static templates (set GEMINI_API_KEY to enable AI generation)")

    generated = skipped = errors = ai_ok = ai_fallback = 0
    failed_qa = []
    QA_RETRIED.clear()
    permanent_ai_failures = 0     # consecutive

    def _note_ai_failure(e):
        nonlocal use_ai, permanent_ai_failures
        if isinstance(e, FailedQA):
            failed_qa.append(_number_of(job))
            print(f"  ⚠  FAILED_QA {_number_of(job)}: two answers named the hiring company or used a banned word, so this one is from the static content bank")
        if any(k in str(e) for k in _PERMANENT_AI_ERRORS):
            permanent_ai_failures += 1
            if permanent_ai_failures >= AI_PERMANENT_FAILURE_LIMIT and use_ai:
                use_ai = False
                print(f"  ⛔  Gemini rejected {AI_PERMANENT_FAILURE_LIMIT} jobs in a row with the same kind of "
                      f"error; using templates for the rest of this run. Last error: {str(e)[:200]}")
        else:
            permanent_ai_failures = 0

    for n, job in enumerate(targets):
        if deadline and time.time() > deadline:
            print(f"\n  ⏱  Resume time budget used up: {len(targets) - n} resumes left for the next run")
            break
        # Auto-assign resume filename if missing
        if not job.get("resume"):
            company = job.get("company", "unknown")
            title   = job.get("title", "role")
            job["resume"] = f"hari_{slug(company)}_{slug(title)}.pdf"

        fname = os.path.join(RESUME_DIR, job["resume"])

        if os.path.exists(fname) and not force_regen:
            skipped += 1
            continue

        # ── Trust & Safety: dedicated two-role format ──────────────
        if get_role_key(job.get("category", ""), job.get("title", "")) == "trust_safety":
            content, how = TS_STATIC, "template"
            if use_ai and not _DAILY_QUOTA_HIT:
                try:
                    content, how = generate_ts_ai_content(job), "ai"
                    ai_ok += 1
                    permanent_ai_failures = 0
                    print(f"  ✓  [AI T&S]  {job['company']} — {job['title']}")
                except Exception as e:
                    print(f"  ⚠  [T&S fallback]  {job['company']} — {job['title']}  ({e})")
                    ai_fallback += 1
                    _note_ai_failure(e)
            try:
                make_ts_resume(fname, content)
                generated += 1
            except Exception as e:
                print(f"  ✗  {job['company']} — {job['title']}  ERROR: {e}")
                errors += 1
                how = "error"
            made[job["resume"]] = how
            continue

        # ── Try AI path first ──────────────────────────────────────
        bullets = skills = projects = None
        if use_ai and not _DAILY_QUOTA_HIT:
            try:
                bullets, skills, projects = generate_ai_content(job)
                ai_ok += 1
                permanent_ai_failures = 0
                print(f"  ✓  [AI]  {job['company']} — {job['title']}")
            except Exception as e:
                print(f"  ⚠  [AI fallback]  {job['company']} — {job['title']}  ({e})")
                ai_fallback += 1
                _note_ai_failure(e)

        # ── Without AI: his own lines that fit this ad best ────────
        how = "ai" if bullets is not None else "template"
        if bullets is None:
            bullets, skills, projects = pick_for_the_ad(job)
            if not use_ai:
                print(f"  ✓  [tmpl] {job['company']} — {job['title']}")

        try:
            make_resume(fname, bullets, skills, projects, CERTS)
            generated += 1
        except Exception as e:
            print(f"  ✗  {job['company']} — {job['title']}  ERROR: {e}")
            errors += 1
            how = "error"
        made[job["resume"]] = how

    print(f"\n✅  Generated: {generated}  |  Skipped: {skipped}  |  Errors: {errors}")
    if _ai_available():
        print(f"    AI success: {ai_ok}  |  Needed the QA retry: {len(QA_RETRIED)}  |  Fell back to the static bank: {ai_fallback}"
              + (f"  |  FAILED_QA: {', '.join(failed_qa)}" if failed_qa else ""))
    return made


if __name__ == "__main__":
    generate_for_jobs()
