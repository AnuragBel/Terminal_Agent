"""
Entry point for the `tagent` command.
Usage: tagent "set up docker"
"""

import os
import sys
import argparse
from dotenv import load_dotenv
from .agent import Agent
from .executor import run_command, classify

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
DIM = "\033[90m"
RESET = "\033[0m"


def main():
    load_dotenv()

    parser = argparse.ArgumentParser(prog="tagent", description="Plain-English terminal agent.")
    parser.add_argument("task", help="What you want done, in plain English.")
    parser.add_argument("--yes", action="store_true", help="Auto-approve CONFIRM-tier commands (use with care).")
    args = parser.parse_args()

    if not os.getenv("GROQ_API_KEY"):
        print(f"{RED}No GROQ_API_KEY found. Copy .env.example to .env and add your key.{RESET}")
        sys.exit(1)

    agent = Agent()
    task = args.task
    cwd = os.getcwd()  # tracked across the whole task

    print(f"{YELLOW}Task:{RESET} {task}\n")

    while agent.iterations_left() > 0:
        step = agent.next_step(task)

        if step.get("done"):
            print(f"{GREEN}✓ Done —{RESET} {step.get('reason', '')}")
            return

        command = step["command"]
        tier = classify(command)
        tier_color = {"BLOCKED": RED, "CONFIRM": YELLOW, "AUTO": DIM}[tier]

        print(f"{tier_color}[{tier}]{RESET} {command}")
        print(f"{DIM}  reason: {step.get('reason', '')}{RESET}")

        output, executed, cwd = run_command(command, cwd, auto_approve=args.yes)
        print(f"{output}\n")

        agent.record(command, output)

    print(f"{RED}Stopped: reached the {agent.iterations_left() + len(agent.history)}-step safety limit.{RESET}")


if __name__ == "__main__":
    main()