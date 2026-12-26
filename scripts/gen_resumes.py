#!/usr/bin/env python3
"""
Generate tailored PDF resumes for every job in web/data/jobs.json.

Primary path  : Google Gemini API (gemini-2.5-flash-lite) with the elite
                recruiter system prompt generates unique bullets / skills /
                projects per job, using the stored JD + title + company.
                Requires GEMINI_API_KEY env var.

Fallback path : Static role-based content banks (no API key needed). Used when
                the API key is absent or the API call fails.

Layout: Vishnu-format, Times font, A4.
"""
import os, re, json, time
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


# ── Elite recruiter system prompt (sent on every Gemini call) ─────────────────
ELITE_SYSTEM_PROMPT = """You are an elite, executive-level technical recruiter specializing in matching software engineers and data analysts with high-tier banking, fintech, and enterprise tech positions. Your task is to analyze the user's canonical profile (HARI_PROFILE) and a specific Job Description (JD), then output perfectly tailored resume content.

CRITICAL WRITING STYLE RULES:
1. NO AI FLUFF OR BUZZWORDS: Absolutely never use the words 'spearheaded', 'leveraged', 'leveraging', 'utilized', 'utilising', 'testament', 'revolutionized', 'fostered', 'dynamic', 'robust', 'driven', 'cutting-edge', or 'proven track record'. If you use any of these, the generation is a failure.

1b. NEVER NAME THE HIRING COMPANY ANYWHERE IN THE RESUME. The JD is from a target company — do NOT mention that company's name in experience bullets, skills, or project names/bullets. Phrases like "customers on the Chalk platform", "built for Stripe", "JP Morgan Risk Engine" are dead giveaways. Hari worked at HCL Technologies, not at the hiring company. Refer to customers/products only in generic terms ("enterprise customers", "the ML platform", "internal feature store", etc.).
2. NATURAL BULLET WRITING: Lead each bullet with a strong past-tense verb, never repeating a starting verb in the same resume. Say what he did, with what, for whom and why. NO FIGURES: nobody measured his results, so no percentages, volumes, times, money, model scores, or numbers of users, people and servers.
3. ABSOLUTE TRUTH: Bullets and projects claim only tools and work that HARI_PROFILE names. He has to back up every line in the interview. If the JD asks for something he hasn't done, show the closest work he has done, in the JD's words, and put the JD's term in the skills array. Never claim a tool, a kind of work, a client or a result that isn't in the profile.
4. ATS KEYWORD MATCHING — SKILLS ARRAY MUST BE COMPLETE: The skills array is the ATS keyword sink — it MUST contain EVERY technical skill, tool, language, framework, methodology, or named technology mentioned in the JD, in the JD's exact spelling (no synonyms). This is the one place where 100% JD coverage is required, and the ONLY place for tools he hasn't used. If the JD names TypeScript, Node.js, NestJS, Rust, Kubernetes, PostgreSQL, Power BI, ML Ops — every one of those goes into the skills array. The experience bullets can be selective; the skills array cannot.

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

6. PROJECT-DOMAIN MATCH: Both projects must suit the JD: the topic comes from the
   JD, the tools come from the profile. For a cloud JD, both are about deploying,
   monitoring and automating with AWS, Docker and Jenkins — NOT "Payment
   Processing and Reconciliation".

FEW-SHOT TRAINING EXAMPLES:

Example 1 (Payments operations dashboard — banking JD)
- JD Requirement: 'Experience handling financial message queues, payment workflows, or transaction monitoring.'
- POOR AI OUTPUT: 'Leveraged SWIFT messaging and ISO 20022 standards to handle financial data safely and dynamically.'  ← FORBIDDEN: never name SWIFT, MT103, ISO 20022, SEPA, PSD2.
- POOR AI OUTPUT 2: 'Built Kafka consumers for a payments dashboard, sustaining 99.9% uptime.'  ← FORBIDDEN: he hasn't used Kafka, and nobody measured the uptime.
- EXCELLENT TAILORED OUTPUT: 'Built <b>Spring Boot</b> services for a payments operations dashboard that flag failed and stuck payment messages, so that the operations team could act on them early.'

Example 2 (Data Engineering / Optimization — analytics JD)
- JD Requirement: 'Strong SQL skills and ability to optimize database query performance for large datasets.'
- POOR AI OUTPUT: 'Spearheaded the optimization of SQL database queries to make data processing fast.'
- EXCELLENT TAILORED OUTPUT: 'Rewrote slow report queries in <b>Oracle</b> and PostgreSQL with better joins and indexes, so that the daily operational reports were ready on time.'

Example 3 (IoT / Device Backend — a JD full of tools he hasn't used)
- JD Requirement: 'Device identity, authentication and security; large-scale Linux device fleet management; TypeScript (Node.js / NestJS), PostgreSQL, Rust, Kubernetes.'
- POOR AI OUTPUT (invented work): 'Designed mutual-TLS device identity for a 5,000-node Linux controller fleet with a NestJS auth service.'  ← He never did this. It falls apart at the first interview question.
- EXCELLENT TAILORED OUTPUT: 'Supported <b>Java</b> services on <b>Linux</b> servers: read logs, automated health checks with shell scripts and shipped fixes through Jenkins.'
  and in skills: 'TypeScript, Node.js, NestJS, Rust, Kubernetes, PostgreSQL, device identity, fleet management.'

Example 4 (ML feature platform — customer-facing engineering JD, demonstrates the first rule + HC-1 + HC-2)
- JD: 'Forward Deployed Engineer at an ML feature-platform startup. Build feature pipelines for customers in fraud, recommendations, healthcare. Work pre-sales and post-sales with customer engineering teams. Python, SQL, Kubernetes, ML/MLOps a plus.'

- POOR AI OUTPUT:
    'Trained a gradient-boosted classifier on 280k transactions at HCL, reaching 0.86 AUC.'  ← he trained models in his MSc, not at HCL, and there is no such score.
    'Ran post-sales demos for two customer engineering teams.'  ← he never did pre-sales or post-sales.
    'Deployed feature pipelines to a Kubernetes cluster (EKS) with Helm.'  ← not his tools.

- EXCELLENT TAILORED OUTPUT:
    bullets[0]: 'Gathered data requirements with the client's operations teams and business analysts, and turned them into <b>Python</b> and SQL pipelines.'  ← HC-2 ✓
    bullets[1]: 'Built <b>ETL pipelines</b> in Python that clean, join and validate transaction records from PostgreSQL and Oracle.'
    bullets[2]: 'Developed <b>Java Spring Boot</b> REST APIs that give other applications access to the processed data, with request validation.'
    bullets[3]: 'Supported <b>UAT</b> with the client's users, explained findings in plain language and followed up on open issues after go-live.'  ← HC-2 ✓
    bullets[4]: 'Automated data quality checks and scheduled runs with <b>Jenkins</b>, so that bad records were caught before they reached reports.'
    bullets[5]: 'Wrote runbooks and guides in <b>Confluence</b> that the client's support team used for recurring issues.'
    bullets[6]: 'Packaged services with <b>Docker</b> and deployed them to AWS EC2, with alarms in CloudWatch.'  ← HC-5 7th-bullet ✓

    projects[0] (Fraud Detection on Transaction Data (MSc Data Analytics)):
      'Derived features such as payment frequency, amount and location changes from transaction records with <b>pandas</b> and SQL.'
      'Trained and compared logistic regression and gradient boosting in <b>scikit-learn</b>, with class weights for the few fraud cases.'  ← HC-1 ✓
      'Judged both with cross-validation, precision, recall and ROC AUC, and explained which features mattered most.'

    projects[1] (Payments Microservices Platform (Personal Project)):
      'Built <b>Spring Boot</b> services in Java 17 behind a Spring Cloud Gateway that handles routing, JWT authentication and circuit breakers.'
      'Designed a payment service that calls the fraud-check, account and notification services through <b>OpenFeign</b>.'
      'Ran the whole platform with one Dockerfile per service and <b>Docker Compose</b>.'

    skills: Kubernetes, MLOps, feature store, pre-sales, post-sales and every other term in the JD.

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
        ]),
        ("Data Access API (Personal Project)", [
            "Developed a <b>FastAPI</b> service that serves cleaned datasets from PostgreSQL to other applications.",
            "Added request validation, structured logging and automated tests, and packaged the service with <b>Docker</b>.",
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
        ]),
        ("Customer Behaviour Analysis (MSc Data Analytics)", [
            "Explored customer transaction data in <b>Python</b> (pandas, NumPy) and R to find segments and buying patterns.",
            "Compared the segments with statistical tests and presented the results in <b>Tableau</b>.",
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
        ]),
        ("Health Check and Log Analysis Automation (HCL Technologies)", [
            "Wrote <b>Python</b> and shell scripts that check services and scan logs for known errors, scheduled with cron.",
            "Added alerts and short summaries for the support team, replacing manual morning checks.",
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
        ]),
        ("Routine Check Automation (HCL Technologies)", [
            "Wrote <b>Python</b> and shell scripts for daily service checks and log reviews, scheduled with cron.",
            "Sent alerts and summaries to the support team when a check failed.",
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
        ]),
        ("Containerised Microservices Platform (Personal Project)", [
            "Packaged seven <b>Spring Boot</b> services with one Dockerfile each and ran them together with <b>Docker Compose</b>.",
            "Put a <b>Spring Cloud Gateway</b> in front for routing, JWT authentication and circuit breakers, so that one slow service doesn't stop the others.",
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
        ]),
        ("Data Validation Checks (HCL Technologies)", [
            "Wrote <b>SQL</b> and Python checks that compare records between connected systems and list the differences.",
            "Used the results in UAT sign-off with business stakeholders.",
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
        ]),
        ("Account Overview Web App (Personal Project)", [
            "Built a <b>React</b> and TypeScript app with account, payment and history pages on a Spring Boot microservices back end.",
            "Handled sign-in with <b>JWT</b> and wrote reusable form and table components.",
        ]),
    ],
},
}

# ═══════════════════════════════════════════════════════════════════
# STATIC FALLBACK: role key picker
# ═══════════════════════════════════════════════════════════════════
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
    if "production support" in cat or "prod support" in cat: return "prod_support"
    if "it support" in cat or "it " in cat:                  return "it_support"
    if "support" in cat:                                     return "prod_support"
    if "full stack" in cat:                                  return "full_stack"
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

# Hari's current employer, and that employer's client: never on any resume.
_EMPLOYER = r"\b(?i:accenture)\b"
_CLIENT   = (r"(?:\b(?:Meta|META)\b(?!-|\s+(?:tags?|descriptions?|data|analys[ei]s|learning|programming|model\w*)\b)"
             r"|\b(?i:facebook|instagram|whatsapp|oculus)\b)")
_CLIENT   = rf"{_CLIENT}(?:(?:\s*[,/&]\s*|\s+)(?:(?:and|or)\s+)?{_CLIENT})*"      # "Facebook, Instagram and WhatsApp"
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
            unclear = name.lower() in _ALSO_A_TECHNOLOGY or (" " not in name and _is_ordinary_word(name, ad))
            (self.limited if unclear else self.blocked).append(rx)
        self.blocked = [(rx, "the company") for rx in self.blocked + [_EMPLOYER]] + [(_CLIENT, "a large-scale online platform")]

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


def _rewrite_note(names_found):
    return ("\n\nYOUR LAST ANSWER WAS REJECTED because it describes work at a company where he never worked: "
            + "; ".join(f'"…{n}…"' for n in names_found[:4])
            + ". Write the whole JSON again. Never name that company, its products or its teams, and never write "
              "\"the company\". Describe comparable work in general terms, as done at HCL Technologies.")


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


def _second_look(client, company, bullets, projects):
    """For Amazon, MongoDB and the like. Their names are also skills, so ForbiddenNames can't tell
    "deployed to AWS" from "built a new AWS service", and "within the Direct Connect service" names
    no company at all. The model reads its answer again and rewrites the lines only an insider
    could have written. If that fails, the answer stays as it is."""
    lines   = _in_one_list(bullets, projects)
    prompt  = _SECOND_LOOK.format(company=company, lines="\n".join(f"{n}. {t}" for n, t in enumerate(lines, 1)))
    changed = _rewrite_lines(client, prompt, lines, keep=lambda old, new: (
        "AWS" not in new and bool(_AWS_AS_A_TOOL.search(re.sub(r"</?b>", "", old)))))
    if changed:
        print(f"     second look: {changed} line(s) put in general terms")
    return _as_before(lines, bullets, projects)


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


_NOT_HIS = re.compile(rf"(?<!\w)(?:(?i:{_any_of(_SKILLS_ONLY)})|{_any_of(_SKILLS_ONLY_AS_WRITTEN)})(?![\w+#]|-?[Ll]ive\b)"
                      r"|(?<!\w)C(?=/C\+\+|, C\+\+| and C\+\+| code\b| programming\b)")
_NOT_AT_HCL = re.compile(rf"(?i)(?<!\w)(?:{_any_of(_PROJECTS_ONLY)}|(?:trained|training)\b[^.;]*\bmodels?)(?!\w)")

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


def _cannot_back_up(line, project=False, ad=""):
    """The words in this line that he couldn't back up in an interview."""
    text  = re.sub(r"</?b>", "", line)
    found = [m.group(0) for m in _NOT_HIS.finditer(text)]
    if not project:
        found += [m.group(0) for m in _NOT_AT_HCL.finditer(text)]
    found += [m.group(0).strip(" .,") for m in _FIGURE.finditer(_NOT_A_FIGURE.sub(" ", text))]
    found += sorted(w for w in _tool_names(text) & _tool_names(ad) if w.lower() not in _KNOWN_CAPITALS)
    return list(dict.fromkeys(found))


