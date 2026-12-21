"""Release downloads, local/Distrobox rootfs builds, ext4 injection, and image assembly."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import DEFAULT_DISTROBOX_NAME, DEFAULT_REPO, find_repo_root
from .host import detect_host, ensure_distrobox_container, run_in_distrobox
from .runner import (
    CancellationToken,
    LogCallback,
    ProgressCallback,
    capture_command,
    run_command,
)

USER_AGENT = "op9-ultramarine-installer/0.1"
SENSOR_REGISTRY_REL = "usr/share/qcom/sm8350/OnePlus/lemonade/sensors/registry"


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size: int


@dataclass(frozen=True)
class ReleaseInfo:
    tag_name: str
    name: str
    html_url: str
    prerelease: bool
    assets: tuple[ReleaseAsset, ...]

    def find_asset(self, exact: str | None = None, prefix: str | None = None) -> ReleaseAsset | None:
        for asset in self.assets:
            if exact is not None and asset.name == exact:
                return asset
            if prefix is not None and asset.name.startswith(prefix):
                return asset
        return None


@dataclass(frozen=True)
class ReleaseArtifacts:
    tag_name: str
    kernel_image: Path
    initramfs_gz: Path
    root_img: Path | None = None
    modules_tar_zst: Path | None = None


def _http_get_json(url: str, timeout: float = 20.0) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_releases(repo: str = DEFAULT_REPO, limit: int = 10) -> list[ReleaseInfo]:
    """Query GitHub Releases for the repository."""
    url = f"https://api.github.com/repos/{repo}/releases?per_page={limit}"
    raw = _http_get_json(url)
    if not isinstance(raw, list):
        raise RuntimeError(f"Unexpected GitHub Releases response from {url}")

    releases: list[ReleaseInfo] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        assets = tuple(
            ReleaseAsset(
                name=str(a["name"]),
                download_url=str(a["browser_download_url"]),
                size=int(a.get("size", 0)),
            )
            for a in item.get("assets", [])
            if isinstance(a, dict) and "name" in a and "browser_download_url" in a
        )
        releases.append(
            ReleaseInfo(
                tag_name=str(item["tag_name"]),
                name=str(item.get("name") or item["tag_name"]),
                html_url=str(item.get("html_url", "")),
                prerelease=bool(item.get("prerelease", False)),
                assets=assets,
            )
        )
    return releases


def _download_file(
    url: str,
    dest: Path,
    *,
    log: LogCallback | None = None,
    progress: ProgressCallback | None = None,
    cancel: CancellationToken | None = None,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    if log:
        log(f"Downloading {dest.name} from {url}...")

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60.0) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        with tmp.open("wb") as out:
            while True:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if progress is not None:
                    frac = (downloaded / total) if total > 0 else None
                    progress(frac, f"Downloading {dest.name}")
    tmp.replace(dest)
    return dest


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse sha256sum output lines into {filename: hex_digest}."""
    sums: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 1)
        if len(parts) == 2:
            digest = parts[0].lower()
            fname = parts[1].lstrip("*").strip()
            sums[Path(fname).name] = digest
    return sums


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256sums(directory: Path, sums_file: Path, filenames: list[str], log: LogCallback | None = None) -> None:
    """Verify SHA-256 digests of downloaded files present in SHA256SUMS."""
    expected = parse_sha256sums(sums_file.read_text(encoding="utf-8", errors="replace"))
    for name in filenames:
        if name not in expected:
            continue
        target = directory / name
        if not target.is_file():
            continue
        actual = sha256_file(target)
        if actual != expected[name]:
            raise RuntimeError(
                f"SHA-256 mismatch for {name}: expected {expected[name]}, got {actual}"
            )
        if log:
            log(f"Verified SHA-256 for {name}")


