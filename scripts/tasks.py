#!/usr/bin/env python3
"""Cross-platform task runner for Incident-to-PR.

    uv run python scripts/tasks.py <task> [options] [-- extra arguments]

Tasks: bootstrap, test, lint, typecheck, sim, dev, probe, e2e, evidence, lab-up, lab-down, reset, smoke.
The PowerShell scripts keep working; this file is the entry point that also runs on Linux and macOS.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
PYTHON_VERSION = "3.11"
RUFF = "ruff==0.17.7"  # keep in step with .pre-commit-config.yaml
PRETTIER = "prettier@3.10.3"  # keep in step with .pre-commit-config.yaml
PRETTIER_FILES = "**/*.{ts,tsx,css,json,yml,yaml,mjs}"
# The only clusters this project creates and may change (docs/PLAN.md, rule 0.2.9).
PROJECT_CONTEXTS = ("kind-incident-to-pr", "kind-incident-to-pr-sandbox")
LAB_CLUSTER = "incident-to-pr"
BASE_TOOLS = ("uv", "git", "node", "npm")
LAB_TOOLS = ("docker", "kind", "kubectl", "helm")


class TaskError(RuntimeError):
    """A task cannot continue; the message is shown and the process exits non-zero."""


def use_project_tools() -> None:
    """Put the git-ignored .tools/bin first on PATH so pinned tools win for this process only."""
    tools = ROOT / ".tools" / "bin"
    if tools.is_dir():
        os.environ["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"


def run(command: list[str], cwd: Path = ROOT) -> None:
    """Run a command, echo it, and stop the task if it fails."""
    executable = shutil.which(command[0])
    if not executable:
        raise TaskError(f"Required command not found: {command[0]}")
    print(f"$ {' '.join(command)}", flush=True)
    result = subprocess.run([executable, *command[1:]], cwd=cwd, check=False)
    if result.returncode:
        raise TaskError(f"Command failed with exit code {result.returncode}: {' '.join(command)}")


def backend_python(*arguments: str, extra: tuple[str, ...] = ()) -> list[str]:
    """A uv command that runs Python with the locked backend and dev dependencies."""
    command = ["uv", "run", "--no-project", "--python", PYTHON_VERSION,
               "--with-requirements", str(BACKEND / "requirements-lock.txt"),
               "--with-requirements", str(BACKEND / "requirements-dev.txt")]
    for package in extra:
        command += ["--with", package]
    return [*command, "python", *arguments]


def assert_kube_context(context: str | None) -> str:
    """Refuse any Kubernetes context this project did not create. Returns the checked context."""
    if context is None:
        kubectl = shutil.which("kubectl")
        if not kubectl:
            raise TaskError("Required command not found: kubectl")
        result = subprocess.run([kubectl, "config", "current-context"], capture_output=True, text=True, check=False)
        context = result.stdout.strip()
    if context not in PROJECT_CONTEXTS:
        raise TaskError(f"Refusing to continue: Kubernetes context {context or '(none)'!r} is not one of "
                        f"{', '.join(PROJECT_CONTEXTS)}. This project only changes the kind clusters it creates.")
    return context


def bootstrap(options: argparse.Namespace) -> None:
    """Check tools, install locked dependencies, and create .env from the template if missing."""
    tools = BASE_TOOLS if options.no_lab else BASE_TOOLS + LAB_TOOLS
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        raise TaskError(f"Required command(s) not found: {', '.join(missing)}")
    run(backend_python("-c", "import fastapi, pytest; print('backend dependencies ready')"))
    run(["npm", "ci"], cwd=FRONTEND)
    env_file = ROOT / ".env"
    if not env_file.exists():
        shutil.copyfile(ROOT / ".env.example", env_file)
        print("Created .env from .env.example. Credentials are entered in the dashboard, not here.")


def test(options: argparse.Namespace) -> None:
    """Backend test suite against the in-process simulator."""
    run(backend_python("-m", "pytest", "-q", *options.extra), cwd=BACKEND)


def lint(options: argparse.Namespace) -> None:
    """ruff for Python, eslint for the dashboard, prettier for formatting."""
    run(["uv", "run", "--no-project", "--with", RUFF, "ruff", "check", "backend", "scripts", *options.extra])
    run(["npm", "run", "lint"], cwd=FRONTEND)
    run(["npx", "--yes", PRETTIER, "--check", PRETTIER_FILES])


def typecheck(options: argparse.Namespace) -> None:
    """mypy for backend/app, tsc for the dashboard."""
    run(backend_python("-m", "mypy", "app", *options.extra, extra=("mypy", "types-PyYAML")), cwd=BACKEND)
    run(["npm", "run", "typecheck"], cwd=FRONTEND)


def sim(options: argparse.Namespace) -> None:
    """Start the simulation lab (simulator, API, dashboard). Ctrl+C stops it."""
    run(backend_python(str(ROOT / "scripts" / "sim.py"), *options.extra))


def dev(options: argparse.Namespace) -> None:
    """Start the API and dashboard against the real kind lab (after port-forward). Ctrl+C stops it."""
    run(backend_python(str(ROOT / "scripts" / "dev.py"), *options.extra))


def e2e(options: argparse.Namespace) -> None:
    """Browser flow against a running simulation lab. Needs Playwright (see README, Tests)."""
    run(["node", str(FRONTEND / "e2e" / "smoke.mjs"), options.base, *options.extra])


def evidence(options: argparse.Namespace) -> None:
    """Run another task and save its raw output under docs/evidence/<milestone>/<name>.txt."""
    target = ROOT / "docs" / "evidence" / options.milestone / f"{options.name}.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    command = ["uv", "run", "python", str(Path(__file__).resolve()), *options.extra]
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    header = (f"# {options.name} | commit {commit} | {datetime.now(UTC).isoformat(timespec='seconds')} | "
              f"{platform.system()} {platform.release()}\n$ {' '.join(command)}\n")
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    target.write_text(f"{header}{result.stdout}{result.stderr}exit={result.returncode}\n", encoding="utf-8")
    print(f"Saved {target.relative_to(ROOT)} (exit {result.returncode})")
    if result.returncode:
        raise TaskError(f"The recorded task failed; see {target.relative_to(ROOT)}")


def lab_up(options: argparse.Namespace) -> None:
    """Create or reuse the lab cluster. Delegates to scripts/lab-up.ps1 until it is ported (D-108)."""
    context = options.context or f"kind-{LAB_CLUSTER}"
    assert_kube_context(context)
    pwsh = shutil.which("pwsh") or str(ROOT / ".tools" / "pwsh" / "pwsh.exe")
    if not Path(pwsh).exists():
        raise TaskError("lab-up still needs PowerShell 7 (pwsh): the Python port is tracked as D-108.")
    run([pwsh, "-NoLogo", "-NoProfile", "-File", str(ROOT / "scripts" / "lab-up.ps1")])


def lab_down(options: argparse.Namespace) -> None:
    """Delete the lab kind cluster, after checking the context belongs to this project."""
    context = assert_kube_context(options.context)
    run(["kind", "delete", "cluster", "--name", context.removeprefix("kind-")])


def reset(options: argparse.Namespace) -> None:
    """Restore the fork to its baseline tag, wait for Argo CD, and check health for two minutes."""
    assert_kube_context(options.context or f"kind-{LAB_CLUSTER}")
    run(backend_python(str(ROOT / "scripts" / "reset.py"), *options.extra))


def smoke(options: argparse.Namespace) -> None:
    """One real repair on the kind lab: inject, detect, analyse, approve, merge, verify."""
    assert_kube_context(options.context or f"kind-{LAB_CLUSTER}")
    run(backend_python(str(ROOT / "scripts" / "smoke.py"), *options.extra))


def probe(options: argparse.Namespace) -> None:
    """Record the model provider's reported limits in docs/provider-limits.md (three tiny requests)."""
    run(backend_python(str(ROOT / "scripts" / "probe_providers.py"), *options.extra))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    tasks = parser.add_subparsers(dest="task", required=True)

    def add(name: str, handler, *, context: bool = False) -> argparse.ArgumentParser:
        task = tasks.add_parser(name, help=handler.__doc__.split("\n")[0])
        task.set_defaults(handler=handler)
        if context:
            task.add_argument("--context", help="Kubernetes context to check (default: the current context)")
        return task

    add("bootstrap", bootstrap).add_argument("--no-lab", action="store_true",
                                               help="skip the Docker, kind, kubectl and Helm checks (used by CI)")
    for name, handler in (("test", test), ("lint", lint), ("typecheck", typecheck), ("sim", sim), ("dev", dev), ("probe", probe)):
        add(name, handler)
    add("e2e", e2e).add_argument("--base", default="http://127.0.0.1:3000", help="dashboard URL of the running lab")
    record = add("evidence", evidence)
    record.add_argument("milestone", help="for example M0")
    record.add_argument("name", help="file name without extension")
    for name, handler in (("lab-up", lab_up), ("lab-down", lab_down), ("reset", reset), ("smoke", smoke)):
        add(name, handler, context=True)

    # Added last, so a task's own positional arguments are read before the pass-through ones.
    for task in tasks.choices.values():
        task.add_argument("extra", nargs=argparse.REMAINDER, help="arguments after -- are passed through")

    options = parser.parse_args()
    options.extra = [argument for argument in options.extra if argument != "--"]
    use_project_tools()
    try:
        options.handler(options)
    except TaskError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
