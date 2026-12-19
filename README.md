# Cedar Relay

Python 3.12 modular monolith. The CLI controller coordinates three modules. Articles maps Zendesk DTOs to Markdown models. Knowledge builds upload DTOs and calls OpenAI. Sync reconciles completed remote files against local revisions.

## Run with Docker

Copy `.env.sample` to `.env`. Set `API_KEY` and `VECTOR_STORE_ID` for a dedicated OpenAI vector store in the same project. Only sync and chat require credentials.

```sh
docker build -t cedar-relay .
docker run --rm --entrypoint python cedar-relay -m unittest discover -v
docker run --rm -v "${PWD}/data:/app/data" cedar-relay --scrape-only
docker run --rm --env-file .env cedar-relay
docker run --rm --env-file .env cedar-relay --ask "How do I add a YouTube video?"
```

For native runs install `pip install -r requirements.txt`, export the variables and run `python main.py`. Each sync exits after one pass. Keep the data mount writable by UID 10001.

## Data and scheduling

Start with YouTube search and the English feed up to 30 unique articles. Recheck previously indexed IDs outside this selection. Keep missing articles until reviewed. Each Markdown file retains the source URL. Split near newlines at 3900 UTF-8 bytes including title and URL, one file per part, below the 4096-token static limit with zero overlap. Logs count completed new parts, not provider telemetry. SHA-256 and part metadata persist in the store. A retry reuses completed parts. Replaced files are detached after indexing, not deleted from project storage.

[Daily runs and logs](https://github.com/Tonytai2611/cedar-relay-2611/actions/workflows/daily.yml) run at 02:17 UTC. Set repository secrets `API_KEY` and `VECTOR_STORE_ID` for scheduled or manual sync. Pushes and unconfigured jobs only test and scrape.

## Evidence

For the Playground check, use `PROMPT` from `modules/knowledge/service.py`, enable File Search on the same store and ask the sample question above. A live screenshot with cited article URLs is pending credentials.
