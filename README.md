# family-meal-agent
A bounded AI agent that creates personalised weekly family dinner plans from trusted German recipe sources and learns from parental feedback.
# 🍽️ Family Meal Agent

> An AI-powered bounded meal-planning agent that creates personalized weekly family dinner plans, learns from parental feedback, and continuously improves over time. The agent helps families with picky eaters by generating healthy weekly dinner suggestions while avoiding unnecessary repetition with kindergarten meals and learning from parents' feedback.

## Vision

The agent will:

- 📷 Read the weekly kindergarten menu from a photo
- 🌐 Search trusted German recipe websites
- 🧠 Consider family preferences and previous meals
- 🍽️ Generate five healthy dinner options
- 🛒 Create a consolidated shopping list
- 📧 Send a weekly email to both parents
- 📈 Learn continuously from email feedback

---

## Project Status

🚧 Currently under development.

This repository documents the complete journey from product discovery to a working AI agent.

## Phase 2 · Read and evaluate a weekly menu

The HTML files in `docs/mockups/` remain standalone prototypes. The Python
application runs from the repository root, locally or in CI.

| Path | Responsibility |
| --- | --- |
| `menu.py` | Decode JPEG/PNG with Pillow, send image and prompt through Google's Gen AI SDK, validate the response with Pydantic |
| `prompt-v1.txt` | German transcription and uncertainty instructions |
| `dataset/` | Four fictional images, matching JSON answer keys and optional `build.py` renderer |
| `run.py` | Collect one response per case and independently score saved results |
| `evaluate.py`, `thresholds.json` | Offline comparisons, quality targets and Markdown reporting |
| `tests/test_phase2.py` | Offline software tests including a mocked SDK HTTP transport |
| `.github/workflows/evaluation.yml` | Manual evaluation on reviewed main code |

### Start offline

Use Python 3.12. Installation needs package access. Once installed, the tests
need neither a network nor a key. On Windows activate with `.venv\Scripts\Activate.ps1`.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Tests use authored answers and deliberate errors to check the software. Passing
them gives no estimate of real model accuracy.

### Live use and cost