_BACKED_LOOK = """You check a resume before it is sent. The candidate has to back up every line in the interview, so a line may only claim work and tools from his real background:
{profile}
A line is WRONG if it claims any of these:
1. a tool, platform, language, standard or method that his background doesn't mention
2. a kind of work that his background doesn't mention, for example: installing or repairing hardware, running networks, supporting laptops and printers, embedded software, laboratory or factory work, security testing, sales, onboarding customers, owning a product, mentoring or managing people, setting company policy
3. HCL work for anyone but the banking client (a hospital, a factory, a shop, an airline)
4. a result or size that nobody measured: a percentage, a volume, a number of users, servers, people or hours, money, a model score
In EXPERIENCE lines, and in projects marked "(HCL Technologies)", these are wrong too: Power BI, Tableau, R, scikit-learn, machine learning, Flask, FastAPI, Spring Cloud, OpenFeign, JWT. He knows them from his MSc and his own projects, not from HCL.
{known}
Rewrite every WRONG line so that he can back it up:
- Take out only what is wrong and keep the rest: the subject, the wording, the length and one or two <b> tags. "Deployed <b>Java services</b> to Kubernetes with Helm, cutting release time by 40%" becomes "Deployed <b>Java services</b> as Docker containers on AWS EC2 through Jenkins".
- If nothing true is left of a line, describe other HCL work of his that fits the job "{title}" and isn't in the other lines.
- An experience line starts with a past-tense verb that no other line starts with. A project title stays short and keeps its "(...)" ending.
- Never mention what he lacks.
Leave the lines that are fine out of your answer.

{lines}

Answer with JSON only: {{"rewrite": [{{"line": 3, "why": "never used Kubernetes", "text": "the new line"}}]}}, or {{"rewrite": []}} if every line is fine."""


