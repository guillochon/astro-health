# astro-health

Which astronomy data services are up today, where each survey keeps its data, and how to use each service without overloading it.

- Page: https://guillochon.github.io/astro-health/
- Plain text for agents, with best practice for each service: https://guillochon.github.io/astro-health/llms.txt
- Data: [health.json](https://guillochon.github.io/astro-health/health.json), [sources.csv](https://guillochon.github.io/astro-health/sources.csv), [surveys.csv](https://guillochon.github.io/astro-health/surveys.csv)

## How it works

A GitHub Action runs every 6 hours. It sends each service one or more small fixed requests, all in parallel, and looks for known text in the reply. A failed check is tried once more, then again from two other GitHub servers, because some of them cannot reach some sites. A service counts as down only if all three fail. The whole run takes a few minutes. No AI is used.

GitHub starts scheduled workflows late and skips many. So each check starts the workflow `next.yml`, which waits almost 6 hours (the wait timer of the environment `next-check`, which keeps no machine busy) and then starts the next check. The schedule is only a reserve, should that chain break; it does nothing when the last check is less than 5 hours old.

A push only rebuilds the page. To check the services at once, start the workflow by hand from the Actions tab.

## Files

| File | What it holds |
|---|---|
| `data/sources.toml` | Every source: its checks, mirrors, published limits and best practice. Edit this to add a service. |
| `data/surveys.tsv` | Every survey: name, access, URL, label, the `id` of its source, and any notice for agents on its own site |
| `data/status.json` | Result of the last check. Written by the Action. |
| `data/history.json` | One letter per check per run (U up, D down, - not known), used for the reliability score. Written by the Action. |
| `scripts/check.py` | Runs the checks |
| `scripts/build.py`, `scripts/template.html` | Build the page, `llms.txt`, JSON and CSV into `site/` |

## Run it yourself

Needs Python 3.11 or later and curl.

    python -m unittest discover tests
    python scripts/check.py          # all services; add ids to check only some: check.py mast gaia
    python scripts/build.py

## Reliability score

The percentage of checks of the main service that passed over the last 90 days, with the number of times one went down. A source is "fragile" below 95%, or with 5 or more down events for each check. It needs 14 days of data (56 checks) first. The numbers are set at the top of `scripts/build.py`.

## Notices for agents

Some services publish rules for AI agents or robots. The `agents` field in `data/sources.toml` sums these up in our words, with a link. They are not updated automatically.

`agents_read` is the last day someone looked for a notice, whether or not there was one. Looking means reading `/robots.txt`, `/llms.txt`, `/agents.md`, `/ai.txt` and `/.well-known/ai.txt` on each host the entry uses, and the page in `agents_url`. A site counts as read if its `robots.txt` answers with 200, 404 or 410.

| Field | Sources (`data/sources.toml`) | Surveys (`data/surveys.tsv`, for the survey's own site) |
|---|---|---|
| `agents` | The notice, in our words. Left out if none | Empty if none |
| `agents_url` | Where it is | Same |
| `agents_read` | Date, as YYYY-MM-DD. Left out if the main site could never be read | Empty if never read |
| `agents_unread` | Hosts that could not be read that day | Not used |

To update an entry, read those files again, change `agents` if the notice changed, and set `agents_read` to today. If the site can't be read, keep the old date and list the host in `agents_unread`. Then run the tests and push: the page rebuilds without contacting any service.

## API keys

Some checks need a key. Until it is set, the page shows "Key needed". Add keys as [repository secrets](https://github.com/guillochon/astro-health/settings/secrets/actions):

| Secret | Where to get it |
|---|---|
| `AAVSO_API_KEY` | AAVSO account settings: the data API token, not a Target Tool key |
| `ADS_API_TOKEN` | SciX or ADS account settings |
| `ATLAS_TOKEN` | ATLAS forced photometry account |
| `LASAIR_TOKEN` | Lasair for Rubin (lasair.lsst.ac.uk) profile page, not the ZTF site |
| `LASAIR_ZTF_TOKEN` | Lasair for ZTF (lasair-ztf.lsst.ac.uk) profile page |
| `RUBIN_RSP_TOKEN` | Rubin Science Platform. Needs data rights. |
| `GAIA_AIP_TOKEN` | Gaia@AIP: user name menu, then API Token. Only the token, without the word "Token" |
| `GEMINI_SESSION` | The `gemini_archive_session` cookie of a Gemini archive login |
| `HSC_USER`, `HSC_PASSWORD` | Hyper Suprime-Cam public data release account |
| `MWA_ASVO_API_KEY` | MWA ASVO profile page |
| `TNG_API_KEY` | IllustrisTNG account |
| `ASTROMETRY_API_KEY` | Astrometry.net account |

### Checks run from another machine

The Transient Name Server is said to accept API calls only from addresses registered with it, and GitHub's change. Its website also refuses GitHub's servers at times. A check marked `from = "astrocrash.net"` in `data/sources.toml` therefore runs only on that server, every 6 hours, 15 minutes before the Action. The server publishes the result, never the key, and the Action reads it. A result more than 9 hours old is ignored and the check shows "Can't tell".

`sh server/install.sh` copies the job there. Run it again after changing `scripts/check.py` or one of those checks. The key goes in `/etc/astro-health/keys.env` on the server, not in GitHub:

```
TNS_API_KEY=...
TNS_BOT_ID=...
TNS_BOT_NAME=...
```
