# Cedar Relay

Python 3.12 modular monolith. The CLI controller coordinates three modules. Articles maps Zendesk DTOs to Markdown models. Knowledge builds upload DTOs and calls Gemini. Sync reconciles completed remote files against local revisions.

## Run with Docker

Copy `.env.sample` to `.env`. Set `GEMINI_API_KEY`. Run the create command below, then copy its printed store name into `GEMINI_FILE_SEARCH_STORE` in that file. Only sync and chat require a store. Do not reuse exposed API keys.

```sh
docker build -t cedar-relay .
docker run --rm --entrypoint python cedar-relay -m unittest discover -v
docker run --rm -v "${PWD}/data:/app/data" cedar-relay --scrape-only
docker run --rm --env-file .env cedar-relay --create-store
docker run --rm --env-file .env cedar-relay
docker run --rm --env-file .env cedar-relay --ask "How do I add a YouTube video?"
```

For native runs install `pip install -r requirements.txt`, export the variables and run `python main.py`. Each sync exits after one pass. Keep the data mount writable by UID 10001.

## Data and scheduling

[AWS Batch deployment](infra/README.md) uses Terraform, Fargate and EventBridge Scheduler. Set the repository variable `AWS_BATCH_ENABLED=true` at cutover to skip scheduled GitHub runs while retaining CI.

Start with YouTube search and the English feed up to 30 unique articles. Recheck previously indexed IDs outside this selection. Keep missing articles until reviewed. Each Markdown file retains the source URL. Split near newlines with limits of 3900 UTF-8 bytes and 512 whitespace tokens including title and URL, one file per part. Gemini chunking uses 512 tokens with zero overlap. Logs count completed new parts, not provider telemetry. SHA-256 and part metadata persist in the store. A retry reuses completed parts. Replaced documents and their chunks are deleted after replacement indexing succeeds.

[Daily runs and logs](https://github.com/Tonytai2611/cedar-relay-2611/actions/workflows/daily.yml) run at 02:17 UTC. Set repository secrets `GEMINI_API_KEY` and `GEMINI_FILE_SEARCH_STORE` for scheduled or manual sync. Pushes and unconfigured jobs only test and scrape.

## Evidence

Use `PROMPT` from `modules/knowledge/service.py` for assistant verification and ask the sample question above. A live screenshot with cited article URLs is pending credentials. Free-tier API keys do not guarantee free File Search indexing. Check current Google pricing and your project quotas before uploading. No billing is enabled by this application.