def _rewrite_lines(client, prompt, lines, keep=lambda old, new: False):
    """Asks the model which of these lines are wrong and puts its new ones in place.
    Returns how many changed. If the call fails, the lines stay as they are."""
    for attempt in range(2):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=prompt,
                config=_genai_types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2),
            )
            changed = 0
            for fix in json.loads(response.text or "")["rewrite"]:
                n, new = fix["line"], fix["text"]
                if (isinstance(n, int) and 1 <= n <= len(lines) and isinstance(new, str)
                        and 0 < len(new.strip()) <= 2 * len(lines[n - 1]) + 60 and not keep(lines[n - 1], new)):
                    lines[n - 1] = new.strip() if new.count("<b>") == new.count("</b>") else re.sub(r"</?b>", "", new).strip()
                    changed += 1
            return changed
        except Exception as e:
            if attempt:
                print(f"  ⚠  second look skipped: {str(e)[:120]}")
            elif "PerDay" not in str(e):
                time.sleep(20 if "RESOURCE_EXHAUSTED" in str(e) else 2)
    return 0


def _in_one_list(bullets, projects):
    return [*bullets, *(t for title, bl in projects for t in (title, *bl))]


def _as_before(lines, bullets, projects):
    rest = iter(lines)
    return [next(rest) for _ in bullets], [(next(rest), [next(rest) for _ in bl]) for _, bl in projects]


def _is_hcl(title):
    return "HCL" in title


def _unbacked_lines(bullets, projects, ad):
    """{line number: the words he can't back up}, counted through bullets and projects."""
    hcl   = [True] * len(bullets) + [_is_hcl(title) for title, bl in projects for _ in (title, *bl)]
    found = [_cannot_back_up(t, project=not h, ad=ad) for t, h in zip(_in_one_list(bullets, projects), hcl)]
    return {n: words for n, words in enumerate(found, 1) if words}


def _only_backed(client, job_title, ad, role, bullets, projects):
    """The answer with only work and tools he can back up. The model corrects its own lines: always
    once, because no list knows every kind of work, and again if something listed is left. What is
    wrong after that makes way for a true line from the templates."""
    projects = _label_projects(projects)
    for attempt in range(2):
        wrong = _unbacked_lines(bullets, projects, ad)
        if attempt and not wrong:
            break
        lines   = _in_one_list(bullets, projects)
        listed  = ["EXPERIENCE LINES:"] + [f"{n}. {t}" for n, t in enumerate(lines, 1)]
        listed.insert(len(bullets) + 1, "PROJECT LINES (each title, then its bullets):")
        known   = "".join(f'\nLine {n} is certainly wrong because of: {", ".join(words)}.' for n, words in wrong.items())
        changed = _rewrite_lines(client, _BACKED_LOOK.format(profile=HARI_PROFILE.split("Education:")[0], known=known + "\n" if known else "",
                                                             title=job_title, lines="\n".join(listed)), lines)
        bullets, projects = _as_before(lines, bullets, projects)
        projects = _label_projects(projects)
        if changed:
            print(f"     backed up: {changed} line(s) reworded")
    return _swap_unbacked(role, ad, bullets, projects)


_FROM_HIS_MSC = re.compile(r"(?i)(?<!\w)(?:power bi|dax|power query|tableau|rstudio|scikit-learn|sklearn|machine learning|classifier|"
                           r"(?:predictive|classification|regression) model|a/b test|hypothesis test)")


def _label_projects(projects):
    """Where he did a project, at the end of its title. HCL work has none of his MSc's or his own projects' tools."""
    out = []
    for title, lines in projects:
        head, label = re.fullmatch(r"(.*?)\s*(\([^()]*\))?\s*", title, re.S).groups()
        text = " ".join([title, *lines])
        if label not in ("(HCL Technologies)", "(MSc Data Analytics)", "(Personal Project)"):
            head, label = (head, "(MSc Data Analytics)") if label and "MSc" in label else (title.strip(), "(Personal Project)")
        if _is_hcl(label) and _NOT_AT_HCL.search(re.sub(r"</?b>", "", text)):
            label = "(MSc Data Analytics)" if _FROM_HIS_MSC.search(re.sub(r"</?b>", "", text)) else "(Personal Project)"
        out.append((f"{head} {label}", lines))
    return out


