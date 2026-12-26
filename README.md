# Salah Times

Cloudflare Worker proxy for the Masjidal time-range API. It gives your mobile app a single endpoint for two screens:

- today's salah and iqamah times
- the full monthly timing list

The worker is cache-first with Cloudflare KV and can be deployed automatically from GitHub Actions.

## What This Repo Contains

- `src/worker.ts`: Cloudflare worker, in TypeScript
- `mobile_api_client.py`: small Python client for the worker API
- `src/worker.test.ts`: unit tests for caching, refreshing and parameter checks
- `test_client.py`: end-to-end smoke test for the two mobile screens, API errors, and cache behavior
- `cf-requirements.txt`: Python packages the smoke test needs (the worker has none)
- `wrangler.toml`: worker and KV configuration

## Prerequisites

- Cloudflare account with Workers enabled
- A Masjidal masjid ID
- Bun installed for Wrangler commands and unit tests
- Python 3.13+ and `uv` for the local smoke test

## One-Time Setup

### 1. Clone and enter the repo

```bash
git clone https://github.com/Darul-Islah/masjidal-salah-api.git
cd masjidal-salah-api
```

### 2. Create local env files

WSL or macOS:

```bash
cp .env.example .env
cp .dev.vars.example .dev.vars
```

Windows PowerShell:

```powershell
Copy-Item .env.example .env
Copy-Item .dev.vars.example .dev.vars
```

Set your Masjidal masjid ID in both files:

```env
MASJID_ID=YOUR_MASJID_ID
```

### 3. Create Cloudflare KV namespaces

```bash
bunx wrangler kv namespace create SALAH_KV
bunx wrangler kv namespace create SALAH_KV --preview
```

Copy the returned IDs into `wrangler.toml`:

- `id`: production namespace ID
- `preview_id`: local preview namespace ID

## Run Locally

### 1. Start the worker

```bash
bunx wrangler dev
```

The worker will be available at `http://127.0.0.1:8787`.

### 2. Run the type check and unit tests

These need neither the running worker nor Masjidal:

```bash
bun install
bun run check
bun test
```

### 3. Run the mobile smoke test

WSL or macOS:

```bash
uv venv .venv --python python3
uv pip install --python .venv/bin/python -r cf-requirements.txt
uv run --python .venv/bin/python test_client.py
```

Windows PowerShell:

```powershell
uv venv .venv --python python
uv pip install --python .venv\Scripts\python.exe -r cf-requirements.txt
uv run --python .venv\Scripts\python.exe test_client.py
```

What the test verifies:

- monthly salah and iqamah payload structure
- today's salah and iqamah entry exists
- invalid date returns `400`
- reversed date range returns `400`
- cache header behaves as expected with `X-Cache-Status`

Optional test overrides:

- `SALAH_TIMES_BASE_URL`: point the test at a different worker base URL
- `SALAH_TIMES_TEST_DATE`: force the "today" check with `YYYY-MM-DD`

## Deploy Manually

Set the production secret once:

```bash
bunx wrangler secret put MASJID_ID
```

Deploy the worker:

```bash
bunx wrangler deploy
```

## CI/CD

GitHub Actions is configured to:

- run on every push and pull request
- check types and run the unit tests
- start the worker locally in CI
- run `test_client.py` against the live local worker
- deploy automatically on pushes to `main`, to two Cloudflare accounts

The two copies are independent, each with its own cache:

- **personal** (top level of `wrangler.toml`): other services use this one, so keep it running
- **Darul Islah** (`[env.org]`): add `--env org` to Wrangler commands

Create these GitHub repository secrets before enabling deployments:

- `CLOUDFLARE_API_TOKEN`: API token for the personal account, with Workers and KV permissions
- `CLOUDFLARE_ACCOUNT_ID`: the personal account ID
- `ORG_CLOUDFLARE_API_TOKEN`: API token for the Darul Islah account, with the same permissions
- `MASJID_ID`: the production Masjidal masjid ID

Recommended Cloudflare API token permissions:

- `Account.Workers Scripts:Edit`
- `Account.Workers KV Storage:Edit`
- `Zone.Zone:Read` if your setup requires zone lookups

## Who Can Use Each Copy

The personal copy is public. The Darul Islah copy has no public address, so outsiders can't run up its usage. To let another Worker on the Darul Islah Cloudflare account use it, add a service binding to that Worker's `wrangler.jsonc`:

```jsonc
"services": [{ "binding": "PRAYER_API", "service": "salah-times" }]
```

Then call `env.PRAYER_API.fetch("https://salah-times.internal/?from_date=2026-12-01&to_date=2026-12-31")`. The hostname can be anything; the paths and parameters are the same as the public API.

An app outside that Cloudflare account can't connect this way.

## First Production Push

1. Fill in `wrangler.toml` with your real KV namespace IDs.
2. Add the four GitHub secrets.
3. Commit the repo.
4. Push to `main`.
5. Confirm the `CI/CD` workflow passes and the deploy job completes.

## Operational Notes

- The worker serves from KV when cached data exists.
- The Darul Islah copy fetches saved times again once they are an hour old (`CACHE_MAX_AGE_SECONDS`), and keeps serving the saved ones if Masjidal is down. The personal copy keeps saved times for good, apart from the daily refresh.
- Answers from Masjidal without any times are passed on but never saved.
- The daily cron refreshes the current month payload.
- Local `wrangler dev` does not auto-run scheduled jobs; trigger them manually if needed:

```bash
curl "http://127.0.0.1:8787/cdn-cgi/handler/scheduled"
```

## API Reference

- `GET /api/time-range`
- `GET /`
- Query params: `from_date`, `to_date`, `masjid_detail`

Full request and response details are in `API_SPEC.md`.
