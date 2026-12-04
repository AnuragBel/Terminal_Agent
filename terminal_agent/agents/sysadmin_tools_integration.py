import subprocess
import functools
import json
from groq import Groq
from dotenv import load_dotenv
import httpx
import time
import re
import subprocess

load_dotenv()

client = Groq(http_client=httpx.Client(http2=False))  

from .output import (
    print_task, print_router, print_tool_call, print_write_confirmation,
    print_critical_confirmation, print_tool_result, print_final_answer,
    print_fatal_error,
)

def _redact(text: str) -> str:
    """Basic redaction for anything that looks like a password/token in command output."""
    text = re.sub(r'(password|passwd|token|key)\s*[:=]\s*\S+', r'\1: [REDACTED]', text, flags=re.IGNORECASE)
    return text

# ---------------------------------------------------------------------------
# 1. TIER REGISTRY — central source of truth for risk level per tool
# ---------------------------------------------------------------------------

TOOL_REGISTRY = {}  # name -> {"fn": callable, "tier": str, "schema": dict}


def register_tool(tier: str, schema: dict):
    """
    Decorator that both registers the function AND attaches its tier,
    so the dispatcher never has to guess how risky a call is.

    tier: "READ" | "WRITE" | "CRITICAL"
    schema: the Groq/OpenAI-style function schema for this tool
    """
    def decorator(fn):
        TOOL_REGISTRY[schema["name"]] = {
            "fn": fn,
            "tier": tier,
            "schema": schema,
        }

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# 2. TOOL DEFINITIONS
# ---------------------------------------------------------------------------