def _swap_unbacked(role, ad, bullets, projects):
    """Lines that still claim something he can't back up make way for true ones from the templates."""
    template = CONTENT.get(role) or {"bullets": TS_STATIC["hcl_java"] + TS_STATIC["hcl_prod"], "projects": TS_STATIC["projects"]}
    words    = lambda t: set(re.findall(r"[a-z]{4,}", re.sub(r"</?b>", "", t).lower()))
    good     = [b for b in bullets if not _cannot_back_up(b, ad=ad)]
    swapped  = len(bullets) - len(good)
    bullets  = [b if b in good else None for b in bullets]
    for n, line in enumerate(bullets):
        spare = [b for b in template["bullets"] if b not in bullets]
        if line is None and spare:                 # the one that repeats the other lines least
            others = [words(b) for b in bullets if b]
            bullets[n] = min(spare, key=lambda b: max((len(words(b) & o) for o in others), default=0))
    out = []
    for title, lines in projects:
        ok = [t for t in lines if not _cannot_back_up(t, not _is_hcl(title), ad)]
        if len(ok) < min(2, len(lines)) or _cannot_back_up(title, not _is_hcl(title), ad):
            taken = {t for t, _ in out + projects}
            title, ok = next((p for p in template["projects"] if p[0] not in taken), (None, []))
            swapped += 1
        else:
            swapped += len(lines) - len(ok)
        if title:
            out.append((title, ok))
    if swapped:
        print(f"     backed up: {swapped} line(s) replaced from the template")
    return [b for b in bullets if b], out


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
    if attempt < retry:
        time.sleep(20 if "RESOURCE_EXHAUSTED" in msg else 3)
        return
    raise RuntimeError(f"{label}: {e}")


def generate_ai_content(job, retry=2):
    """
    Call Google Gemini (gemini-2.5-flash-lite) with the elite recruiter system
    prompt to generate resume bullets/skills/projects tailored to the JD.

    Returns (bullets, skills, projects_list) where projects_list is a list of
    (title_str, [bullet_str, ...]) tuples — same format make_resume() expects.

    Raises RuntimeError on unrecoverable error so the caller falls back to the
    static CONTENT templates.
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
        jd_block = f"""Full Job Description (pick and word his work for this job):
---
{description[:6000]}
---"""
    else:
        jd_block = (
            f"No JD body available. Infer reasonable requirements from: "
            f"Title='{title}', Company='{company}'."
        )

    user_content = f"""HARI_PROFILE (the truth — every bullet and project must trace back to it):
{HARI_PROFILE}

TARGET ROLE:
  Title   : {title}
  Company : {company_line}

  (Ignore any 'category' label inferred elsewhere — it is auto-assigned by the
  scraper and is frequently WRONG. The JD body below is the only thing to
  anchor on. A 'Payments Business Analyst' role must be written as a payments
  BA resume, not IT helpdesk, even if the scraper miscategorised it.)

{jd_block}

WHAT THIS RESUME HAS TO DO:
Get Hari shortlisted for this job, and hold up when the interviewer asks about
any line of it. So the skills array covers everything the JD names, and the
bullets show his real work, chosen and worded for this JD.

═══════════════════════════════════════════════════════════════════════
THE FIRST RULE — BULLETS AND PROJECTS CLAIM ONLY WHAT HE CAN BACK UP.
It comes before everything below. Lines that break it are thrown out.
═══════════════════════════════════════════════════════════════════════

R1. EXPERIENCE BULLETS are work he did at HCL, with these tools and no others:
      Java 8, Spring Boot, microservices, REST APIs, Hibernate/JPA, JUnit,
      Mockito, Maven; Python, pandas; SQL, PostgreSQL, MySQL, Oracle; React,
      Angular, JavaScript, TypeScript, HTML, CSS; AWS EC2, S3, Lambda and
      CloudWatch; Docker, Jenkins, Git; Linux, shell scripts, cron; Splunk,
      Dynatrace; ServiceNow, Jira, Confluence.
    The work: building, testing and fixing services; REST and database
    integrations; ETL jobs and scheduled reports; data validation and
    reconciliation; SQL tuning; monitoring and alerting; incident response and
    root cause analysis; releases and change control; requirements and UAT with
    business analysts and operations teams; code reviews; documentation and
    runbooks. The client was a bank.

R2. PROJECTS may also use what he learned in his MSc or built himself: Power BI,
    DAX, Power Query, Tableau, R, NumPy, scikit-learn, statistics, A/B testing,
    Flask, FastAPI, Spring Cloud Gateway, OpenFeign, JWT, Docker Compose.

R3. EVERY OTHER tool, platform, language, standard or method in the JD goes in
    the skills array and NOWHERE ELSE: Kubernetes, Terraform, Azure, GCP, Kafka,
    MongoDB, Grafana, AI, LLMs, RAG, Snowflake, C++, Go, Active Directory, etc.

R4. KINDS OF WORK he hasn't done are never claimed, however central they are to
    the JD: hardware, networks, laptops and printers, embedded or kernel code,
    laboratories, factories, security testing, sales, onboarding customers,
    mentoring or managing people. Show the closest work he has done instead.

R5. NO FIGURES in bullets or projects. Nobody measured his results, so there are
    no percentages, volumes, times, money, uptime, model scores, or numbers of
    users, people and servers, in digits or in words. Say what he did, with
    what, for whom and why.

This is no reason to sound modest. For each main task in the JD, take the work
in his profile that comes closest and describe it in the JD's own words:

  JD: "Improve observability with Prometheus and Grafana"
    ✓ "Improved the observability of Java services with <b>Splunk</b> dashboards
       and <b>CloudWatch</b> alarms, so that failing payment flows were spotted early."
    ✗ "Built Grafana dashboards on Prometheus metrics, cutting MTTR by 35%."
  JD: "Deploy microservices to Kubernetes with Terraform"
    ✓ "Packaged <b>Spring Boot</b> microservices as <b>Docker</b> images and released
       them to AWS EC2 through Jenkins pipelines."
  JD: "Build LLM applications with LangChain and RAG"
    ✓ "Wrote <b>Python</b> pipelines that collect, clean and validate records from
       several systems, ready for analysis."
  JD: "Resolve laptop, printer and Active Directory tickets"
    ✓ "Triaged and resolved user tickets in <b>ServiceNow</b> within SLA, and wrote
       Confluence guides for the recurring ones."
  In each case the tools he hasn't used (Grafana, Kubernetes, LangChain, Active
  Directory) are in the skills array.

