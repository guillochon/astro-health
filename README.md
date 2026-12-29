# astro-health

Which astronomy data services are up today, where each survey keeps its data, and how to use each service without overloading it.

- Page: https://guillochon.github.io/astro-health/
- Plain text for agents, with best practice for each service: https://guillochon.github.io/astro-health/llms.txt
- Data: [health.json](https://guillochon.github.io/astro-health/health.json), [sources.csv](https://guillochon.github.io/astro-health/sources.csv), [surveys.csv](https://guillochon.github.io/astro-health/surveys.csv)

## How it works

A GitHub Action runs once a day. It sends each service one or more small fixed requests, all in parallel, and looks for known text in the reply. A failed check is tried once more. The whole run takes about a minute. No AI is used.

A push only rebuilds the page. To check the services at once, start the workflow by hand from the Actions tab.

## Files

| File | What it holds |
|---|---|
| `data/sources.toml` | Every source: its checks, mirrors, published limits and best practice. Edit this to add a service. |
| `data/surveys.tsv` | Every survey: name, access, URL, label, and the `id` of its source |
| `data/status.json` | Result of the last check. Written by the Action. |
| `scripts/check.py` | Runs the checks |
| `scripts/build.py`, `scripts/template.html` | Build the page, `llms.txt`, JSON and CSV into `site/` |

## Run it yourself

Needs Python 3.11 or later and curl.

    python -m unittest discover tests
    python scripts/check.py          # all services; add ids to check only some: check.py mast gaia
    python scripts/build.py

## API keys

Some checks need a key. Until it is set, the page shows "Key needed". Add keys as [repository secrets](https://github.com/guillochon/astro-health/settings/secrets/actions):

| Secret | Where to get it |
|---|---|
| `ADS_API_TOKEN` | SciX or ADS account settings |
| `TNS_API_KEY`, `TNS_BOT_ID`, `TNS_BOT_NAME` | A bot on your Transient Name Server account |
| `ATLAS_TOKEN` | ATLAS forced photometry account |
| `LASAIR_TOKEN` | Lasair (ZTF) profile page |
| `RUBIN_RSP_TOKEN` | Rubin Science Platform. Needs data rights. |
| `GEMINI_SESSION` | The `gemini_archive_session` cookie of a Gemini archive login |
| `HSC_USER`, `HSC_PASSWORD` | Hyper Suprime-Cam public data release account |
| `MWA_ASVO_API_KEY` | MWA ASVO profile page |
| `TNG_API_KEY` | IllustrisTNG account |
| `ASTROMETRY_API_KEY` | Astrometry.net account |
