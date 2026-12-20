"""Build citations from File Search evidence rather than generated links."""
import re

NO_EVIDENCE = "I couldn't verify an answer in the uploaded documentation."
ARTICLE = re.compile(r"https://support\.optisigns\.com/hc/en-us/articles/(\d+)(?:-[^\s<>]+)?")


def grounded_answer(result):
    candidates = result.candidates or []
    metadata = candidates[0].grounding_metadata if candidates else None
    sources = {}
    chunks = metadata.grounding_chunks if metadata else None
    for chunk in chunks or []:
        context = chunk.retrieved_context
        if not context:
            continue
        # Every uploaded part repeats the URL. Some responses return just the filename.
        header = re.search(r"(?m)^Article URL: (\S+)", context.text or "")
        article = ARTICLE.fullmatch(header[1]) if header else None
        name = re.fullmatch(r"(\d+)-\d+\.md", context.title or "")
        if article and (not name or name[1] == article[1]):
            sources[article[1]] = article[0]
        elif name:
            sources.setdefault(name[1], f"https://support.optisigns.com/hc/en-us/articles/{name[1]}")
    if not sources:
        return NO_EVIDENCE

    # Prefer cited IDs that appear in the retrieved set. Never print model-supplied URLs.
    cited = list(dict.fromkeys(ARTICLE.findall(result.text)))
    if any(key not in sources for key in cited):
        return NO_EVIDENCE
    body = re.sub(r"(?im)^(?:For (?:more|further) [^\n]*?)?\s*(?:[-*]\s*)?\**Article URL:.*$", "", result.text)
    body = re.sub(r"(?i)\**Article URL:\**", "", body)
    body = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", body)
    body = re.sub(r"https?://\S+", "", body, flags=re.I).strip()
    if not body:
        return NO_EVIDENCE
    links = [sources[key] for key in (cited or list(sources))[:3]]
    return body + "\n\n" + "\n".join("Article URL: " + link for link in links)