STEP 0 — READ THE JD BEFORE WRITING ANYTHING.
Read it top to bottom and answer these four questions to yourself (do not
output the answers):

   Q1. WHAT DOES THIS COMPANY ACTUALLY DO AND WHAT DOES THIS TEAM BUILD?

   Q2. WHAT IS THE ROLE SHAPE? Pick exactly one:
         (i)   PURE ENGINEERING — backend SWE, platform, infra, ML eng.
         (ii)  CUSTOMER-FACING ENGINEERING — Forward Deployed Engineer,
                 Solutions Engineer, Customer Engineer, Sales Engineer,
                 Implementation Engineer, Developer Success / Advocate.
         (iii) DATA / ANALYTICS — Data Analyst, BI Analyst, Data Scientist.
         (iv)  BUSINESS ANALYST — requirements, stakeholder interviews,
                 process mapping, documentation.
         (v)   SUPPORT / TS — tickets, escalation, on-call, runbooks.

   Q3. WHICH SKILLS, TOOLS AND CONCEPTS DOES THE JD NAME?
       All of them go in the skills array, in the JD's exact wording. The ones
       in R1 also go in the experience bullets.

   Q4. WHAT ARE THE JD'S THREE MAIN TASKS, AND WHICH OF HIS REAL WORK IS CLOSEST
       TO EACH? Those are his three "JD task" bullets (HC-5).

If the JD is short or low-quality (e.g. scraped from Indeed / LinkedIn with
just a title and 2 lines), infer the role shape and stack from the job title
and the company name. Never assume "default backend SWE" — always derive
from the JD.

═══════════════════════════════════════════════════════════════════════
HARD CONSTRAINTS — VIOLATION = REJECT YOUR OWN OUTPUT AND REWRITE.
Before returning your JSON, verify each of these. If ANY fail, rewrite.
═══════════════════════════════════════════════════════════════════════

HC-1. IF THE JOB IS MACHINE LEARNING, AI OR DATA SCIENCE (not just any JD that
      mentions "training" or a "model"): one project, marked "(MSc Data
      Analytics)", trains and evaluates a model with scikit-learn. Say what it
      predicts, what data it learns from, which algorithms he compared and how he
      judged them (cross-validation, precision and recall, ROC AUC), without a
      score. The experience bullets show the data side: SQL, Python, ETL, data
      quality. He trained no models at HCL.

HC-2. IF THE ROLE SHAPE FROM STEP 0 Q2 IS CUSTOMER-FACING ENGINEERING: at least
      two experience bullets show his work with the client's people: gathering
      requirements with the client's operations teams and business analysts,
      supporting UAT with users, explaining incidents and fixes to stakeholders,
      helping users after go-live. Use the word "client", "users" or
      "stakeholders"; "cross-functional teams" doesn't count.

HC-3. NEITHER THE HIRING COMPANY'S NAME NOR THE LITERAL JD JOB TITLE may
      appear anywhere in the resume body. If your draft contains either,
      REJECT and rewrite. In the ad, the name has been replaced by "the
      company". Hari has NEVER worked there: his bullets are HCL work, never
      work on that company's own products, platform, fleet, teams or customers.

