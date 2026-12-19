import re
import time

import requests

BASE = "https://api.openai.com/v1"
PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


class OpenAIStore:
    def __init__(self, key, store_id, http=None):
        if not key or not re.fullmatch(r"vs_[a-zA-Z0-9_-]+", store_id):
            raise ValueError("Set API_KEY and VECTOR_STORE_ID")
        self.http = http or requests.Session()
        self.http.headers.update(Authorization=f"Bearer {key}")
        self.path = f"/vector_stores/{store_id}/files"
        self.store_id = store_id

    def call(self, method, path, **options):
        response = self.http.request(method, BASE + path, timeout=90, **options)
        response.raise_for_status()
        return response.json()

    def files(self):
        params = {"limit": 100}
        while True:
            page = self.call("GET", self.path, params=params)
            yield from page["data"]
            if not page["has_more"]:
                break
            params = dict(limit=100, after=page["last_id"])

    def upload(self, chunk):
        file_id = self.call("POST", "/files", data={"purpose": "assistants"},
                            files={"file": (chunk.name, chunk.text.encode(), "text/markdown")})["id"]
        payload = dict(file_id=file_id, attributes=chunk.attributes, chunking_strategy={
            "type": "static", "static": {"max_chunk_size_tokens": 4096, "chunk_overlap_tokens": 0}
        })
        record = self.call("POST", self.path, json=payload)
        for _ in range(90):
            if record["status"] == "completed":
                return
            if record["status"] != "in_progress":
                raise RuntimeError(f"Indexing failed for {chunk.name}")
            time.sleep(2)
            record = self.call("GET", f"{self.path}/{file_id}")
        raise TimeoutError(chunk.name)

    def remove(self, file_id):
        self.call("DELETE", f"{self.path}/{file_id}")

    def ask(self, question, model):
        tool = dict(type="file_search", vector_store_ids=[self.store_id])
        result = self.call("POST", "/responses", json=dict(
            model=model, instructions=PROMPT, input=question, tools=[tool],
            tool_choice={"type": "file_search"}, store=False))
        answer = "\n".join(c["text"] for item in result["output"] for c in item.get("content", [])
                           if c["type"] == "output_text")
        if not answer:
            raise RuntimeError("No assistant response")
        return answer
