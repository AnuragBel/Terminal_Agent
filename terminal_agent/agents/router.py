"""
agents/router.py
Classifies an incoming task and picks which specialist agent should handle it.
One cheap, fast LLM call — no tool execution, just classification.
"""
import os
import json
from groq import Groq, RateLimitError

ROUTER_MODEL = "llama-3.1-8b-instant"

ROUTER_PROMPT = """You are a task router for a personal AI assistant with three specialists:
- "system": tasks that need to run shell commands, open apps/websites, manage files,
  or do anything general that changes something on the computer.
  Examples: "open youtube", "list files in Downloads", "delete old logs", "open whatsapp"
- "research": tasks that need to look something up and give a text answer, with no
  system action needed.
  Examples: "what's the weather in Pune", "summarize the latest AI news",
  "who won the match yesterday", "explain what a transformer model is"
- "sysadmin": server/machine administration tasks — user accounts, quotas, reboot time,
  storage/CPU/RAM stats, VNC setup, password resets, CPU throttling, onboarding/offboarding users.
  Examples: "when was last reboot", "storage utilization of this server", "reset password for user X",
  "allocate storage quota for user Y", "assign CPU core and RAM throttle to user Z",
  "create new users from csv", "deboard user from server"
Given the task below, respond with EXACTLY ONE JSON object, nothing else:
{{"agent": "system"}} or {{"agent": "research"}} or {{"agent": "sysadmin"}}
Task: {task}
"""

class Router:
    def __init__(self, api_key: str | None = None):
        self.client = Groq(api_key=api_key or os.getenv("GROQ_API_KEY"))

    def route(self, task: str) -> str:
        try:
            response = self.client.chat.completions.create(
                model=ROUTER_MODEL,
                temperature=0,
                messages=[{"role": "user", "content": ROUTER_PROMPT.format(task=task)}],
            )
        except RateLimitError:
            return "system"  # safe default when rate-limited — don't crash

        raw = response.choices[0].message.content.strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            result = json.loads(raw)
            agent = result.get("agent", "system")
            return agent if agent in ("system", "research", "sysadmin") else "system"
        except json.JSONDecodeError:
            return "system"