"""
Executes shell commands with a three-tier safety model and persistent working directory.
"""

import subprocess
import platform as plt
import os

IS_WINDOWS = plt.system() == "Windows"

if IS_WINDOWS:
    BLOCKED_PATTERNS = [
        "rd /s /q c:\\", "format c:", "del /f /s /q c:\\*", "runas",
        ".exe'", ".exe\"", ".msi'", ".msi\"", ".bat'", ".bat\"",
        ".scr'", ".scr\"", ".apk'", ".apk\"", 
    ]  # block executable downloads outright
    
    CONFIRM_PATTERNS = [
        "del ", "rd ", "rmdir", "taskkill", "shutdown",
        "remove-item", "stop-process", "pip install", "npm install",
        "start-process",
        "invoke-webrequest", "curl ", "wget ",
    ]
else:
    BLOCKED_PATTERNS = [
        "rm -rf /", "mkfs", "dd if=", ":(){ :|:& };:", "> /dev/sda",
        "chmod -R 777 /", "curl | bash", "wget | sh", "runas",
        ".exe'", ".exe\"", ".msi'", ".msi\"", ".bat'", ".bat\"",
        ".scr'", ".scr\"", ".apk'", ".apk\"", "userdel -r", "userdel --remove",
    ]
    CONFIRM_PATTERNS = [
        "rm ", "sudo", "mv ", "chmod", "chown", "kill", "shutdown", "reboot",
        "git push --force", "docker rm", "docker system prune",
        "pip install", "npm install", "apt install", "start-process",
        "invoke-webrequest", "curl ", "wget ",
        "pkill", "visudo", "limits.conf", "setfacl",
]       

SENSITIVE_PATTERNS = [
    "login data", "cookies", ".ssh", "id_rsa", ".env", "credentials",
    "wallet.dat", "appdata\\roaming", "\\google\\chrome\\user data",
    "keychain", "password", ".pem", ".pfx", "chrome://settings",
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


def run_command(command: str, cwd: str, auto_approve: bool = False, timeout: int = 30):
    """
    Returns (output_text, executed_bool, new_cwd).
    'cd' commands are handled directly in Python so directory changes
    persist across commands, instead of being lost when each subprocess exits.
    """
    tier = classify(command)

    if tier == "BLOCKED":
        return (f"[BLOCKED] This command matches a destructive or sensitive-data pattern and will never run: {command}", False, cwd)

    if tier == "CONFIRM" and not auto_approve:
        answer = input(f"  WARNING - about to run: {command}\n  Proceed? [y/N]: ").strip().lower()
        if answer != "y":
            return ("[SKIPPED] User did not approve this command.", False, cwd)

    stripped = command.strip()

    # Handle "cd" specially so the directory change actually persists
    if stripped == "cd" or stripped.startswith("cd "):
        target = stripped[2:].strip().strip('"').strip("'") or os.path.expanduser("~")
        new_dir = target if os.path.isabs(target) else os.path.normpath(os.path.join(cwd, target))
        if os.path.isdir(new_dir):
            return (f"Changed directory to: {new_dir}", True, new_dir)
        return (f"[ERROR] No such directory: {new_dir}", False, cwd)

    try:
        result = subprocess.run(
            command, shell=True, cwd=cwd, capture_output=True, text=True,
            timeout=timeout, stdin=subprocess.DEVNULL
        )
        output = (result.stdout or "") + (result.stderr or "")
        return (output.strip() or "(no output)", True, cwd)
    except subprocess.TimeoutExpired:
        return (f"[TIMEOUT] Command exceeded {timeout}s and was killed.", False, cwd)
    except Exception as e:
        return (f"[ERROR] {e}", False, cwd)