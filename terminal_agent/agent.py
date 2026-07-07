"""
Core agent loop: takes a plain-English task, asks the LLM for the next
shell command to run, and decides when the task is complete.
"""

import os
import json
from groq import Groq
import platform

def detect_platform() -> str:
    system = platform.system()
    if system == "Windows":
        return "Windows Command Prompt (cmd.exe)"
    elif system == "Linux":
        return "Linux/WSL Ubuntu"
    return system  # fallback, e.g. "Darwin" for Mac

MODEL = "llama-3.3-70b-versatile"
MAX_ITERATIONS = 12  # hard budget so the agent can never loop forever

SYSTEM_PROMPT = """You are a terminal automation agent running on {platform}.
Given a task and the history of commands already run (with their output),
respond with EXACTLY ONE JSON object, nothing else:

{{"done": false, "command": "the next shell command to run", "reason": "why"}}

or, if the task is fully complete:

{{"done": true, "command": null, "reason": "summary of what was accomplished"}}

Rules:
- One command at a time. Never chain unrelated steps with && unless it's one logical action.
- Prefer non-interactive flags (-y, --yes) so commands don't hang waiting for input.
- If a previous command failed, adapt: read the error and try a fix, don't repeat it blindly.
- Never invent success — if unsure the task is done, verify with a command first.
"""


class Agent:
    def __init__(self, api_key: str | None = None, platform: str | None = None):
        self.client = Groq(api_key=api_key or os.getenv("GROQ_API_KEY"))
        self.platform = platform or detect_platform()
        self.history: list[dict] = []

    def _ask_llm(self, task: str) -> dict:
        history_text = "\n".join(
            f"$ {h['command']}\n{h['output'][:800]}" for h in self.history
        ) or "(no commands run yet)"

        response = self.client.chat.completions.create(
            model=MODEL,
            temperature=0,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT.format(platform=self.platform)},
                {"role": "user", "content": f"Task: {task}\n\nHistory:\n{history_text}"},
            ],
        )
        raw = response.choices[0].message.content.strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"done": True, "command": None, "reason": f"Could not parse model output: {raw[:200]}"}

    def next_step(self, task: str) -> dict:
        """Returns the next decision: {done, command, reason}"""
        return self._ask_llm(task)

    def record(self, command: str, output: str):
        self.history.append({"command": command, "output": output})

    def iterations_left(self) -> int:
        return MAX_ITERATIONS - len(self.history)