def download_release_artifacts(
    dest_dir: Path | str,
    *,
    repo: str = DEFAULT_REPO,
    tag: str | None = None,
    include_rootfs: bool = True,
    include_modules: bool = False,
    log: LogCallback | None = None,
    progress: ProgressCallback | None = None,
    cancel: CancellationToken | None = None,
) -> ReleaseArtifacts:
    """Download kernel Image, initramfs.gz, and optionally root.img(.zst) / modules from GitHub Releases."""
    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)

    releases = fetch_releases(repo=repo)
    if not releases:
        raise RuntimeError(f"No releases found for {repo}")

    if tag:
        matches = [r for r in releases if r.tag_name == tag]
        if not matches:
            raise RuntimeError(f"Release tag '{tag}' not found in {repo}")
        release = matches[0]
    else:
        release = releases[0]

    if log:
        log(f"Selected release {release.tag_name} ({release.name})")

    image_asset = release.find_asset(exact="Image")
    initramfs_asset = release.find_asset(exact="initramfs.gz")
    if image_asset is None or initramfs_asset is None:
        raise RuntimeError(
            f"Release {release.tag_name} is missing Image or initramfs.gz assets"
        )

    downloaded_names: list[str] = []
    kernel_path = _download_file(
        image_asset.download_url, dest / "Image", log=log, progress=progress, cancel=cancel
    )
    downloaded_names.append("Image")

    initramfs_path = _download_file(
        initramfs_asset.download_url, dest / "initramfs.gz", log=log, progress=progress, cancel=cancel
    )
    downloaded_names.append("initramfs.gz")

    modules_path: Path | None = None
    if include_modules:
        mod_asset = release.find_asset(prefix="modules-")
        if mod_asset is not None:
            modules_path = _download_file(
                mod_asset.download_url,
                dest / mod_asset.name,
                log=log,
                progress=progress,
                cancel=cancel,
            )
            downloaded_names.append(mod_asset.name)

    root_img_path: Path | None = None
    root_zst_path: Path | None = None
    if include_rootfs:
        zst_asset = release.find_asset(exact="root.img.zst")
        raw_asset = release.find_asset(exact="root.img")
        if zst_asset is not None:
            root_zst_path = _download_file(
                zst_asset.download_url,
                dest / "root.img.zst",
                log=log,
                progress=progress,
                cancel=cancel,
            )
            downloaded_names.append("root.img.zst")
        elif raw_asset is not None:
            root_img_path = _download_file(
                raw_asset.download_url,
                dest / "root.img",
                log=log,
                progress=progress,
                cancel=cancel,
            )
            downloaded_names.append("root.img")
        else:
            raise RuntimeError(
                f"Release {release.tag_name} does not include root.img.zst or root.img. "
                "Switch to 'Build locally' mode to build the rootfs image."
            )

    sums_asset = release.find_asset(exact="SHA256SUMS")
    if sums_asset is not None:
        sums_path = _download_file(
            sums_asset.download_url, dest / "SHA256SUMS", log=log, progress=progress, cancel=cancel
        )
        verify_sha256sums(dest, sums_path, downloaded_names, log=log)

    if root_zst_path is not None:
        root_img_path = dest / "root.img"
        if log:
            log(f"Decompressing {root_zst_path.name} -> {root_img_path.name}...")
        if progress:
            progress(None, "Decompressing root.img.zst")
        run_command(
            ["zstd", "-d", "-f", str(root_zst_path), "-o", str(root_img_path)],
            log=log,
            cancel=cancel,
            check=True,
        )

    return ReleaseArtifacts(
        tag_name=release.tag_name,
        kernel_image=kernel_path,
        initramfs_gz=initramfs_path,
        root_img=root_img_path,
        modules_tar_zst=modules_path,
    )


def build_rootfs_locally(
    work_dir: Path | str,
    *,
    repo_root: Path | str | None = None,
    modules_dir: Path | str | None = None,
    rootfs_size: str = "8G",
    rootfs_img: Path | str | None = None,
    skip_rpms: bool = False,
    use_distrobox: str = "auto",
    distrobox_name: str = DEFAULT_DISTROBOX_NAME,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> Path:
    """Build root.img via scripts/build-rootfs.sh natively on Fedora or via Distrobox on non-Fedora."""
    repo = Path(repo_root).resolve() if repo_root else find_repo_root()
    work = Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out_img = Path(rootfs_img).resolve() if rootfs_img else (work / "root.img")

    host = detect_host()
    if use_distrobox not in ("auto", "always", "never"):
        raise ValueError(f"Invalid use_distrobox mode: {use_distrobox}")

    should_use_distrobox = (
        use_distrobox == "always"
        or (use_distrobox == "auto" and host.needs_distrobox_for_build)
    )

    env_vars: dict[str, str] = {
        "ROOTFS_SIZE": rootfs_size,
        "ROOTFS_IMG": str(out_img),
        "SKIP_RPMS": "1" if skip_rpms else "0",
    }
    if modules_dir is not None:
        env_vars["MODULES_DIR"] = str(Path(modules_dir).resolve())

    if should_use_distrobox:
        if log:
            log(
                f"Host is {host.os_info.pretty_name}; building Ultramarine 45 rootfs "
                f"inside Distrobox '{distrobox_name}'..."
            )
        ensure_distrobox_container(
            name=distrobox_name,
            host=host,
            log=log,
            cancel=cancel,
        )
        env_vars["CONTAINER"] = "0"
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in env_vars.items())
        cmd = f"sudo env {exports} ./scripts/build-rootfs.sh {shlex.quote(str(work))}"
        run_in_distrobox(distrobox_name, cmd, cwd=repo, log=log, cancel=cancel)
    else:
        if log:
            log(f"Running scripts/build-rootfs.sh directly on {host.os_info.pretty_name}...")
        run_command(
            [str(repo / "scripts" / "build-rootfs.sh"), str(work)],
            cwd=repo,
            env=env_vars,
            log=log,
            cancel=cancel,
            check=True,
        )

    if not out_img.is_file():
        raise RuntimeError(f"Rootfs build finished but output image not found at {out_img}")
    return out_img


