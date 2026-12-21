"""Host OS detection, tool checks, and Distrobox Fedora 45 container helpers."""

from __future__ import annotations

import platform
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import DEFAULT_DISTROBOX_IMAGE, DEFAULT_DISTROBOX_NAME
from .runner import CancellationToken, LogCallback, capture_command, run_command

FEDORA_FAMILY_IDS = frozenset({"fedora", "ultramarine"})

REQUIRED_FLASH_TOOLS = (
    "adb",
    "fastboot",
    "img2simg",
    "mkbootimg",
    "unpack_bootimg",
    "zstd",
)

BUILD_TOOLS = (
    "distrobox",
    "podman",
    "docker",
    "dnf",
    "qemu-aarch64-static",
)

IMAGE_TOOLS = (
    "debugfs",
    "pkexec",
    "sudo",
    "mount",
)

OPTIONAL_TOOLS = (
    "payload-dumper-go",
    "python3",
)


@dataclass(frozen=True)
class OsReleaseInfo:
    id: str
    name: str
    version_id: str
    pretty_name: str
    id_like: tuple[str, ...] = ()

    @property
    def is_fedora_family(self) -> bool:
        if self.id.lower() in FEDORA_FAMILY_IDS:
            return True
        return any(item.lower() in FEDORA_FAMILY_IDS for item in self.id_like)


@dataclass(frozen=True)
class ToolStatus:
    name: str
    path: str | None
    category: str

    @property
    def available(self) -> bool:
        return self.path is not None


@dataclass(frozen=True)
class HostReport:
    os_info: OsReleaseInfo
    arch: str
    tools: dict[str, ToolStatus] = field(default_factory=dict)
    qemu_binfmt_registered: bool = False

    def has_tool(self, name: str) -> bool:
        status = self.tools.get(name)
        return status.available if status else False

    @property
    def missing_flash_tools(self) -> list[str]:
        return [t for t in REQUIRED_FLASH_TOOLS if not self.has_tool(t)]

    @property
    def has_container_runtime(self) -> bool:
        return self.has_tool("podman") or self.has_tool("docker")

    @property
    def needs_distrobox_for_build(self) -> bool:
        return not self.os_info.is_fedora_family

    @property
    def can_build_locally(self) -> bool:
        if self.os_info.is_fedora_family:
            if self.arch == "aarch64":
                return self.has_tool("dnf")
            return self.has_tool("podman")
        return self.has_tool("distrobox") and self.has_container_runtime

    @property
    def build_strategy_summary(self) -> str:
        if self.os_info.is_fedora_family:
            if self.arch == "aarch64":
                return f"Native {self.os_info.pretty_name} aarch64 build (dnf)"
            return f"Native {self.os_info.pretty_name} host using podman arm64 container"
        if self.can_build_locally:
            return (
                f"Non-Fedora host ({self.os_info.pretty_name}) — will spin up "
                f"Distrobox '{DEFAULT_DISTROBOX_NAME}' ({DEFAULT_DISTROBOX_IMAGE})"
            )
        return (
            f"Non-Fedora host ({self.os_info.pretty_name}) — install distrobox + "
            "podman (or docker) to build locally, or use Download mode"
        )


def parse_os_release(content: str) -> OsReleaseInfo:
    """Parse /etc/os-release key=value lines into OsReleaseInfo."""
    values: dict[str, str] = {}
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        values[key.strip()] = val

    os_id = values.get("ID", "linux").lower()
    name = values.get("NAME", os_id)
    version_id = values.get("VERSION_ID", "")
    pretty = values.get("PRETTY_NAME", f"{name} {version_id}".strip())
    id_like_raw = values.get("ID_LIKE", "")
    id_like = tuple(part.lower() for part in id_like_raw.split() if part.strip())
    return OsReleaseInfo(
        id=os_id,
        name=name,
        version_id=version_id,
        pretty_name=pretty,
        id_like=id_like,
    )