@register_tool(
    tier="READ",
    schema={
        "name": "get_last_reboot",
        "description": "Get the last reboot/shutdown time of the server",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
)
def get_last_reboot():
    out = subprocess.run(["who", "-b"], capture_output=True, text=True)
    return {"result": out.stdout.strip()}


@register_tool(
    tier="READ",
    schema={
        "name": "get_storage_utilization",
        "description": "Get disk/storage utilization for all mounted filesystems",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
)
def get_storage_utilization():
    out = subprocess.run(["df", "-h"], capture_output=True, text=True)
    return {"result": out.stdout.strip()}


@register_tool(
    tier="READ",
    schema={
        "name": "get_health_stats",
        "description": "Get overall health statistics: uptime, memory, disk, CPU load",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
)
def get_health_stats():
    uptime = subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip()
    mem = subprocess.run(["free", "-h"], capture_output=True, text=True).stdout.strip()
    disk = subprocess.run(["df", "-h", "/"], capture_output=True, text=True).stdout.strip()
    load = subprocess.run(["top", "-bn1"], capture_output=True, text=True).stdout.split("\n")[:5]
    return {
        "uptime": uptime,
        "memory": mem,
        "disk_root": disk,
        "top_processes": "\n".join(load),
    }


@register_tool(
    tier="WRITE",
    schema={
        "name": "set_user_quota",
        "description": "Set a disk quota for a user on /home",
        "parameters": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "soft_gb": {"type": "integer"},
                "hard_gb": {"type": "integer"},
            },
            "required": ["username", "soft_gb", "hard_gb"],
        },
    },
)
def set_user_quota(username: str, soft_gb: int, hard_gb: int):
    cmd = ["setquota", "-u", username, f"{soft_gb}G", f"{hard_gb}G", "0", "0", "/home"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return {"success": result.returncode == 0, "stderr": result.stderr}


@register_tool(
    tier="WRITE",
    schema={
        "name": "onboard_users_from_csv",
        "description": "Create new Linux users from a CSV file. CSV must have columns: username,fullname",
        "parameters": {
            "type": "object",
            "properties": {
                "csv_path": {"type": "string", "description": "Absolute path to the CSV file"},
            },
            "required": ["csv_path"],
        },
    },
)
def onboard_users_from_csv(csv_path: str):
    import csv
    import os

    if not os.path.isfile(csv_path):
        return {"error": f"File not found: {csv_path}"}

    created, failed = [], []
    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            username = row.get("username", "").strip()
            fullname = row.get("fullname", "").strip()
            if not username:
                continue
            cmd = ["useradd", "-m", "-c", fullname, username]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0:
                created.append(username)
            else:
                failed.append({"username": username, "error": result.stderr.strip()})

    return {"created": created, "failed": failed}


@register_tool(
    tier="CRITICAL",
    schema={
        "name": "reset_user_password",
        "description": "Reset a user's password and force change at next login",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def reset_user_password(username: str):
    import secrets
    temp_pass = secrets.token_urlsafe(9)
    subprocess.run(["chpasswd"], input=f"{username}:{temp_pass}", text=True)
    subprocess.run(["chage", "-d", "0", username])
    return {"username": username, "temp_password": temp_pass}


# ---------------------------------------------------------------------------
# 3. CONFIRMATION GATE — this is the piece that actually enforces tiers
# ---------------------------------------------------------------------------

def confirm(tool_name: str, args: dict, require_typed_yes: bool = False) -> bool:
    """Blocking CLI confirmation. Swap this for your Telegram/UI confirm
    flow if tagent-cli is running non-interactively."""
    if require_typed_yes:
        print_critical_confirmation(tool_name, args)
        typed = input("Type 'yes' exactly to proceed: ")
        return typed.strip() == "yes"
    else:
        print_write_confirmation(tool_name, args)
        typed = input("Proceed? [y/N]: ")
        return typed.strip().lower() == "y"


def dispatch_tool_call(tool_name: str, arguments: dict):
    """
    Central dispatcher — every tool call from the LLM passes through here.
    This is where tier enforcement actually happens, not inside the
    individual tool functions.
    """
    entry = TOOL_REGISTRY.get(tool_name)
    if entry is None:
        return {"error": f"Unknown tool: {tool_name}"}

    tier = entry["tier"]
    fn = entry["fn"]

    if tier == "READ":
        result = fn(**arguments)
        print_tool_result(tool_name, result)
        return result

    elif tier == "WRITE":
        if not confirm(tool_name, arguments):
            result = {"cancelled": True, "reason": "user declined confirmation"}
            print_tool_result(tool_name, result)
            return result
        result = fn(**arguments)
        print_tool_result(tool_name, result)
        return result

    elif tier == "CRITICAL":
        if not confirm(tool_name, arguments, require_typed_yes=True):
            result = {"cancelled": True, "reason": "typed-yes confirmation not given"}
            print_tool_result(tool_name, result)
            return result
        result = fn(**arguments)
        print_tool_result(tool_name, result)
        _audit_log(tool_name, arguments, result)
        return result

    return {"error": f"Unrecognized tier '{tier}' for tool {tool_name}"}


def _audit_log(tool_name, arguments, result):
    with open("audit.log", "a") as f:
        import datetime
        f.write(json.dumps({
            "timestamp": datetime.datetime.now().isoformat(),
            "tool": tool_name,
            "arguments": arguments,
            "result": result,
        }) + "\n")


# ---------------------------------------------------------------------------
# 4. AGENT LOOP — wire the registry into your existing Groq call
# ---------------------------------------------------------------------------

def build_groq_tools():
    """Convert TOOL_REGISTRY into the format Groq's API expects."""
    return [
        {"type": "function", "function": entry["schema"]}
        for entry in TOOL_REGISTRY.values()
    ]


def run_agent_turn(messages: list, retries: int = 2, max_turns: int = 2, _turn: int = 0):
    if _turn >= max_turns:
        return "[STOPPED] Reached the safety limit for chained actions in one task. If you need more, ask again specifically."

    for attempt in range(retries + 1):
        try:
            response = client.chat.completions.create(
                model="openai/gpt-oss-120b",
                messages=messages,
                tools=build_groq_tools(),
                tool_choice="auto",
                timeout=15,
            )
            break
        except Exception as e:
            if attempt == retries:
                return f"[ERROR after {retries+1} attempts] {e}"
            continue

    msg = response.choices[0].message

    if msg.tool_calls:
        messages.append(msg)
        for call in msg.tool_calls:
            args = json.loads(call.function.arguments) or {}
            result = dispatch_tool_call(call.function.name, args)
            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result),
            })
        return run_agent_turn(messages, retries, max_turns, _turn + 1)

    return msg.content

@register_tool(
    tier="READ",
    schema={
        "name": "get_cpu_ram_heatmap",
        "description": "Sample CPU (per-core) and RAM usage over a few seconds to build a usage heatmap",
        "parameters": {
            "type": "object",
            "properties": {
                "duration_sec": {"type": "integer", "description": "How many 1-second samples to take, default 5"},
            },
            "required": [],
        },
    },
)
def get_cpu_ram_heatmap(duration_sec: int = 5):
    import shutil

    samples = []
    has_mpstat = shutil.which("mpstat") is not None

    for i in range(duration_sec):
        mem = subprocess.run(["free", "-m"], capture_output=True, text=True).stdout
        if has_mpstat:
            cpu = subprocess.run(["mpstat", "-P", "ALL", "1", "1"], capture_output=True, text=True).stdout
        else:
            cpu = subprocess.run(["top", "-bn1"], capture_output=True, text=True).stdout.split("\n")[2]
        samples.append({"sample": i + 1, "cpu": cpu.strip(), "mem": mem.strip()})

    return {"samples": samples, "note": "install 'sysstat' package for per-core mpstat detail" if not has_mpstat else None}

@register_tool(
    tier="WRITE",
    schema={
        "name": "move_old_data_to_nfs",
        "description": "Move files older than N days from a source path (e.g. SSD) to an NFS-mounted destination",
        "parameters": {
            "type": "object",
            "properties": {
                "source_path": {"type": "string", "description": "Directory to scan for old files"},
                "nfs_dest_path": {"type": "string", "description": "NFS mount destination directory"},
                "older_than_days": {"type": "integer", "description": "Move files older than this many days"},
            },
            "required": ["source_path", "nfs_dest_path", "older_than_days"],
        },
    },
)
def move_old_data_to_nfs(source_path: str, nfs_dest_path: str, older_than_days: int):
    import os

    DANGEROUS_PATHS = {"/", "/etc", "/bin", "/usr", "/var", "/boot", "/root", "/lib", "/sys", "/proc"}
    if os.path.abspath(source_path) in DANGEROUS_PATHS:
        return {"error": f"Refusing to operate on protected system path: {source_path}"}

    if not os.path.isdir(source_path):
        return {"error": f"Source path not found: {source_path}"}
    
    # Find old files
    find_cmd = ["find", source_path, "-type", "f", "-mtime", f"+{older_than_days}"]
    find_result = subprocess.run(find_cmd, capture_output=True, text=True)
    old_files = [f for f in find_result.stdout.strip().split("\n") if f]

    if not old_files:
        return {"moved": 0, "message": "No files older than the threshold found"}

    moved, failed = [], []
    for f in old_files:
        rsync_cmd = ["rsync", "-a", "--remove-source-files", f, nfs_dest_path]
        result = subprocess.run(rsync_cmd, capture_output=True, text=True)
        if result.returncode == 0:
            moved.append(f)
        else:
            failed.append({"file": f, "error": result.stderr.strip()})

    return {"moved_count": len(moved), "failed_count": len(failed), "failed": failed}

@register_tool(
    tier="CRITICAL",
    schema={
        "name": "deboard_user",
        "description": "Back up a user's home directory to NFS, then delete the user account",
        "parameters": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "nfs_backup_path": {"type": "string", "description": "NFS directory to store the backup tarball"},
            },
            "required": ["username", "nfs_backup_path"],
        },
    },
)
def deboard_user(username: str, nfs_backup_path: str):
    import os
    import datetime

    home_dir = f"/home/{username}"
    if not os.path.isdir(home_dir):
        return {"error": f"Home directory not found: {home_dir}"}
    if not os.path.isdir(nfs_backup_path):
        return {"error": f"NFS backup path not found or not mounted: {nfs_backup_path}"}

    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file = os.path.join(nfs_backup_path, f"{username}_backup_{timestamp}.tar.gz")

    tar_cmd = ["tar", "-czf", backup_file, "-C", "/home", username]
    tar_result = subprocess.run(tar_cmd, capture_output=True, text=True)

    if tar_result.returncode != 0:
        return {"error": "Backup failed, user NOT deleted", "stderr": tar_result.stderr}

    if not os.path.isfile(backup_file):
        return {"error": "Backup file missing after tar, user NOT deleted"}

    del_cmd = ["userdel", "-r", username]
    del_result = subprocess.run(del_cmd, capture_output=True, text=True)

    return {
        "backup_file": backup_file,
        "backup_success": True,
        "user_deleted": del_result.returncode == 0,
        "delete_stderr": del_result.stderr.strip() if del_result.returncode != 0 else None,
    }
    
