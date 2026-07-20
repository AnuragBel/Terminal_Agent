"""
agents/search_tool.py
Wraps Tavily search — returns both a text summary for the LLM's context
AND the real URLs, kept separate so URLs are never LLM-generated (avoids hallucination).
"""

import os
from tavily import TavilyClient


def search(query: str, max_results: int = 3):
    client = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
    response = client.search(query=query, max_results=max_results)

    results = response.get("results", [])
    context_text = "\n\n".join(
        f"{r['title']}: {r['content'][:300]}" for r in results
    )
    urls = [{"title": r["title"], "url": r["url"]} for r in results]

    return context_text, urls