def read_os_release(path: Path | str = "/etc/os-release") -> OsReleaseInfo:
    p = Path(path)
    if not p.is_file():
        return OsReleaseInfo(id="unknown", name="Linux", version_id="", pretty_name="Linux")
    return parse_os_release(p.read_text(encoding="utf-8", errors="replace"))


def _check_qemu_binfmt() -> bool:
    binfmt_dir = Path("/proc/sys/fs/binfmt_misc")
    if not binfmt_dir.is_dir():
        return False
    for name in ("qemu-aarch64", "qemu-aarch64-static"):
        if (binfmt_dir / name).exists():
            return True
    return False


def detect_host(os_release_path: Path | str = "/etc/os-release") -> HostReport:
    """Inspect the local machine for OS family, architecture, and required tools."""
    os_info = read_os_release(os_release_path)
    arch = platform.machine()

    tools: dict[str, ToolStatus] = {}
    for category, names in (
        ("flash", REQUIRED_FLASH_TOOLS),
        ("build", BUILD_TOOLS),
        ("image", IMAGE_TOOLS),
        ("optional", OPTIONAL_TOOLS),
    ):
        for name in names:
            tools[name] = ToolStatus(name=name, path=shutil.which(name), category=category)

    return HostReport(
        os_info=os_info,
        arch=arch,
        tools=tools,
        qemu_binfmt_registered=(arch == "aarch64") or _check_qemu_binfmt(),
    )


def distrobox_container_exists(name: str = DEFAULT_DISTROBOX_NAME) -> bool:
    """Return True if a Distrobox container with the given name already exists."""
    if not shutil.which("distrobox"):
        return False
    res = capture_command(["distrobox", "list", "--no-color"], check=False)
    if res.returncode != 0:
        return False
    for line in res.stdout.splitlines():
        cols = [c.strip() for c in line.split("|")]
        if len(cols) >= 2 and cols[1] == name:
            return True
    return False


def ensure_distrobox_container(
    name: str = DEFAULT_DISTROBOX_NAME,
    image: str = DEFAULT_DISTROBOX_IMAGE,
    *,
    host: HostReport | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> None:
    """Ensure a Fedora 45 Distrobox container exists and has dnf5/e2fsprogs ready."""
    host = host or detect_host()
    if not host.has_tool("distrobox"):
        raise RuntimeError(
            "distrobox is not installed. Install distrobox (and podman/docker) "
            "or choose Download mode instead."
        )
    if not host.has_container_runtime:
        raise RuntimeError(
            "Neither podman nor docker was found. Install podman (recommended) or docker "
            "for Distrobox."
        )
    if host.arch != "aarch64" and not host.qemu_binfmt_registered:
        raise RuntimeError(
            "Host is not aarch64 and qemu-aarch64 binfmt_misc does not appear to be registered. "
            "Install qemu-user-static / binfmt-support before building locally."
        )

    if not distrobox_container_exists(name):
        if log:
            log(f"Creating Distrobox container '{name}' from {image}...")
        cmd = [
            "distrobox",
            "create",
            "--name",
            name,
            "--image",
            image,
            "--yes",
        ]
        if host.arch != "aarch64":
            cmd.extend(["--additional-flags", "--arch arm64"])
        run_command(cmd, log=log, cancel=cancel, check=True)
    elif log:
        log(f"Reusing existing Distrobox container '{name}'.")

    # Bootstrap minimal tools needed to execute scripts/build-rootfs.sh inside the container.
    run_in_distrobox(
        name,
        "command -v dnf >/dev/null && command -v mkfs.ext4 >/dev/null || "
        "sudo dnf -y install dnf5 rpm e2fsprogs util-linux",
        log=log,
        cancel=cancel,
    )


def run_in_distrobox(
    name: str,
    shell_command: str,
    *,
    cwd: Path | str | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> None:
    """Execute a shell command inside a named Distrobox container."""
    wrapped = shell_command
    if cwd is not None:
        wrapped = f"cd {shlex.quote(str(cwd))} && {shell_command}"
    run_command(
        ["distrobox", "enter", "--no-workdir", name, "--", "bash", "-lc", wrapped],
        log=log,
        cancel=cancel,
        check=True,
    )
