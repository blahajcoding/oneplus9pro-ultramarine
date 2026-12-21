"""Subprocess execution helpers with live log streaming and cancellation."""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[float | None, str], None]


class CancelledError(RuntimeError):
    """Raised when an operation is cancelled by the user."""


class CommandError(RuntimeError):
    """Raised when an external command exits with a non-zero status."""

    def __init__(self, cmd: Sequence[str], returncode: int, output: str = "") -> None:
        self.cmd = list(cmd)
        self.returncode = returncode
        self.output = output
        joined = " ".join(self.cmd)
        msg = f"Command failed with exit code {returncode}: {joined}"
        if output.strip():
            tail = "\n".join(output.strip().splitlines()[-15:])
            msg = f"{msg}\n{tail}"
        super().__init__(msg)


class CancellationToken:
    """Thread-safe cooperative cancellation token."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise CancelledError("Operation cancelled by user")


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def combined(self) -> str:
        if self.stdout and self.stderr:
            return f"{self.stdout}\n{self.stderr}"
        return self.stdout or self.stderr


def _build_env(env: Mapping[str, str] | None) -> dict[str, str] | None:
    if env is None:
        return None
    merged = os.environ.copy()
    merged.update(env)
    return merged


def capture_command(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = 30.0,
    check: bool = False,
) -> CommandResult:
    """Run a short command and return its captured stdout/stderr."""
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=_build_env(env),
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    res = CommandResult(proc.returncode, proc.stdout, proc.stderr)
    if check and res.returncode != 0:
        raise CommandError(cmd, res.returncode, res.combined)
    return res


def run_command(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
    check: bool = True,
) -> CommandResult:
    """Run a command, streaming combined stdout/stderr line-by-line."""
    if cancel is not None:
        cancel.raise_if_cancelled()

    cmd_list = [str(c) for c in cmd]
    if log is not None:
        log(f"$ {' '.join(cmd_list)}")

    proc = subprocess.Popen(
        cmd_list,
        cwd=str(cwd) if cwd is not None else None,
        env=_build_env(env),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    lines: list[str] = []
    assert proc.stdout is not None

    def _watcher() -> None:
        if cancel is None:
            return
        while proc.poll() is None:
            if cancel.is_cancelled:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return
            threading.Event().wait(0.1)

    watcher = threading.Thread(target=_watcher, daemon=True)
    if cancel is not None:
        watcher.start()

    try:
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            lines.append(line)
            if log is not None:
                log(line)
            if cancel is not None and cancel.is_cancelled:
                break
        returncode = proc.wait()
    finally:
        proc.stdout.close()
        if cancel is not None:
            watcher.join(timeout=1.0)

    if cancel is not None and cancel.is_cancelled:
        raise CancelledError("Operation cancelled by user")

    output = "\n".join(lines)
    res = CommandResult(returncode, output, "")
    if check and returncode != 0:
        raise CommandError(cmd_list, returncode, output)
    return res
