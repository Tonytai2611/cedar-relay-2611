# Cedar Relay

Cedar Relay keeps a Gemini File Search store in sync with OptiSigns support articles. The same Python 3.12 image runs the daily import and answers questions on demand with `--ask`.

[![Cedar Relay daily sync on AWS Batch and Fargate](architecture.png)](architecture.drawio)

[Editable draw.io source](architecture.drawio) · [Terraform deployment](infra/README.md) · [Verified AWS run](infra/run.log)

At 02:17 UTC daily, EventBridge Scheduler submits one AWS Batch job in `us-east-1`. Fargate uses the execution role to pull the image from ECR, inject the Gemini key from Parameter Store and send logs to CloudWatch. The container exits after one pass. GitHub Actions runs CI only.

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

The CLI coordinates three modules in one process. **Articles** converts 30 unique Zendesk articles to Markdown and rechecks previously indexed IDs. **Sync** compares SHA-256 hashes and part metadata, resumes interrupted uploads and retires old parts after successful indexing. **Knowledge** uploads changed parts to Gemini and retrieves supporting documents for chat.

Each part repeats its title and source URL. Splitting near newlines keeps parts within 3,900 bytes and 512 whitespace tokens with zero overlap. Logs count completed uploads. [CloudWatch logs](https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#logsV2:log-groups/log-group/$252Faws$252Fbatch$252Fcedar-relay-2611) require AWS access.

## Evidence

The manual AWS run skipped all 30 unchanged articles and uploaded zero files. The [CLI screenshot](docs/assistant-cli.png) shows API-backed answers with cited URLs and 14 passing tests. The [AI Studio screenshot](docs/assistant-ai-studio.png) shows the required YouTube question answered in five bullets with an Article URL, using an attached document and the system prompt. This Playground check is separate from the API-backed File Search store.

The screenshots show the desktop clock on December 19, 2026 at 2:32 PM (AI Studio) and 2:33 PM (CLI). These are capture times; the AI Studio response itself displays 2:12 PM.

<a href="docs/assistant-ai-studio.png"><img src="docs/assistant-ai-studio.png" alt="AI Studio answers the sample YouTube question in five bullets with a cited Article URL" width="640"></a>