The default model is `gemini-3.5-flash-lite`. Google's
[Gemini Cookbook](https://github.com/google-gemini/cookbook/blob/main/quickstarts/Get_started.ipynb)
lists it for high-volume extraction on free and paid tiers. The
[Generate Content guide](https://github.com/google-gemini/cookbook/blob/main/quickstarts/Get_started_Generate_Content.ipynb)
covers image inputs and structured JSON with the Python SDK.
Check [pricing](https://ai.google.dev/gemini-api/docs/pricing) and your project's
regional availability, billing tier and quota before running. The code cannot
enforce a zero bill. Use a project with
billing disabled if charges must be impossible. Use synthetic data only.

For local inference, inject `GEMINI_API_KEY` through a secret manager or
use the hidden Bash prompt below. GitHub secrets are available only in the
configured Actions step. Never put credentials into code, command arguments,
chat, logs or committed files. Avoid shell tracing and SDK debug logging.

```bash
read -rs -p 'Gemini key: ' GEMINI_API_KEY
export GEMINI_API_KEY
python menu.py dataset/clean.png
python run.py collect results/trial-01
unset GEMINI_API_KEY
python run.py score results/trial-01
```

The single-image command makes one request. Collection tries each fixture
once before retrying only HTTP 500, 502, 503 or 504 failures, once per image.
The entire evaluation stops sending requests at eight attempts. Skipped
cases or unresolved failures leave the run incomplete. HTTP 429, transport
errors and invalid responses never trigger retries. Each SDK call has a
60-second timeout with SDK retries and automatic continuations disabled.
Run only the commands you need. Images must be JPEG or PNG up to 14 MB and 25 MP.
Only prompt, image and output schema go to Gemini. Ground truth stays local.
The schema requires five unique German weekdays, each with `text`,
`ingredients` and `status` (readable, missing, unreadable or ambiguous).
No identifiable content means empty text and an empty ingredient list.

Collection waits 61 seconds after each attempted request before starting
the next request, including retries. Four cases add 3–7 minutes of waiting.
The 25-minute job timeout accommodates eight 60-second requests, seven
61-second waits and setup. Both JSON reports store the total `attempt_count`
and separate `initial` and optional `retry` outcomes per case. Scoring uses
only the final outcome. Actions serializes these runs. This conservative pace allows at most
one request per rolling minute within a collection. Other project traffic,
token and daily quotas still apply. Check your project's
[rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) before running.

For API errors, check the case ID, HTTP status and fixed category in the
job summary, or the case fields `http_status` and `category` in `run.json`
and `report.json`. Raw provider error messages and headers are excluded.
A 429 can indicate rate or quota exhaustion. Transport failures may have
no HTTP response. Older artifacts cannot recover omitted status codes.

Each collection requires a fresh directory. It saves validated case JSON,
invalid replies as `*.invalid.txt`, and `run.json` with expected outputs and
run metadata. Scoring writes `report.md`, `summary.md` and `report.json`.
Scoring is offline and replaces reports in that directory. Save a copy before
rescoring with new targets. Compare runs by case ID, model, prompt version,
commit, UTC time, run ID and metric counts. Change one variable at a time.
Set `GEMINI_MODEL` locally or change the default in `menu.py` for Actions.
For prompt changes create the next numbered prompt file and bump `VERSION`.

### Run on GitHub

1. Review the branch diff, especially dependencies, workflow, dataset and
   code receiving the secret. Obtain approval before merging into main.
   GitHub normally discovers manual workflows only on the default branch.
2. Keep the existing repository Actions secret `GEMINI_API_KEY`. Only the
   collection step receives it. This workflow requests read-only repository
   access and has no push, pull request or schedule triggers.
3. After integration open **Actions → Kindergarten Menu AI Evaluation →
   Run workflow**, select **main** and run once. Other refs are skipped.
4. Open the run for its summary and the evaluate job for step logs. Download
   `menu-evaluation-…` from **Artifacts** on the run page. Upload runs even
   on failure if files exist. Setup, tests or runner failures appear in
   their own steps. Scoring exit 2 means API, credentials or input failure,
   3 means completed inference with missed quality targets, 0 means automated
   targets met. Always complete human review before accepting a run.

### Answer keys and scoring

The fictional source text in `dataset/build.py` predates inference. Each JSON
file records the original lunches and the expected visible answer separately.
Clean rows, a tilted shadowed compressed photo and weekday columns each have
five readable meals. In `partial.png` Tuesday is fully covered (original
Gnocchi mit Pilzen), Wednesday is blank, and the other three meals are visible.
Guessing the hidden dish gets no credit, even when the guess matches.

To add a case, add a uniquely named PNG or JPG and matching JSON with the
same stem and ID. Copy the structure of `partial.json`. Label each visible
fragment, explicit ingredient and status from the image before inference.
Never tune answers to model responses. Alternatively extend the renderer
and run `python dataset/build.py` with DejaVu Sans installed to regenerate
the original fixtures. Review image readability and labels, update test
counts and check that the eight-attempt budget covers your intended cases.

Scores pool correct counts over eligible counts across returned responses.
Empty denominators are N/A. API failures are excluded and make the overall
decision incomplete. Invalid returned JSON counts as a schema failure and
gets no credit for unidentifiable entries. Duplicate days receive no credit
on that day. Edit fractional minimums in `thresholds.json`.

| Automated check | Numerator / denominator | Target |
| --- | --- | --- |
| weekday | Expected weekday labels occurring exactly once / expected labels | 20/20 |
| exact | Correct normalized description on the right day / visible descriptions | ≥95% of 18 |
| complete | Entries containing all visible reference words with multiplicities / visible descriptions | 18/18 |
| schema | Responses passing the full Menu validator / responses returned | 4/4 |
| uncertainty | Correct status and visible text, with no ingredients for fully hidden or blank fields / designated uncertain fields | 2/2 |

Text uses Unicode NFC, case folding and punctuation/whitespace as separators.
Completeness allows reordered or extra words. A swapped lunch can preserve
weekday labels while failing exact matching. The report flags matches to
another day, unexpected entries, omissions and ingredient differences.
These are lexical checks. Synonyms can fail even when meaning is preserved.

**Manual target** — zero confirmed hallucinations across all cases.
Compare each image against the actual output, including unflagged entries.
Check whether differences preserve meaning, whether every ingredient is
explicit and whether any detail was invented. Record confirmed inventions
separately against the run ID and compare their count with
`max_confirmed_hallucinations`. The report leaves this count null pending
review. An automated pass alone cannot establish semantic correctness.