import subprocess
import re


def _redact(text: str) -> str:
    """Basic redaction for anything that looks like a password/token in command output."""
    text = re.sub(r'(password|passwd|token|key)\s*[:=]\s*\S+', r'\1: [REDACTED]', text, flags=re.IGNORECASE)
    return text


# ---------------------------------------------------------------------------
# USER MANAGEMENT
# ---------------------------------------------------------------------------

@register_tool(
    tier="WRITE",
    schema={
        "name": "create_user",
        "description": "Create a new Linux user with a home directory and bash shell",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def create_user(username: str):
    result = subprocess.run(
        ["sudo", "useradd", "-m", "-s", "/bin/bash", username],
        capture_output=True, text=True
    )
    return {"success": result.returncode == 0, "stderr": result.stderr}


@register_tool(
    tier="CRITICAL",
    schema={
        "name": "delete_user",
        "description": "Delete a Linux user AND their home directory permanently",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def delete_user(username: str):
    result = subprocess.run(
        ["sudo", "userdel", "-r", username],
        capture_output=True, text=True
    )
    return {"success": result.returncode == 0, "stderr": result.stderr}


@register_tool(
    tier="READ",
    schema={
        "name": "get_last_login",
        "description": "Check the last login time of a specific user, or all users if none given",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string", "description": "leave empty for all users"}},
            "required": [],
        },
    },
)
def get_last_login(username: str = ""):
    cmd = ["lastlog", "-u", username] if username else ["lastlog"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return {"result": result.stdout.strip()}


@register_tool(
    tier="READ",
    schema={
        "name": "get_user_activity",
        "description": "Check login/session history and current activity for a user",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def get_user_activity(username: str):
    last_result = subprocess.run(["last", username], capture_output=True, text=True)
    who_result = subprocess.run(["who", "-u"], capture_output=True, text=True)
    return {"login_history": last_result.stdout.strip(), "current_sessions": who_result.stdout.strip()}


@register_tool(
    tier="WRITE",
    schema={
        "name": "setup_vnc",
        "description": "Set up VNC server access for a user on a specific display port",
        "parameters": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "display": {"type": "integer", "description": "VNC display number, e.g. 1 for :1"},
            },
            "required": ["username", "display"],
        },
    },
)
def setup_vnc(username: str, display: int):
    # Runs vncserver as the target user via sudo -u
    result = subprocess.run(
        ["sudo", "-u", username, "vncserver", f":{display}"],
        capture_output=True, text=True
    )
    return {"success": result.returncode == 0, "output": result.stdout.strip(), "stderr": result.stderr}


@register_tool(
    tier="WRITE",
    schema={
        "name": "grant_directory_access",
        "description": "Grant a user read/write/execute permission to a specific directory via ACL",
        "parameters": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["username", "path"],
        },
    },
)
def grant_directory_access(username: str, path: str):
    # Grant access to existing files/dirs
    result = subprocess.run(
        ["sudo", "setfacl", "-R", "-m", f"u:{username}:rwx", path],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        return {"success": False, "stderr": result.stderr}

    # Also set default ACL so NEW files created later inherit the same permission
    default_result = subprocess.run(
        ["sudo", "setfacl", "-R", "-d", "-m", f"u:{username}:rwx", path],
        capture_output=True, text=True
    )
    return {
        "success": default_result.returncode == 0,
        "stderr": default_result.stderr,
        "note": "Applied both current and default ACL — new files created later will inherit access too.",
    }


# ---------------------------------------------------------------------------
# PROCESS MANAGEMENT
# ---------------------------------------------------------------------------

@register_tool(
    tier="READ",
    schema={
        "name": "get_process_status",
        "description": "View process status for a specific user",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def get_process_status(username: str):
    result = subprocess.run(["ps", "-u", username, "-f"], capture_output=True, text=True)
    return {"result": _redact(result.stdout.strip())}


@register_tool(
    tier="READ",
    schema={
        "name": "get_resource_usage",
        "description": "Check aggregate CPU/memory usage by a user's processes",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def get_resource_usage(username: str):
    result = subprocess.run(
        ["ps", "-u", username, "-o", "pid,%cpu,%mem,cmd"],
        capture_output=True, text=True
    )
    return {"result": _redact(result.stdout.strip())}


@register_tool(
    tier="WRITE",
    schema={
        "name": "stop_process",
        "description": "Gracefully stop a process by PID (SIGTERM)",
        "parameters": {
            "type": "object",
            "properties": {"pid": {"type": "integer"}},
            "required": ["pid"],
        },
    },
)
def stop_process(pid: int):
    result = subprocess.run(["kill", "-15", str(pid)], capture_output=True, text=True)
    return {"success": result.returncode == 0, "stderr": result.stderr}


@register_tool(
    tier="WRITE",
    schema={
        "name": "restart_service",
        "description": "Restart a systemd-managed service",
        "parameters": {
            "type": "object",
            "properties": {"service_name": {"type": "string"}},
            "required": ["service_name"],
        },
    },
)
def restart_service(service_name: str):
    result = subprocess.run(
        ["sudo", "systemctl", "restart", service_name],
        capture_output=True, text=True
    )
    return {"success": result.returncode == 0, "stderr": result.stderr}


@register_tool(
    tier="CRITICAL",
    schema={
        "name": "force_kill_process",
        "description": "Force-kill a process by PID (SIGKILL) — cannot be caught or ignored by the process",
        "parameters": {
            "type": "object",
            "properties": {"pid": {"type": "integer"}},
            "required": ["pid"],
        },
    },
)
def force_kill_process(pid: int):
    result = subprocess.run(["kill", "-9", str(pid)], capture_output=True, text=True)
    return {"success": result.returncode == 0, "stderr": result.stderr}


@register_tool(
    tier="CRITICAL",
    schema={
        "name": "kill_all_user_processes",
        "description": "Kill ALL processes belonging to a specific user. Shows affected PIDs first.",
        "parameters": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
        },
    },
)
def kill_all_user_processes(username: str):
    # Show affected PIDs first, per safety rule 3 in your spec
    preview = subprocess.run(
        ["ps", "-u", username, "-o", "pid,cmd"],
        capture_output=True, text=True
    )
    result = subprocess.run(["pkill", "-u", username], capture_output=True, text=True)
    return {
        "affected_processes": preview.stdout.strip(),
        "success": result.returncode == 0,
        "stderr": result.stderr,
    }


@register_tool(
    tier="CRITICAL",
    schema={
        "name": "restrict_user_process_limit",
        "description": "Restrict the number of processes a user can run, via limits.conf",
        "parameters": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "max_processes": {"type": "integer"},
            },
            "required": ["username", "max_processes"],
        },
    },
)
def restrict_user_process_limit(username: str, max_processes: int):
    # Safety floor — prevents locking the user (or root, if misapplied) out of their own shell.
    # A bash login shell alone can spawn several processes; going lower risks an unusable account.
    MIN_SAFE_LIMIT = 20
    if max_processes < MIN_SAFE_LIMIT:
        return {
            "success": False,
            "error": f"Refused — {max_processes} is below the safe minimum of {MIN_SAFE_LIMIT}. "
                     f"This could lock the user out of their own shell.",
        }

    limits_file = "/etc/security/limits.conf"

    # Read current contents via sudo (works even if this process isn't root)
    read_result = subprocess.run(
        ["sudo", "cat", limits_file], capture_output=True, text=True
    )
    if read_result.returncode != 0:
        return {"success": False, "error": f"Could not read {limits_file}: {read_result.stderr}"}

    # Strip out any existing nproc lines for this exact user to avoid duplicates/conflicts
    existing_lines = read_result.stdout.splitlines()
    filtered_lines = [
        line for line in existing_lines
        if not (line.strip().startswith(username) and "nproc" in line)
    ]

    new_soft = f"{username} soft nproc {max_processes}"
    new_hard = f"{username} hard nproc {max_processes}"
    filtered_lines.extend([new_soft, new_hard])
    new_content = "\n".join(filtered_lines) + "\n"

    # Write back via sudo tee (no direct open() — avoids PermissionError, keeps consistency
    # with every other WRITE/CRITICAL tool in this file)
    write_result = subprocess.run(
        ["sudo", "tee", limits_file],
        input=new_content, capture_output=True, text=True
    )
    if write_result.returncode != 0:
        return {"success": False, "error": f"Failed to write {limits_file}: {write_result.stderr}"}

    return {
        "success": True,
        "added": [new_soft, new_hard],
        "note": "Existing nproc entries for this user were replaced, not duplicated.",
    }

# ---------------------------------------------------------------------------
# Example usage
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("Sysadmin agent — type a task, or 'quit' to exit.\n")
    while True:
        task = input("Task: ").strip()
        if task.lower() in ("quit", "exit"):
            break
        if not task:
            continue
        convo = [
    {"role": "system", "content": (
        "You are a sysadmin assistant. Always respond by calling the appropriate "
        "tool function to get real data — never guess or answer from memory.\n\n"

        "SCOPE RULES:\n"
        "- Call ONLY the tool(s) directly needed to answer the user's specific "
        "request, then stop and report the result.\n"
        "- Do NOT chain into unrelated checks or actions the user did not ask for.\n"
        "- NEVER stop, kill, or restart a process unless the user explicitly asked "
        "to stop/kill/restart something.\n\n"

        "TOOL USE RULES:\n"
        "- You only have access to the tools explicitly provided to you in this "
        "conversation. Never attempt to call any tool not in that list.\n"
        "- Never guess, modify, 'correct', or auto-complete file paths or usernames "
        "the user gives you — use them exactly as provided.\n"
        "- Once a tool result is returned, do not call the same tool again for "
        "the same question unless the first result was an error.\n\n"

        "RESPONSE RULES:\n"
        "- The tool's output is already displayed to the user in a formatted "
        "table or panel before you respond — do NOT repeat, re-list, or "
        "re-format that raw data yourself.\n"
        "- Never write literal function-call syntax like '<function=...>' in "
        "your text response — that is not how tools work and will not execute "
        "anything.\n"
        "- Respond with ONLY a short 1-3 sentence takeaway: flag anything "
        "concerning (e.g. usage above 85%), otherwise confirm things look healthy.\n"
        "- Ignore snap package mounts (snapfuse filesystems) entirely — they "
        "always show 100% by design and are never worth mentioning.\n"
        "- Only ever mention these three mounts when discussing disk usage: "
        "'/', '/mnt/c', '/mnt/d'. Never mention any other filesystem or path.\n"
        "- If a tool result contains an 'error' key, you MUST report that it "
        "failed — never claim success. If it has 'cancelled': true, report "
        "that the action was cancelled. Never invent numbers, filenames, or "
        "outcomes that are not literally present in the tool's JSON response."
    )},
    {"role": "user", "content": task},
]
        print_task(task)
        print_router("sysadmin")
        try:
            result = run_agent_turn(convo)
            print_final_answer(result)
        except Exception as e:
            print_fatal_error(str(e))