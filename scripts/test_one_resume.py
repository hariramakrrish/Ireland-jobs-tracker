#!/usr/bin/env python3
"""Only on the test branch: writes ONE resume with the real model and prints every step. Saves nothing to the repo."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_resumes as G
import live_jobs

G.RESUME_DIR = "test_out"
os.makedirs(G.RESUME_DIR, exist_ok=True)
job, real = live_jobs.fetch_job(sys.argv[1]), G._gemini_client()
print("job:", job["num"], job["company"], "|", job["title"], "| status:", job["status"], "| ad:", len(job.get("description") or ""), "characters")
print("Flash and Pro models on this key:", sorted(m.name.replace("models/", "") for m in real.models.list() if "flash" in m.name or "-pro" in m.name))
print("chosen:", G._model())


class Spy:
    models = property(lambda self: self)

    def list(self):
        return real.models.list()

    def generate_content(self, **k):
        try:
            whole = (k["config"].system_instruction or "") + k["contents"]
            print(f"\nprompt for {k['model']}: {real.models.count_tokens(model=k['model'], contents=whole).total_tokens} tokens")
        except Exception as e:
            print("couldn't count the tokens:", str(e)[:200])
        start = time.time()
        r = real.models.generate_content(**k)
        u = r.usage_metadata
        print(f"\n──── {k['contents'][:32]!r}… → {r.model_version}, {time.time() - start:.0f} s, tokens in {u.prompt_token_count}, "
              f"out {u.candidates_token_count}, thinking {u.thoughts_token_count}\n{r.text}\n────", flush=True)
        return r


G._gemini_client = Spy
G.generate_for_jobs([job], force_regen=True)

from pypdf import PdfReader
pdf = PdfReader(os.path.join(G.RESUME_DIR, job["resume"]))
text = "\n".join(l for page in pdf.pages for l in (page.extract_text() or "").splitlines() if l.strip())
print("\n════ THE FINISHED RESUME,", len(pdf.pages), "pages, without its header")
print(text[text.index("PROFESSIONAL EXPERIENCE"):])
