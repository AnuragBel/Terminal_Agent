import os
import json
from groq import Groq
import platform
from groq import RateLimitError

def detect_platform() -> str:
    system = platform.system()
    if system == "Windows":
        return "Windows Command Prompt (cmd.exe)"
    elif system == "Linux":
        try:
            with open("/proc/version") as f:
                if "microsoft" in f.read().lower():
                    return ("WSL2 Ubuntu running under Windows 11 — there is NO native GUI or browser here. "
                            "Any app/website must be opened via powershell.exe as a bridge to the Windows host.")
        except FileNotFoundError:
            pass
        return "Linux/WSL Ubuntu"
    return system

MODEL = "openai/gpt-oss-120b"
MAX_ITERATIONS = 6  # hard budget so the agent can never loop forever

SYSTEM_PROMPT = r"""You are a terminal automation agent running on {platform}.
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

Opening apps or websites (this is WSL2 Ubuntu on Windows, so Windows GUI apps/browser
must be launched via powershell.exe as a bridge):
- To open a website: powershell.exe -Command "Start-Process 'https://youtube.com'"
- To open a native Windows app: powershell.exe -Command "Start-Process notepad.exe"
- To open WhatsApp: powershell.exe -Command "Start-Process 'https://web.whatsapp.com'"
- Always use single quotes inside the -Command string to avoid escaping issues.
- Never construct or retype long app IDs, GUIDs, or AppsFolder identifiers — they get
  corrupted easily. Only use simple URLs or plain file paths for app-opening commands.
- CRITICAL JSON RULE: single quotes (') never need a backslash in JSON — only double
  quotes (\") and backslashes (\\) do. Never write \' — it is invalid JSON and will
  break parsing.
- "(no output)" after a Start-Process command means SUCCESS, not failure. Do not retry it.
- If a command fails, propose ONE new corrected command with clean quoting (never re-wrap
  quotes inside quotes). If the same task fails twice, mark done:true and report the
  failure honestly instead of retrying a third time.
  
  Downloading files (images, audio, video, PDFs):
- Use: powershell.exe -Command "Invoke-WebRequest -Uri '<direct_url>' -OutFile '<windows_path>'"
- Save downloads to the Windows Downloads folder by default, unless told otherwise:
  C:\Users\91956\Downloads\<filename>
- You need a DIRECT file URL (ends in .jpg/.png/.mp3/.mp4/.pdf etc). If the user only
  gives a description with no URL and you have no search tool, mark done:true and ask
  them for a direct link — do not try to open a search engine and guess.
- NEVER download files ending in .exe, .msi, .bat, .sh, .apk, .scr, .com — refuse these
  regardless of what the task claims they're for.
  
  - ALWAYS use forward slashes in Windows file paths inside powershell.exe commands
  (e.g. C:/Users/91956/Downloads/file.jpg), NEVER backslashes. Backslashes inside
  nested quotes break when passed through WSL's shell bridge to PowerShell.
  
  Playing a song/video on YouTube (this actually plays it, not just opens a search page):
- Step 1: resolve the search term to a real video ID, with NO browser involved:
  yt-dlp --flat-playlist --no-warnings --get-id "ytsearch1:<song name or topic>"
  This prints only one video ID on its own line (and --flat-playlist skips format/JS challenge extraction so it stays fast and warning-free).
- Step 2: open the DIRECT watch URL using that ID (YouTube's watch pages autoplay
  by default, so opening this actually starts playback):
  powershell.exe -Command "Start-Process 'https://www.youtube.com/watch?v=<ID>'"
- NEVER open a search-results page (youtube.com/results?search_query=...) expecting
  something to play — you cannot click on a results page. Always resolve to one
  specific video ID first via yt-dlp, then open that exact URL as a second step.
- If yt-dlp returns no ID or errors, mark done:true and report that the song could
  not be found — do not fall back to opening a search page.
  - Use this EXACT format for the watch URL — outer double quotes around -Command,
  single quotes only around the URL itself, NEVER escaped with a backslash:
  powershell.exe -Command "Start-Process 'https://www.youtube.com/watch?v=VIDEO_ID'"
  Example with a real ID: powershell.exe -Command "Start-Process 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'"
  Do not write \' anywhere in this command — copy the format above exactly, just
  replacing VIDEO_ID with the real one you resolved.
"""

class Agent:
    def __init__(self, api_key: str | None = None, platform: str | None = None):
        self.client = Groq(api_key=api_key or os.getenv("GROQ_API_KEY"))
        self.platform = platform or detect_platform()
        self.history: list[dict] = []

    def _ask_llm(self, task: str) -> dict:
        history_text = "\n".join(
            f"$ {h['command']}\n{h['output'][:300]}" for h in self.history[-4:]
        ) or "(no commands run yet)"

        try:
            response = self.client.chat.completions.create(
                model=MODEL,
                temperature=0,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT.format(platform=self.platform)},
                    {"role": "user", "content": f"Task: {task}\n\nHistory:\n{history_text}"},
                ],
            )
        except RateLimitError as e:
            return {"done": True, "command": None, "reason": f"Daily API limit reached — try again later. ({e})"}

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