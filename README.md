# job-autoapply

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Job search that runs by itself on a schedule. The tool finds jobs abroad, filters
them, scores each one against your resume with an LLM, tailors the CV, writes a
cover letter and fills the application form of supported ATS platforms
(Greenhouse, Ashby, Lever). It sends a report to Telegram after every run.

The first runs fill forms in dry-run mode: nothing is sent. Auto-send starts only
after you set it, and it keeps daily and per-company limits. Jobs it cannot send
(unknown form, captcha, a question without a saved answer) wait in the manual
queue of the report.

Details and decisions: `.agents/job-autoapply_impl_guide.md`. Server setup:
`deploy/README.md`.

Run the pipeline with `scripts/run.sh`; it loads `data/secrets.env` first.

## Getting started

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), and the `claude` CLI
logged in with a subscription token (`claude setup-token`).

1. Install the dependencies and the browser:

   ```
   uv sync
   uv run playwright install chromium
   ```

2. Copy the example inputs and edit them. They describe a fictional person, so
   replace every file with your own data:

   ```
   mkdir data && cp examples/* data/
   ```

3. Create `data/secrets.env` from `deploy/secrets.env.example` and fill in the values.
4. Run `scripts/run.sh`.

`SUBMIT_MODE=dry_run` is the default. The first runs fill forms but send nothing.
Set `SUBMIT_MODE=auto` only when you trust the result.

Server setup: `deploy/README.md`.

### Your data stays private

`data/` is git-ignored. Your CV, answers, profile, secrets and the job database
never go to git.

The tool never solves or bypasses captchas. Forms with a captcha are handed to you.