def _lookup_uid_gid(passwd_text: str, group_text: str, user: str = "fastrpc") -> tuple[int | None, int | None]:
    uid: int | None = None
    gid: int | None = None
    for line in passwd_text.splitlines():
        parts = line.split(":")
        if len(parts) >= 4 and parts[0] == user:
            try:
                uid = int(parts[2])
                gid = int(parts[3])
            except ValueError:
                pass
            break
    for line in group_text.splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[0] == user:
            try:
                gid = int(parts[2])
            except ValueError:
                pass
            break
    return uid, gid


def _build_debugfs_script(
    stage_root: Path,
    fastrpc_uid: int | None,
    fastrpc_gid: int | None,
) -> str:
    """Generate a debugfs command script to mirror stage_root into an ext4 image."""
    lines: list[str] = []
    created_dirs: set[str] = set()

    def ensure_dir(rel_dir: Path) -> None:
        acc = Path("/")
        for part in rel_dir.parts:
            acc = acc / part
            s = str(acc)
            if s not in created_dirs:
                created_dirs.add(s)
                lines.append(f"mkdir {shlex.quote(s)}")

    for current, dirnames, filenames in os.walk(stage_root):
        dirnames.sort()
        filenames.sort()
        cur_path = Path(current)
        rel_dir = cur_path.relative_to(stage_root)
        if rel_dir != Path("."):
            ensure_dir(rel_dir)

        for fname in filenames:
            src = cur_path / fname
            rel_file = rel_dir / fname if rel_dir != Path(".") else Path(fname)
            dst = "/" + rel_file.as_posix()
            ensure_dir(rel_file.parent)
            lines.append(f"rm {shlex.quote(dst)}")
            if src.is_symlink():
                target = os.readlink(src)
                lines.append(f"symlink {shlex.quote(dst)} {shlex.quote(target)}")
            else:
                lines.append(f"write {shlex.quote(str(src))} {shlex.quote(dst)}")

    # Apply fastrpc ownership on sensor registry entries when fastrpc exists in rootfs.
    if fastrpc_uid is not None and fastrpc_gid is not None:
        sensor_stage = stage_root / SENSOR_REGISTRY_REL
        if sensor_stage.is_dir():
            rel_targets = [Path(SENSOR_REGISTRY_REL)]
            for current, dirnames, filenames in os.walk(sensor_stage):
                cur_path = Path(current)
                for name in sorted(dirnames) + sorted(filenames):
                    rel_targets.append((cur_path / name).relative_to(stage_root))
            for rel in rel_targets:
                target = "/" + rel.as_posix()
                lines.append(f"set_inode_field {shlex.quote(target)} uid {fastrpc_uid}")
                lines.append(f"set_inode_field {shlex.quote(target)} gid {fastrpc_gid}")

    return "\n".join(lines) + "\n"


