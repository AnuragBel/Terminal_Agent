"""
output.py — unified CLI output formatting for tagent.

Drop this file next to sysadmin_tools_integration.py and import from it.
Keeps every task/tool/result/error looking consistent, regardless of
which tool ran or what shape its raw output is.
"""

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text

console = Console()


# ---------------------------------------------------------------------------
# Task lifecycle
# ---------------------------------------------------------------------------

def print_task(task: str):
    console.print(f"\n[bold cyan]▶ TASK[/bold cyan]  {task}")


def print_router(agent_name: str):
    console.print(f"  [dim]router →[/dim] [bold]{agent_name}[/bold]")


def print_tool_call(tool_name: str, args: dict):
    arg_str = ", ".join(f"{k}={v!r}" for k, v in args.items()) if args else "no args"
    console.print(f"  [yellow]⚙ running[/yellow] [bold]{tool_name}[/bold]  [dim]({arg_str})[/dim]")


# ---------------------------------------------------------------------------
# Confirmation prompts (WRITE / CRITICAL tiers)
# ---------------------------------------------------------------------------

def print_write_confirmation(tool_name: str, args: dict):
    arg_str = ", ".join(f"{k}={v!r}" for k, v in args.items())
    console.print(Panel(
        f"[bold]{tool_name}[/bold]\n{arg_str}",
        title="[bold yellow]⚠ CONFIRM ACTION[/bold yellow]",
        border_style="yellow",
    ))


def print_critical_confirmation(tool_name: str, args: dict):
    arg_str = ", ".join(f"{k}={v!r}" for k, v in args.items())
    console.print(Panel(
        f"[bold]{tool_name}[/bold]\n{arg_str}\n\n[bold red]This action cannot be undone.[/bold red]",
        title="[bold red]⛔ CRITICAL ACTION[/bold red]",
        border_style="red",
    ))


# ---------------------------------------------------------------------------
# Result rendering — generic + specialized per tool
# ---------------------------------------------------------------------------

def print_tool_result(tool_name: str, result: dict):
    """Routes to a specialized renderer if one exists, else falls back to generic."""
    if isinstance(result, dict) and result.get("error"):
        print_result_error(result["error"])
        return
    if isinstance(result, dict) and result.get("cancelled"):
        print_result_cancelled(result.get("reason", "cancelled"))
        return

    renderer = _RENDERERS.get(tool_name, _render_generic)
    renderer(result)


def _render_generic(result: dict):
    """Fallback: pretty-print key/value pairs instead of raw JSON."""
    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_column(style="dim")
    table.add_column()
    _flatten_into_table(table, result)
    console.print(Panel(table, title="[bold green]✓ RESULT[/bold green]", border_style="green"))


def _flatten_into_table(table, obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                _flatten_into_table(table, v, prefix=f"{prefix}{k}.")
            else:
                table.add_row(f"{prefix}{k}", str(v))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _flatten_into_table(table, item, prefix=f"{prefix}[{i}].")
    else:
        table.add_row(prefix.rstrip("."), str(obj))


def _render_storage(result: dict):
    """Parses `df -h` output into a clean table, filtering noise (snap/none mounts)."""
    raw = result.get("result", "")
    lines = raw.strip().split("\n")
    if len(lines) < 2:
        _render_generic(result)
        return

    table = Table(title="Disk Usage", show_lines=False)
    for col in ["Filesystem", "Size", "Used", "Avail", "Use%", "Mounted on"]:
        table.add_column(col)

    skip_prefixes = ("none", "snapfuse", "rootfs", "tmpfs", "drivers")
    for line in lines[1:]:
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        fs, size, used, avail, use_pct, mount = parts
        if fs in skip_prefixes:
            continue
        pct = int(use_pct.rstrip("%")) if use_pct.rstrip("%").isdigit() else 0
        pct_style = "red" if pct >= 90 else "yellow" if pct >= 75 else "green"
        table.add_row(fs, size, used, avail, f"[{pct_style}]{use_pct}[/{pct_style}]", mount)

    console.print(Panel(table, title="[bold green]✓ RESULT[/bold green]", border_style="green"))


def _render_health(result: dict):
    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_column(style="bold dim")
    table.add_column()
    table.add_row("Uptime", result.get("uptime", "n/a"))
    table.add_row("Memory", result.get("memory", "n/a"))
    table.add_row("Disk (/)", result.get("disk_root", "n/a"))
    console.print(Panel(table, title="[bold green]✓ HEALTH[/bold green]", border_style="green"))


def _render_onboard(result: dict):
    created = result.get("created", [])
    failed = result.get("failed", [])
    lines = []
    if created:
        lines.append(f"[green]Created ({len(created)}):[/green] {', '.join(created)}")
    if failed:
        lines.append(f"[red]Failed ({len(failed)}):[/red]")
        for f in failed:
            lines.append(f"  • {f['username']}: {f['error']}")
    console.print(Panel("\n".join(lines) or "No users processed", title="[bold green]✓ ONBOARDING[/bold green]", border_style="green"))


def _render_deboard(result: dict):
    lines = [
        f"Backup file: {result.get('backup_file', 'n/a')}",
        f"User deleted: {'yes' if result.get('user_deleted') else 'no'}",
    ]
    if result.get("delete_stderr"):
        lines.append(f"[red]Delete error: {result['delete_stderr']}[/red]")
    console.print(Panel("\n".join(lines), title="[bold green]✓ DEBOARDED[/bold green]", border_style="green"))


_RENDERERS = {
    "get_storage_utilization": _render_storage,
    "get_health_stats": _render_health,
    "onboard_users_from_csv": _render_onboard,
    "deboard_user": _render_deboard,
}


# ---------------------------------------------------------------------------
# Terminal states
# ---------------------------------------------------------------------------

def print_result_error(msg: str):
    console.print(Panel(f"[red]{msg}[/red]", title="[bold red]✗ FAILED[/bold red]", border_style="red"))


def print_result_cancelled(reason: str):
    console.print(Panel(f"[dim]{reason}[/dim]", title="[bold yellow]○ CANCELLED[/bold yellow]", border_style="yellow"))


def print_final_answer(text: str):
    console.print(f"\n[bold]💬 {text}[/bold]\n")


def print_fatal_error(msg: str):
    console.print(Panel(f"[bold red]{msg}[/bold red]", title="[bold red]✗ ERROR[/bold red]", border_style="red"))