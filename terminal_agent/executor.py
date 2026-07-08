"""
Executes shell commands with a three-tier safety model:
  1. BLOCKED   - never run, no matter what (destructive or sensitive-data patterns)
  2. CONFIRM   - ask the user before running (risky but sometimes legitimate)
  3. AUTO      - safe to run without asking
"""

import subprocess
import platform as plt

IS_WINDOWS = plt.system() == "Windows"

if IS_WINDOWS:
    BLOCKED_PATTERNS = [
        "rd /s /q c:\\", "format c:", "del /f /s /q c:\\*", "runas",
    ]
    CONFIRM_PATTERNS = [
        "del ", "rd ", "rmdir", "taskkill", "shutdown",
        "remove-item", "stop-process", "pip install", "npm install",
    ]
else:
    BLOCKED_PATTERNS = [
        "rm -rf /", "mkfs", "dd if=", ":(){ :|:& };:", "> /dev/sda",
        "chmod -R 777 /", "curl | bash", "wget | sh", "runas",
    ]
    CONFIRM_PATTERNS = [
        "rm ", "sudo", "mv ", "chmod", "chown", "kill", "shutdown", "reboot",
        "git push --force", "docker rm", "docker system prune",
        "pip install", "npm install", "apt install",
    ]

# Applies on every OS — reading these is blocked outright, never asked
SENSITIVE_PATTERNS = [
    "login data", "cookies", ".ssh", "id_rsa", ".env", "credentials",
    "wallet.dat", "appdata\\roaming", "\\google\\chrome\\user data",
    "keychain", "password", ".pem", ".pfx",
]


def classify(command: str) -> str:
    lower = command.lower()
    if any(p in lower for p in BLOCKED_PATTERNS):
        return "BLOCKED"
    if any(p in lower for p in SENSITIVE_PATTERNS):
        return "BLOCKED"
    if any(p in lower for p in CONFIRM_PATTERNS):
        return "CONFIRM"
    return "AUTO"


def run_command(command: str, auto_approve: bool = False, timeout: int = 30) -> tuple[str, bool]:
    """Returns (output_text, executed_bool)."""
    tier = classify(command)

    if tier == "BLOCKED":
        return (f"[BLOCKED] This command matches a destructive or sensitive-data pattern and will never run: {command}", False)

    if tier == "CONFIRM" and not auto_approve:
        answer = input(f"  ⚠️  About to run: {command}\n  Proceed? [y/N]: ").strip().lower()
        if answer != "y":
            return ("[SKIPPED] User did not approve this command.", False)

    try:
        result = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            timeout=timeout, stdin=subprocess.DEVNULL
        )
        output = (result.stdout or "") + (result.stderr or "")
        return (output.strip() or "(no output)", True)
    except subprocess.TimeoutExpired:
        return (f"[TIMEOUT] Command exceeded {timeout}s and was killed.", False)
    except Exception as e:
        return (f"[ERROR] {e}", False)