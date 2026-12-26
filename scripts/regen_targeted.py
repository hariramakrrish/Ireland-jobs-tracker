#!/usr/bin/env python3
"""
Targeted regen — makes new AI resumes for a fixed list of job IDs.

The new PDFs are built in a separate folder. One replaces the current resume only
if the AI wrote it and the job is still unsent when the run ends, so a resume is
never lost to a template, an error or an application made in the meantime.

Reads the ID list from JOB_IDS_FILE env var (path to a JSON array of id strings)
or from scripts/regen_targets.json by default.
"""
import concurrent.futures as cf
import contextlib, io, json, os, shutil, sys, tempfile, time
sys.path.insert(0, os.path.dirname(__file__))
import gen_resumes
import live_jobs

ROOT       = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS_FILE  = os.path.join(ROOT, "web", "data", "jobs.json")
RES_DIR    = os.path.join(ROOT, "web", "resumes")
IDS_FILE   = os.environ.get("JOB_IDS_FILE") or os.path.join(ROOT, "scripts", "regen_targets.json")
WORKERS    = int(os.environ.get("REGEN_WORKERS", "6"))
MAX_MINUTES = 50          # the workflow stops at 60; what is ready by then gets saved


def redo(job, new_dir):
    """Makes one resume in new_dir. Returns ("ai" / "template" / "error", what the generator printed)."""
    gen_resumes.RESUME_DIR = new_dir
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        made = gen_resumes.generate_for_jobs([job], force_regen=True)
    return made.get(job["resume"], "error"), out.getvalue()


def main():
    started = time.time()
    if not os.path.exists(IDS_FILE):
        print(f"ERROR: ID list not found at {IDS_FILE}")
        sys.exit(2)
    if not gen_resumes._ai_available():
        print("ERROR: GEMINI_API_KEY not set — cannot regen via AI path")
        sys.exit(2)

    with open(IDS_FILE) as f:
        target_ids = set(json.load(f))
    with open(JOBS_FILE) as f:
        all_jobs = json.load(f)

    # Live status/category (git's copy is stale) and dashboard-added rows.
    pool    = live_jobs.overlay_live(all_jobs, live_jobs.fetch_live_jobs(required=True))
    found   = [j for j in pool if j.get("id") in target_ids]
    targets = [j for j in found if j.get("status") not in live_jobs.SUBMITTED and j.get("resume")]
    print(f"Found {len(found)} of {len(target_ids)} requested IDs on the dashboard")
    for j in found:
        if j not in targets:
            print(f"  skip (status {j['status']}): {j.get('company')} — {j.get('title')}")

    new_dir, result, stopped_early = tempfile.mkdtemp(prefix="regen_"), {}, False
    pool_ = cf.ProcessPoolExecutor(max_workers=WORKERS)
    try:
        work = {pool_.submit(redo, j, new_dir): j for j in targets}
        for done in cf.as_completed(work, timeout=MAX_MINUTES * 60 - (time.time() - started)):
            job = work[done]
            try:
                how, said = done.result()
            except Exception as e:
                how, said = "error", str(e)
            result[job["id"]] = how
            notes = [l.strip() for l in said.splitlines() if "⚠" in l or "✗" in l or "backed up:" in l or "second look" in l or "rejected" in l]
            print(f"  [{len(result)}/{len(targets)}] {how:8} {job.get('company')} — {job.get('title')}" + "".join(f"\n        {n[:220]}" for n in notes), flush=True)
    except cf.TimeoutError:
        stopped_early = True
        print(f"\nTime is up after {MAX_MINUTES} minutes: saving what is ready.")
    finally:
        pool_.shutdown(wait=False, cancel_futures=True)

    # He applies while this runs: a resume he has just sent stays as it is.
    for attempt in range(5, 0, -1):
        rows = live_jobs.fetch_live_jobs(required=attempt == 1)
        if rows:
            break
        time.sleep(20)
    now_live = {j.get("id"): j.get("status") for j in rows}
    replaced, kept = 0, []
    for job in targets:
        how, new = result.get(job["id"], "not reached"), os.path.join(new_dir, job["resume"])
        if now_live.get(job["id"], job.get("status")) in live_jobs.SUBMITTED:
            how = "sent meanwhile"
        if how == "ai" and os.path.exists(new):
            shutil.copy(new, os.path.join(RES_DIR, job["resume"]))
            replaced += 1
        else:
            kept.append((how, job))
    print("=" * 60)
    print(f"Replaced {replaced} of {len(targets)} resumes in {(time.time() - started) / 60:.1f} minutes. Kept as they were: {len(kept)}")
    for how, job in kept:
        print(f"  kept ({how}): {job['id']}  {job.get('company')} — {job.get('title')}")
    if stopped_early:
        sys.stdout.flush()
        os._exit(0)       # don't wait for the calls that are still open


if __name__ == "__main__":
    main()
