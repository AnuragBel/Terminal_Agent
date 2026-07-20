"""
agents/research_agent.py
Handles tasks that need a text answer (lookup/summarize), not a system action.
Appends real source links (fetched via search, never LLM-generated) at the bottom.
"""

import os
from groq import Groq
from .search_tool import search

RESEARCH_MODEL = "llama-3.3-70b-versatile"

RESEARCH_SYSTEM_PROMPT = """You are a research assistant. Answer the user's question
clearly and concisely in plain text (2-5 sentences unless more detail is asked for),
using the search results below as your source of truth for anything current or factual.
Do not include links or URLs in your answer — those will be added separately.
"""


class ResearchAgent:
    def __init__(self, api_key: str | None = None):
        self.client = Groq(api_key=api_key or os.getenv("GROQ_API_KEY"))

    def answer(self, task: str) -> str:
        try:
            context, urls = search(task)
        except Exception as e:
            context, urls = f"(search failed: {e})", []

        user_content = f"{task}\n\nSearch results:\n{context}" if context else task

        response = self.client.chat.completions.create(
            model=RESEARCH_MODEL,
            temperature=0.3,
            messages=[
                {"role": "system", "content": RESEARCH_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        )
        answer_text = response.choices[0].message.content.strip()

        if urls:
            links_block = "\n".join(f"Link - {u['url']}" for u in urls)
            return f"{answer_text}\n\n{links_block}"
        return answer_text