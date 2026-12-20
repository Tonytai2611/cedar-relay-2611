import io
import re
import time

from google import genai
from .citations import grounded_answer

PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


class GeminiStore:
    def __init__(self, key, store_id="", client=None):
        if not key or (store_id and not re.fullmatch(r"fileSearchStores/[a-zA-Z0-9_-]+", store_id)):
            raise ValueError("Set GEMINI_API_KEY or API_KEY and check GEMINI_FILE_SEARCH_STORE")
        self.client = client or genai.Client(api_key=key)
        self.store_id = store_id

    def create(self):
        return self.client.file_search_stores.create(config={"display_name": "Cedar Relay"}).name

    def require_store(self):
        if not self.store_id:
            raise ValueError("Run --create-store, then set GEMINI_FILE_SEARCH_STORE")

    def files(self):
        self.require_store()
        for document in self.client.file_search_stores.documents.list(parent=self.store_id):
            attrs = {}
            for item in document.custom_metadata or []:
                attrs[item.key] = item.string_value if item.string_value is not None else int(item.numeric_value)
            # Gemini numeric metadata can round large Zendesk IDs. Recover legacy
            # IDs from the exact display name and store all future values as text.
            match = re.fullmatch(r"(\d+)-(\d+)\.md", document.display_name or "")
            if attrs.get("owner") == "cedar-v1" and match:
                attrs["article"] = int(match[1])
                attrs["part"] = int(match[2])
            for key in ("article", "part", "total"):
                if key in attrs:
                    attrs[key] = int(attrs[key])
            yield dict(id=document.name, attributes=attrs,
                       status="completed" if document.state == "STATE_ACTIVE" else "pending")

    def upload(self, chunk):
        """Upload through the API and wait for indexing before declaring success."""
        self.require_store()
        metadata = [
            dict(key=k, string_value=str(v))
            for k, v in chunk.attributes.items()
        ]
        stream = io.BytesIO(chunk.text.encode())
        operation = self.client.file_search_stores.upload_to_file_search_store(
            file=stream, file_search_store_name=self.store_id,
            config=dict(display_name=chunk.name, mime_type="text/markdown",
                        custom_metadata=metadata,
                        chunking_config={"white_space_config": {
                            "max_tokens_per_chunk": 512, "max_overlap_tokens": 0}}))
        for _ in range(90):
            if operation.done:
                if operation.error:
                    raise RuntimeError(f"Gemini indexing failed for {chunk.name}")
                return
            time.sleep(2)
            operation = self.client.operations.get(operation)
        raise TimeoutError(chunk.name)

    def remove(self, file_id):
        self.require_store()
        if not file_id.startswith(self.store_id + "/documents/"):
            raise ValueError("Document belongs to another store")
        self.client.file_search_stores.documents.delete(name=file_id, config={"force": True})

    def ask(self, question, model):
        # Bind each question to the existing store and the assignment's system prompt.
        self.require_store()
        result = self.client.models.generate_content(
            model=model, contents=question,
            config={"system_instruction": PROMPT,
                    "tools": [{"file_search": {"file_search_store_names": [self.store_id]}}]})
        if not result.text:
            raise RuntimeError("No assistant response")
        return grounded_answer(result)
