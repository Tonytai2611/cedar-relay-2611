# Cedar Relay

Cedar Relay keeps a Gemini File Search store in sync with OptiSigns support articles. The same Python 3.12 image runs the daily import and answers questions on demand with `--ask`.

[![Cedar Relay daily sync on AWS Batch and Fargate](architecture.png)](architecture.drawio)

[Editable draw.io source](architecture.drawio) · [Terraform deployment](infra/README.md) · [Verified AWS run](infra/run.log)

At 02:17 UTC daily, EventBridge Scheduler submits one AWS Batch job in `us-east-1`. Fargate uses the execution role to pull the image from ECR, inject the Gemini key from Parameter Store and send logs to CloudWatch. The container exits after one pass. GitHub Actions runs CI only.

## Run with Docker

Copy `.env.sample` to `.env` and set `GEMINI_API_KEY` (or `API_KEY`). The first sync creates a store if none is configured. **Save the printed `GEMINI_FILE_SEARCH_STORE=...` in `.env` before asking or syncing again.** Each sync with a blank store creates another one.

```sh
docker build -t cedar-relay .
docker run --rm --entrypoint python cedar-relay -m unittest discover -v
docker run --rm -v "${PWD}/data:/app/data" cedar-relay --scrape-only
docker run --rm --env-file .env cedar-relay
docker run --rm --env-file .env cedar-relay --ask "How do I add a YouTube video?"
```

For a key-only first run, export `API_KEY` and use `docker run --rm -e API_KEY cedar-relay`. Each sync exits after one pass. Keep the data mount writable by UID 10001.

## Data and scheduling

The CLI coordinates three modules in one process. **Articles** converts 30 unique Zendesk articles to Markdown and rechecks previously indexed IDs. **Sync** compares SHA-256 hashes and part metadata, resumes interrupted uploads and retires old parts after successful indexing. **Knowledge** uploads changed parts to Gemini and retrieves supporting documents for chat.

Each part repeats its title and source URL. Splitting near newlines keeps parts within 3,900 bytes and 512 whitespace tokens with zero overlap. Logs count completed uploads. [CloudWatch logs](https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#logsV2:log-groups/log-group/$252Faws$252Fbatch$252Fcedar-relay-2611) require AWS access.

## Evidence

The [scheduled AWS run](infra/run.log) on December 20, 2026 exited 0 with 30 unchanged articles and zero uploads. The [CLI screenshot](docs/assistant-cli.png) shows earlier API-backed answers. The CLI now requires File Search evidence and displays up to three retrieved article URLs. The [AI Studio check](docs/assistant-ai-studio.png) used one attached article and the assignment prompt separately from the API store.

The screenshots show the desktop clock on December 19, 2026 at 2:32 PM (AI Studio) and 2:33 PM (CLI). These are capture times; the AI Studio response itself displays 2:12 PM.

<a href="docs/assistant-ai-studio.png"><img src="docs/assistant-ai-studio.png" alt="AI Studio answers the sample YouTube question in five bullets with a cited Article URL" width="640"></a>
