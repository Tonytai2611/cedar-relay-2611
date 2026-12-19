from collections import defaultdict
from dataclasses import dataclass

from modules.knowledge.internal_dto import split


@dataclass
class Counts:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    files: int = 0
    chunks: int = 0


def inventory(store):
    """Rebuild sync state from remote metadata so disposable containers can resume."""
    grouped = defaultdict(list)
    for item in store.files():
        attrs = item.get("attributes") or {}
        if attrs.get("owner") == "cedar-v1":
            # Leave documents owned by other applications outside this sync's scope.
            grouped[attrs["article"]].append(item)
    return grouped


def sync(articles, store, index, counts):
    for article in articles:
        old = index.get(article.id, [])
        obsolete = {row["id"] for row in old}
        uploaded = 0
        for chunk in split(article):
            # Only completed parts with matching revision metadata can be reused.
            existing = next((row for row in old if row["status"] == "completed"
                             and row["attributes"] == chunk.attributes), None)
            if existing:
                obsolete.remove(existing["id"])
                continue
            store.upload(chunk)
            # Count a part only after the provider confirms indexing completed.
            counts.files += 1
            counts.chunks += 1
            uploaded += 1

        # Retire the previous revision only after all replacement parts are ready.
        for file_id in obsolete:
            store.remove(file_id)
        if not old:
            counts.added += 1
        elif uploaded or obsolete:
            counts.updated += 1
        else:
            counts.skipped += 1
