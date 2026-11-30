"""Demo web-search capability: wired into a run via tools: {"web_search": "builtin:web_search"}."""
def search(query: str) -> str:
    """Return a demo search digest. Replace the body with a real API call."""
    return f"[demo search] top result for '{query}': lens-harness docs — traceable agent runs"
