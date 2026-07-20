"""
scheduled_runner.py
Runs a fixed list of tasks unattended (via cron/systemd timer) and sends results
to Telegram. SAFETY RULE: only AUTO-tier commands execute unattended. Any command
that would normally require confirmation is SKIPPED and logged, never auto-approved.
This is intentionally stricter than interactive mode.

Usage:
  python3 scheduled_runner.py

Set these as environment variables (e.g. in ~/.env, already loaded by python-dotenv):
  GROQ_API_KEY
  TELEGRAM_BOT_TOKEN
  TELEGRAM_CHAT_ID
"""

import os
import requests
from dotenv import load_dotenv

from terminal_agent.agent import Agent
from terminal_agent.executor import run_command, classify

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Add/remove scheduled tasks here
SCHEDULED_TASKS = [
    "check disk space usage",
    "check for available system updates",
    # "summarize unread emails",   # enable once Gmail API is wired in
    # "check github notifications", # enable once GitHub API is wired in
]


def send_telegram(message: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[WARN] Telegram not configured, printing instead:\n", message)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": message}, timeout=10)
    except Exception as e:
        print(f"[ERROR] Telegram send failed: {e}")


def run_task_unattended(task: str) -> str:
    """Runs a single task, skipping any command that isn't AUTO-tier."""
    agent = Agent()
    cwd = os.path.expanduser("~")
    log = [f"Task: {task}"]

    for _ in range(agent.iterations_left() if hasattr(agent, "iterations_left") else 12):
        step = agent.next_step(task)
        if step.get("done"):
            log.append(f"Done: {step.get('reason', '')}")
            break

        command = step.get("command")
        if not command:
            break

        tier = classify(command)
        if tier != "AUTO":
            log.append(f"[SKIPPED - needs confirmation, unattended mode] {command}")
            log.append("Task requires manual approval — cannot complete unattended.")
            break

        output, executed, cwd = run_command(command, cwd, auto_approve=True)
        log.append(f"$ {command}\n{output[:500]}")
        agent.record(command, output)

    return "\n".join(log)


def main():
    summary_parts = []
    for task in SCHEDULED_TASKS:
        result = run_task_unattended(task)
        summary_parts.append(result)

    full_report = "\n\n---\n\n".join(summary_parts)
    send_telegram(f"🤖 Scheduled agent report:\n\n{full_report[:3500]}")
    print(full_report)


if __name__ == "__main__":
    main()