def inject_tree_into_ext4(
    root_img: Path | str,
    stage_root: Path | str,
    *,
    method: str = "auto",
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> None:
    """Inject a staged firmware/sensor directory tree into an ext4 root.img."""
    img = Path(root_img).resolve()
    stage = Path(stage_root).resolve()
    if not img.is_file():
        raise FileNotFoundError(f"Rootfs image not found: {img}")
    if not stage.is_dir():
        raise FileNotFoundError(f"Staged tree not found: {stage}")

    if method not in ("auto", "debugfs", "mount"):
        raise ValueError(f"Unknown injection method: {method}")

    use_debugfs = False
    if method == "debugfs":
        use_debugfs = True
    elif method == "auto":
        if os.geteuid() != 0 and shutil.which("debugfs"):
            use_debugfs = True

    if use_debugfs:
        if not shutil.which("debugfs"):
            raise RuntimeError("debugfs is not installed")
        if log:
            log(f"Injecting firmware tree into {img.name} using debugfs (rootless)...")
        passwd_res = capture_command(["debugfs", "-R", "cat /etc/passwd", str(img)], check=False)
        group_res = capture_command(["debugfs", "-R", "cat /etc/group", str(img)], check=False)
        uid, gid = _lookup_uid_gid(passwd_res.stdout, group_res.stdout, "fastrpc")
        script_text = _build_debugfs_script(stage, uid, gid)

        with tempfile.NamedTemporaryFile("w", prefix="op9-debugfs-", suffix=".cmd", delete=False) as tf:
            tf.write(script_text)
            script_path = Path(tf.name)
        try:
            run_command(
                ["debugfs", "-w", "-f", str(script_path), str(img)],
                log=log,
                cancel=cancel,
                check=True,
            )
        finally:
            script_path.unlink(missing_ok=True)
        return

    # Loop-mount backend with guaranteed cleanup.
    if os.geteuid() == 0:
        elevate: list[str] = []
    elif shutil.which("pkexec"):
        elevate = ["pkexec"]
    elif shutil.which("sudo"):
        elevate = ["sudo"]
    else:
        raise RuntimeError(
            "Need either 'debugfs' (rootless) or root privileges ('pkexec'/'sudo') to inject firmware into root.img"
        )

    mnt = Path(tempfile.mkdtemp(prefix="op9-mnt-"))
    mounted = False
    try:
        if log:
            log(f"Loop-mounting {img.name} at {mnt}...")
        run_command([*elevate, "mount", "-o", "loop", str(img), str(mnt)], log=log, cancel=cancel, check=True)
        mounted = True

        run_command([*elevate, "cp", "-a", f"{stage}/.", f"{mnt}/"], log=log, cancel=cancel, check=True)

        sensor_mnt = mnt / SENSOR_REGISTRY_REL
        if sensor_mnt.is_dir():
            passwd_path = mnt / "etc" / "passwd"
            group_path = mnt / "etc" / "group"
            if passwd_path.is_file() and group_path.is_file():
                uid, gid = _lookup_uid_gid(
                    passwd_path.read_text(encoding="utf-8", errors="replace"),
                    group_path.read_text(encoding="utf-8", errors="replace"),
                    "fastrpc",
                )
                if uid is not None and gid is not None:
                    run_command(
                        [*elevate, "chown", "-R", f"{uid}:{gid}", str(sensor_mnt)],
                        log=log,
                        cancel=cancel,
                        check=True,
                    )
    finally:
        if mounted:
            capture_command([*elevate, "umount", str(mnt)], check=False)
        try:
            mnt.rmdir()
        except OSError:
            pass


def pack_boot_image(
    vendor_boot_img: Path | str,
    kernel_image: Path | str,
    initramfs_gz: Path | str,
    output_boot_img: Path | str,
    *,
    repo_root: Path | str | None = None,
    cmdline: str | None = None,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> Path:
    """Pack op9-boot.img using scripts/op9-boot-image.sh."""
    repo = Path(repo_root).resolve() if repo_root else find_repo_root()
    script = repo / "scripts" / "op9-boot-image.sh"
    out = Path(output_boot_img).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    env = {"CMDLINE": cmdline} if cmdline else None
    run_command(
        [
            str(script),
            str(Path(vendor_boot_img).resolve()),
            str(Path(kernel_image).resolve()),
            str(Path(initramfs_gz).resolve()),
            str(out),
        ],
        cwd=repo,
        env=env,
        log=log,
        cancel=cancel,
        check=True,
    )
    return out


def convert_to_sparse(
    root_img: Path | str,
    root_simg: Path | str,
    *,
    log: LogCallback | None = None,
    cancel: CancellationToken | None = None,
) -> Path:
    """Convert raw ext4 root.img into Android sparse root.simg via img2simg."""
    src = Path(root_img).resolve()
    dst = Path(root_simg).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    run_command(
        ["img2simg", str(src), str(dst)],
        log=log,
        cancel=cancel,
        check=True,
    )
    return dst