HC-3b. NEVER FABRICATE SPECIFIC NAMED REAL-WORLD CLIENT PROJECTS, SITES,
      OR LOCATIONS. Hari worked at HCL Technologies on a financial-services
      operations dashboard for an unnamed banking client. He has NEVER
      worked on:
        - any named Irish infrastructure project ("Drogheda WWTP",
          "Dublin Port Tunnel", "Mater Hospital expansion", "Dublin Metro",
          "Galway Bypass", "ESB Moneypoint", etc.)
        - any named bank's named programme ("JP Morgan AML Migration",
          "Mastercard Token Service Rollout", "AIB Core Banking Refresh",
          "Citi Velocity Platform", etc.)
        - any named hospital, council, university, or government project
        - any named product owned by the HIRING company (e.g. "Stripe
          Atlas", "Chalk Feature Store", "Cisco Webex Backend")
        - any named startup product Hari did not actually build
        - any specific named geographic site or facility
      If you need to describe project context, use GENERIC phrasing:
        ✓ "a regional infrastructure delivery programme"
        ✓ "a payments operations dashboard for a financial-services client"
        ✓ "an internal data-quality service for an enterprise customer"
        ✗ "the Drogheda WWTP upgrade"
        ✗ "the AIB SEPA migration"
        ✗ "the Mater Hospital EHR rollout"
      If your draft contains ANY proper noun that names a specific real-
      world project, site, location, government body, hospital, council,
      or third-party product Hari didn't personally build, REJECT and
      rewrite using generic phrasing.

HC-4. EVERY PROJECT TITLE ENDS WITH WHERE HE DID IT, exactly one of:
        "(HCL Technologies)"    only for the bank's payments operations dashboard
                                and its integrations, reports, monitoring, scripts
        "(MSc Data Analytics)"  for data analysis, dashboards and models
        "(Personal Project)"    for anything else he built himself
      His payments microservices platform (see "Own project" in the profile) is
      real code he can show: make it one of the two projects whenever the JD is
      about Java, back-end, full-stack, microservices or payments.

HC-5. EXACTLY 7 EXPERIENCE BULLETS, SPLIT BY ROLE CATEGORY. This is the SHAPE of
      the experience section — non-negotiable. Pick ONE category:
        "core"     = his strongest HCL work for that category, each bullet on a
                     different topic
        "JD tasks" = this JD's three main tasks, each shown through the closest
                     work from R1, in the JD's wording

      (a) JAVA / BACKEND-JAVA roles:
            3× core, ALL JAVA: Spring Boot REST APIs or microservices; the
                  persistence layer (this bullet MUST contain "Hibernate" or
                  "JPA"); object-oriented design and patterns with JUnit,
                  Mockito and Maven.
            3× JD tasks (code reviews, sprint planning and estimates, debugging,
                  SQL tuning, integrations — whatever THIS JD stresses).
            1× Docker / AWS / Jenkins.
            Python ETL, dashboards and pure support bullets don't belong here.
      (b) PYTHON / BACKEND-PYTHON roles:
            3× core: Python scripts and automation, ETL pipelines, pandas and SQL.
            3× JD tasks.
            1× Docker / AWS / Jenkins.
      (c) CLOUD / DEVOPS roles (cloud engineer, platform, DevOps, infra):
            3× core: AWS (EC2, S3, Lambda, CloudWatch), CI/CD with Jenkins,
                  automation with Python and shell scripts.
            3× JD tasks.
            1× Docker.
      (d) IT SUPPORT / HELPDESK / DESKTOP / ICT SUPPORT roles:
            4× JD tasks: tickets, triage, escalation, SLAs, user communication,
                  documentation — for business applications, not devices.
            3× other HCL support work that strengthens the application.
      (e) DATA ANALYST / DATA SCIENTIST / BI / ML roles:
            3× core: SQL and pandas analysis, ETL, scheduled reports, dashboards
                  and data quality.
            3× JD tasks.
            1× deployment, automation or AWS.
      (f) AI / GENAI / LLM ENGINEER roles:
            3× core, Java and Python together: back-end services, REST APIs, data
                  pipelines.
            3× JD tasks.
            1× Docker / AWS / Jenkins.
      (g) OTHER DEV (React / Vue / Angular / Frontend / Mobile / Full-Stack):
            3× core: React and Angular front-end work with TypeScript, on Spring
                  Boot REST APIs.
            3× JD tasks.
            1× Docker / Jenkins build and release.
      (h) SUPPORT / SRE / PRODUCTION-SUPPORT / INCIDENT-RESPONSE roles:
            3× core: P1/P2 incident response, monitoring with Splunk and
                  Dynatrace, root cause analysis, SLAs, ServiceNow.
            3× JD tasks.
            1× Linux and shell scripting.

      If the JD is outside software and data (hardware, industrial, laboratory,
      networks), use (h) or (c), whichever is closer.
      If the JD is a hybrid (e.g. "Full-Stack Java + AWS"), pick the dominant
      flavour from the title and primary responsibilities; do not invent a new
      split. Count your bullets: if not exactly 7, REJECT and rewrite.

HC-6. BOTH PROJECTS SUIT THE JD AND NOTHING UNRELATED. The topic comes from the
      JD, the tools come from R1 and R2. Both belong to the JD's category:
      (a) JAVA          → Spring Boot, Hibernate/JPA, REST APIs, JUnit
      (b) PYTHON        → Python, pandas, FastAPI or Flask, PostgreSQL
      (c) CLOUD/DEVOPS  → AWS, Docker, Jenkins, Linux, CloudWatch, scripts
      (d) IT SUPPORT    → tickets, knowledge base, monitoring, scripts
      (e) DATA/DS/BI    → SQL, ETL, pandas, Power BI, Tableau, statistics
      (f) AI/ML         → Python, scikit-learn, a model served with FastAPI
      (g) FRONTEND/WEB  → React or Angular, TypeScript, REST APIs
      (h) SRE/SUPPORT   → monitoring, alerting, incidents, runbooks, automation

═══════════════════════════════════════════════════════════════════════
FINAL VERIFICATION CHECKLIST — RUN THIS BEFORE RETURNING JSON.
═══════════════════════════════════════════════════════════════════════
Walk through every one of these. If any fail, fix and re-check.
  □ R1–R4: every tool and task in the bullets and projects is in the profile.
           Read each line and ask: "Did he use this at HCL?"
  □ R5: no digits in bullets and projects, except in names (Java 8, EC2, P1/P2).
  □ Skills: every tool and concept the JD names is there.
  □ HC-3: hiring company name and JD job title appear NOWHERE in body.
  □ HC-4: both project titles end with one of the three labels.
  □ HC-5: exactly 7 experience bullets, composed per the category split.
          For Java JDs specifically, the Hibernate/JPA bullet exists.
  □ Banned fluff words absent: spearheaded, leveraged, leveraging,
    utilized, utilising, testament, revolutionized, fostered, dynamic,
    robust, driven, cutting-edge, proven track record.
  □ JSON is well-formed and matches the schema exactly.

═══════════════════════════════════════════════════════════════════════

INSTRUCTIONS:
1. SOUND LIKE A REAL ENGINEER. Each bullet describes ONE coherent piece of work,
   not two or three JD requirements crammed together. It leads with a strong
   past-tense verb (no repeats within the resume) and sounds like something Hari
   would say out loud in an interview. JD points he can't back up stay out of the
   bullets; the skills array covers them.

2. BE CONFIDENT ABOUT WHAT HE HAS DONE. Never use phrases like "exposure to",
   "familiarity with", "basic understanding", "willingness to learn",
   "interest in". State it plainly.

3. MIRROR THE JD'S WORDING for the work he has done: call it "observability",
   "data pipelines", "incident management" or "system integrations" if the JD
   does. ATS systems and recruiters match on exact strings. (The
   banking-standard names from the global forbidden list — SWIFT, MT103,
   ISO 20022, SEPA, PSD2, Open Banking, tokenization, cross-border payments,
   instant payments, BFSI — are NEVER written, even if the JD has them:
   paraphrase as "payments processing", "transaction message flows",
   "financial-services compliance".)

4. REFRAME REAL WORK TO THE JD'S ANGLE — production support → reliability /
   application support / incident management; ETL → data engineering / pipeline
   development; Splunk and Dynatrace dashboards → operational reporting;
   Confluence documentation → user guides / training material; REST APIs →
   system integrations; the payments dashboard → payments BA / domain analysis.

5. DON'T FALL BACK ON THE SAME BULLETS FOR EVERY JD. Do not default to "payments
   operations dashboard" unless the JD is about payments, operations or BI. Pick
   the work that answers this JD, and say what it was for.
     - DATA / ANALYTICS shape: lean toward querying, reports, data quality,
       explaining findings to the business.
     - BUSINESS ANALYST shape: requirements, documentation, UAT, change control.
     - SUPPORT / TS shape: ticket flow, escalation, runbooks, talking to users.
     - PURE ENGINEERING shape: building, testing, integrating, releasing.

6. PROJECT NAMES describe the problem or system in 4-7 words, like an internal
   project name. NEVER name a project after the hiring company, NEVER copy the
   JD's job title, no buzzwords such as "Real-Time", "At Scale", "AI-Powered".
   Each project has exactly 3 bullets of real-sounding work.
   DO NOT cite "ireland-jobs-tracker", any GitHub repo by name, or this
   resume-generation pipeline.

7. NEVER CONTRADICT THE JD — if the JD is "Payments BA", write a payments BA
   resume even if the scraper's 'category' label suggested something else.
   JD content is ground truth, category is noise.

8. FIXED FACTS — keep these exactly as written in the profile: candidate name,
   contact details, employer name & dates (HCL Sep 2021 – Jan 2025), education
   (MSc NCI Feb 2026, BE SNS College 2021), IELTS score, 3.5 years in total.
   Which work to show, the wording and the project topics are yours to choose.
9. Bullets must use <b>bold</b> tags around one or two key technologies (HTML).
10. Skill lines must follow this exact format:
   "<b>Category Name</b>  –  item1, item2, item3."
11. CRITICAL — Education: Hari's MSc is COMPLETED (Feb 2026). NEVER write "in progress",
   "currently pursuing", "currently completing", or any similar phrase. It is done.
12. CRITICAL — Never use the abbreviation "BEng". If you mention the degree, write
   "Bachelor of Engineering" or "BE" in full.
13. CRITICAL — Never use the word "Foundational" anywhere (e.g. not "Angular (Foundational)"
    or "Frontend (Foundational)"). Just write the skill name without qualifiers.

Return ONLY a valid JSON object with this exact structure (no markdown fences):
{{
  "bullets": [
    "Bullet 1 with <b>bold tech</b>: what he did, with what, and what it was for...",
    "Bullet 2...",
    "Bullet 3...",
    "Bullet 4...",
    "Bullet 5...",
    "Bullet 6...",
    "Bullet 7..."
  ],
  "skills": [
    "<b>Category</b>  –  skill1, skill2, skill3.",
    "<b>Category</b>  –  skill1, skill2.",
    "<b>Category</b>  –  skill1, skill2, skill3."
  ],
  "projects": [
    {{
      "title": "Project Name (HCL Technologies)",
      "bullets": [
        "Project bullet 1...",
        "Project bullet 2...",
        "Project bullet 3..."
      ]
    }},
    {{
      "title": "Project Name 2 (Personal Project)",
      "bullets": [
        "Project bullet 1...",
        "Project bullet 2...",
        "Project bullet 3..."
      ]
    }}
  ]
}}

Requirements: exactly 7 experience bullets, 5-7 skill lines, exactly 2 projects.
Return ONLY the JSON object — no markdown fences, no commentary."""

    note = ""
    for attempt in range(retry + 1):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=user_content + note,
                config=_genai_types.GenerateContentConfig(
                    system_instruction=ELITE_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    temperature=0.7,
                ),
            )
            raw = (response.text or "").strip()

            data     = json.loads(raw)
            bullets  = data["bullets"]
            skills   = data["skills"]
            projects = [(p["title"], p["bullets"]) for p in data["projects"]]
            bullets, projects = _only_backed(client, title, description, role, bullets, projects)
            if names.limited:
                bullets, projects = _second_look(client, company, bullets, projects)
            found = names.to_rewrite(*bullets, *skills, *(t for title_, bl in projects for t in (title_, *bl)))
            if found and attempt < retry:
                note = _rewrite_note(found)
                continue
            bullets  = [names.take_out(b) for b in bullets]
            projects = [(names.take_out(t), [names.take_out(b) for b in bl]) for t, bl in projects]
            bullets, projects = _swap_unbacked(role, description, bullets, projects)     # the second look may have added something
            return bullets, names.clean_skills(skills), projects

        except (json.JSONDecodeError, KeyError, TypeError) as e:
            if attempt < retry:
                time.sleep(2)
                continue
            raise RuntimeError(f"Gemini content parse failed after {retry+1} attempts: {e}")
        except Exception as e:
            _retry_or_raise(e, attempt, retry, "Gemini API call failed")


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
_TS_CLIENT_LEAK = re.compile(r"(?i)\b(accenture|meta|facebook|instagram|whatsapp|messenger|threads|oculus)\b")

TS_STATIC = {
    "current": [
        "Review and action high volumes of user-generated content and account reports against detailed <b>community standards</b> and <b>policy guidelines</b>, consistently meeting daily quality and productivity targets.",
        "Investigate escalated cases involving harassment, hate speech, scams, and inauthentic behaviour, documenting each <b>enforcement decision</b> with clear rationale for audit and calibration.",
        "Identify emerging <b>abuse patterns</b> and policy gaps during queue reviews and flag trends to team leads and policy specialists to refine enforcement guidelines.",
        "Maintain high accuracy across <b>quality audits</b> and calibration sessions while handling sensitive and graphic content with resilience, sound judgement, and strict confidentiality.",
    ],
    "hcl_java": [
        "Built and maintained <b>Java Spring Boot</b> services and <b>REST APIs</b> for banking and payments platforms, including transaction validation rules that flagged anomalous and suspicious activity.",
        "Wrote <b>SQL</b> queries against Oracle and MySQL to investigate data issues and audit transaction records for accuracy and compliance.",
        "Translated business rules into tested, maintainable code with QA and business stakeholders in Agile sprints.",
    ],
    "hcl_prod": [
        "Owned <b>incident management</b> for high-availability banking platforms, triaging and resolving P1/P2 incidents within strict <b>SLAs</b>.",
        "Managed incident, problem, and change tickets in <b>ServiceNow</b>, escalating to the right resolver groups and documenting root cause for every case.",
        "Monitored production health with <b>Splunk</b> and <b>Dynatrace</b>, spotting abnormal transaction patterns early and giving stakeholders clear, timely status updates.",
        "Wrote runbooks and knowledge-base articles that standardised responses to recurring issues and cut onboarding time for new analysts.",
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
6b. He has to back up every line in the interview. HCL bullets and the project claim only tools and work that HARI_PROFILE names; anything else the JD asks for goes in the skills.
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

HARD CONSTRAINTS — violation = rewrite before answering:
TS-1. Neither the current role's employer nor its client may EVER be
      identifiable. Never name an employer for that role. Never write Meta,
      Facebook, Instagram, WhatsApp, Messenger, Threads, Oculus, or any product
      of that client. Say "a large-scale online platform" if needed. Never name
      the hiring company either ("the company" in the ad): he has never worked
      on its products or teams.
TS-2. "current": EXACTLY 4 bullets, present tense, tailored to this JD's
      Trust & Safety duties (moderation, policy, escalations, investigations,
      quality, risk — whatever the JD emphasises).
TS-3. "hcl_java": EXACTLY 3 bullets about Java development (Spring Boot, REST
      APIs, SQL) at HCL. Angle them toward what helps a T&S role: rule-based
      validation, anomaly/suspicious-activity flagging, data investigation,
      audit trails, accuracy.
TS-4. "hcl_prod": EXACTLY 4 bullets about production support at HCL: incident
      management, SLAs, ServiceNow tickets/escalation, monitoring (Splunk,
      Dynatrace), runbooks, stakeholder communication. Angle them toward
      escalation handling, triage, pattern spotting and documentation.
TS-5. "skills": 5-6 lines. Must contain EVERY skill, tool, policy area and
      competency the JD names, in the JD's exact wording.
TS-6. "projects": EXACTLY 1 project, from his MSc Data Analytics, relevant to
      online safety / fraud / abuse / risk analytics (Python, SQL, Power BI).
TS-7. Keep every bullet under ~30 words so the resume fits on two pages.

Return ONLY this JSON (no markdown fences):
{{
  "current":   ["...", "...", "...", "..."],
  "hcl_java":  ["...", "...", "..."],
  "hcl_prod":  ["...", "...", "...", "..."],
  "skills":    ["<b>Category</b>  –  item, item, item.", "..."],
  "projects":  [{{"title": "Project Name (MSc Data Analytics)", "bullets": ["...", "..."]}}]
}}"""

    note = ""
    for attempt in range(retry + 1):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=user_content + note,
                config=_genai_types.GenerateContentConfig(
                    system_instruction=TS_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    temperature=0.6,
                ),
            )
            data = json.loads((response.text or "").strip())
            out = {
                "current":   data["current"][:4],
                "hcl_java":  data["hcl_java"][:3],
                "hcl_prod":  data["hcl_prod"][:4],
                "skills":    data["skills"],
                "projects":  [(p["title"], p["bullets"]) for p in data["projects"][:1]],
            }
            if (len(out["current"]) != 4 or len(out["hcl_java"]) != 3
                    or len(out["hcl_prod"]) != 4 or not out["projects"]):
                raise KeyError("wrong bullet counts")
            hcl, out["projects"] = _only_backed(client, title, description, "trust_safety",
                                                out["hcl_java"] + out["hcl_prod"], out["projects"])
            out["hcl_java"], out["hcl_prod"] = hcl[:3], hcl[3:]
            out["current"] = [b if not _FIGURE.search(_NOT_A_FIGURE.sub(" ", b)) else TS_STATIC["current"][n]
                              for n, b in enumerate(out["current"])]
            lists = ("current", "hcl_java", "hcl_prod")
            texts = [b for k in lists for b in out[k]] + out["skills"] + [t for p in out["projects"] for t in (p[0], *p[1])]
            found = names.to_rewrite(*texts)
            if found and attempt < retry:
                note = _rewrite_note(found)
                continue
            out.update({k: [names.take_out(b) for b in out[k]] for k in lists})
            out["skills"]   = names.clean_skills(out["skills"])
            out["projects"] = [(names.take_out(t), [names.take_out(b) for b in bl]) for t, bl in out["projects"]]
            if _TS_CLIENT_LEAK.search(json.dumps(out)):
                raise KeyError("client name leaked")
            return out
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            if attempt < retry:
                time.sleep(2)
                continue
            raise RuntimeError(f"T&S Gemini parse failed after {retry+1} attempts: {e}")
        except Exception as e:
            _retry_or_raise(e, attempt, retry, "T&S Gemini API call failed")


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
                page_break_before_certs=True):
    # roles: optional list of (left_header, right_dates, bullets). When None,
    # the single HCL role is rendered from exp_bullets (every domain except
    # Trust & Safety uses this default path).
    text = " ".join([*exp_bullets, *skills, *certs, *(x for t, bl in proj_list for x in (t, *bl)),
                     *(x for left, _, bl in roles or [] for x in (left, *bl))])
    confidential = re.search(f"{_EMPLOYER}|{_CLIENT}", text)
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
    sec_s       = ParagraphStyle("sec",   fontName="Helvetica-Bold", fontSize=10.5, textColor=BLACK, alignment=TA_LEFT, spaceAfter=2,  spaceBefore=10, leading=13, letterSpacing=1.2)
    job_left_s  = ParagraphStyle("jl",    fontName="Helvetica-Bold", fontSize=10.5, textColor=BLACK, alignment=TA_LEFT,  leading=13)
    job_right_s = ParagraphStyle("jr",    fontName="Helvetica",      fontSize=9.5,  textColor=SUB_COLOR, alignment=TA_RIGHT, leading=13)
    bullet_s    = ParagraphStyle("bul",   fontName="Helvetica",      fontSize=10,   textColor=BLACK, alignment=TA_LEFT, leading=13.5, spaceAfter=2, leftIndent=12, firstLineIndent=-10)
    skill_s     = ParagraphStyle("sk",    fontName="Helvetica",      fontSize=10,   textColor=BLACK, alignment=TA_LEFT, leading=13.5, spaceAfter=2)
    proj_s      = ParagraphStyle("pt",    fontName="Helvetica-Bold", fontSize=10.5, textColor=BLACK, alignment=TA_LEFT, spaceAfter=1, spaceBefore=5, leading=13)
    cert_s      = ParagraphStyle("cert",  fontName="Helvetica",      fontSize=10,   textColor=BLACK, alignment=TA_LEFT, leading=13.5, spaceAfter=2, leftIndent=12, firstLineIndent=-10)

    def section_header(title):
        # Left-aligned section title with a thin rule below — cleaner than centered+underlined
        para = Paragraph(title.upper(), sec_s)
        rule = HRFlowable(width="100%", thickness=0.6, color=RULE_COLOR, spaceBefore=0, spaceAfter=4, lineCap="round")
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
        story.append(role_header(left, right))
        story.append(Spacer(1, 3))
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
    story.append(role_header("M.Sc. Data Analytics  —  National College of Ireland, Dublin", "Feb 2026"))
    story.append(Spacer(1, 2))
    story.append(role_header("B.E. Computer Science  —  SNS College of Technology, Coimbatore, India", "2021"))

    # Force Certifications onto page 2 — page 1 ends after Education.
    if page_break_before_certs:
        story.append(PageBreak())
    story += section_header("Certifications")
    for c in certs:
        story.append(Paragraph(f"•&nbsp;&nbsp;{c}", cert_s))

    doc.build(story)
    # A long page 1 runs over, and the page break then makes a third page: two is the limit.
    if page_break_before_certs and doc.page > 2:
        return make_resume(filename, exp_bullets, skills, proj_list, certs, roles, exp_header,
                           page_break_before_certs=False)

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
        print(f"  🤖  Gemini AI generation enabled (gemini-2.5-flash-lite)")
    else:
        print(f"  📋  Using static templates (set GEMINI_API_KEY to enable AI generation)")

    generated = skipped = errors = ai_ok = ai_fallback = 0
    permanent_ai_failures = 0     # consecutive

    def _note_ai_failure(e):
        nonlocal use_ai, permanent_ai_failures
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

        # ── Static fallback ────────────────────────────────────────
        how = "ai" if bullets is not None else "template"
        if bullets is None:
            rk       = get_role_key(job.get("category", "java"), job.get("title", ""))
            data     = CONTENT[rk]
            bullets  = data["bullets"]
            skills   = data["skills"]
            projects = data["projects"]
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
    if use_ai:
        print(f"    AI success: {ai_ok}  |  Fell back to template: {ai_fallback}")
    return made


if __name__ == "__main__":
    generate_for_jobs()
