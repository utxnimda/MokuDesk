"""Environment probing for T3 Code CLI (t3.exe), Vite+ (vp), Node.js, local source checkout, and coding agents."""
from __future__ import annotations

from dataclasses import dataclass, asdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Sequence

VERSION_RE = re.compile(r"v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)")
NODE_VER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PROVIDER_PROBES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("claude", "Claude Code", ("claude",), "claude auth login"),
    ("codex", "Codex CLI", ("codex",), "codex login"),
    ("antigravity", "Antigravity (Google)", ("agy", "antigravity"), "在 T3 Settings → Providers 一键安装并 Google 登录"),
    ("cursor", "Cursor / Agent", ("cursor-agent", "agent"), "在 T3 Settings → Providers 登录"),
    ("opencode", "OpenCode", ("opencode",), "opencode auth login"),
    ("kiro", "Kiro CLI", ("kiro-cli",), "kiro-cli login"),
    ("pi", "Pi", ("pi",), "pi → /login"),
    ("muse", "Muse Code", ("muse",), "muse login"),
    ("fx", "fx", ("fx",), "fx login"),
    ("git", "Git（Worktree 与 Diff）", ("git",), "git --version"),
    ("gh", "GitHub CLI（一键 PR）", ("gh",), "gh auth login"),
)


@dataclass(frozen=True)
class NodeInfo:
    available: bool
    path: str
    version: str
    error: str | None = None


@dataclass(frozen=True)
class VpInfo:
    available: bool
    kind: str  # "vp" | "repo-vp" | "none"
    executable: str
    version: str
    display: str
    error: str | None = None


@dataclass(frozen=True)
class SourceRepoInfo:
    isRepo: bool
    repoRoot: str
    version: str
    enginesNode: str
    depsInstalled: bool
    serverBuilt: bool
    webBuilt: bool
    artifactsBuilt: bool
    hasDevRunner: bool
    gitBranch: str
    gitCommit: str
    gitDirty: bool
    gitOrigin: str


@dataclass(frozen=True)
class T3Entry:
    available: bool
    kind: str  # "executable" | "node-script" | "source-dev" | "none"
    source: str  # "managed-cli" | "local-bin" | "t3-runtime" | "path" | "custom-repo" | "custom-file" | "none"
    executable: str
    script: str
    version: str
    error: str | None = None


@dataclass(frozen=True)
class ProviderProbe:
    id: str
    label: str
    available: bool
    path: str
    hint: str


@dataclass(frozen=True)
class ProbeResult:
    t3: T3Entry
    node: NodeInfo
    vp: VpInfo
    sourceRepo: SourceRepoInfo | None
    providers: tuple[ProviderProbe, ...]
    managedCliDir: str
    managedCliInstalled: bool
    systemT3Home: str

    def to_dict(self) -> dict:
        return {
            "t3": asdict(self.t3),
            "node": asdict(self.node),
            "vp": asdict(self.vp),
            "sourceRepo": asdict(self.sourceRepo) if self.sourceRepo else None,
            "providers": [asdict(item) for item in self.providers],
            "managedCliDir": self.managedCliDir,
            "managedCliInstalled": self.managedCliInstalled,
            "systemT3Home": self.systemT3Home,
        }


def _run_short(args: Sequence[str], *, cwd: Path | None = None, timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(args),
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as error:
        return -1, "", str(error)


def _extract_version(text: str) -> str:
    match = VERSION_RE.search(text or "")
    return match.group(1) if match else ""


def _probe_binary_version(executable: str, script: str = "") -> str:
    cmd = [executable, script, "--version"] if script else [executable, "--version"]
    code, stdout, stderr = _run_short(cmd, timeout=4.0)
    if code == 0:
        return _extract_version(stdout) or _extract_version(stderr)
    return ""


def probe_node(custom_node_path: str = "") -> NodeInfo:
    candidate = custom_node_path.strip()
    if candidate:
        path = Path(candidate)
        if not path.is_absolute() or not path.is_file():
            return NodeInfo(False, candidate, "", "指定的 Node.js 路径不存在或不是文件。")
        resolved = str(path.resolve())
    else:
        found = shutil.which("node")
        if not found:
            return NodeInfo(False, "", "", "未检测到 Node.js（本地源码仓运行 bin.mjs 需要 Node.js >= 24.10）。")
        resolved = str(Path(found).resolve())

    code, stdout, stderr = _run_short([resolved, "-v"], timeout=4.0)
    if code != 0:
        return NodeInfo(False, resolved, "", f"无法查询 Node.js 版本：{stderr or '退出码非 0'}")
    match = NODE_VER_RE.search(stdout)
    version = f"{match.group(1)}.{match.group(2)}.{match.group(3)}" if match else stdout
    return NodeInfo(True, resolved, version, None)


def probe_vp(*, source_repo_root: Path | None = None) -> VpInfo:
    """Detect Vite+ (`vp`) CLI on PATH, standard user install folders, or inside a local checkout."""
    candidates: list[tuple[str, Path]] = []

    for name in ("vp.exe", "vp.cmd", "vp") if os.name == "nt" else ("vp",):
        found = shutil.which(name)
        if found:
            candidates.append(("vp", Path(found).resolve()))

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        roaming_app = os.environ.get("APPDATA", "")
        home = Path.home()
        for base in (
            Path(local_app) / "vite-plus" / "bin" if local_app else None,
            home / ".vite-plus" / "bin",
            Path(roaming_app) / "vite-plus" / "bin" if roaming_app else None,
        ):
            if base is not None:
                exe = base / "vp.exe"
                if exe.is_file():
                    candidates.append(("vp", exe.resolve()))

    if source_repo_root is not None and source_repo_root.is_dir():
        bin_dir = source_repo_root / "node_modules" / ".bin"
        for name in ("vp.cmd", "vp.exe", "vp") if os.name == "nt" else ("vp",):
            cand = bin_dir / name
            if cand.is_file():
                candidates.append(("repo-vp", cand.resolve()))

    seen: set[str] = set()
    for kind, path in candidates:
        key = str(path).lower() if os.name == "nt" else str(path)
        if key in seen or not path.is_file():
            continue
        seen.add(key)
        ver = _probe_binary_version(str(path))
        display = f"vp v{ver}" if ver else ("源码仓 vp" if kind == "repo-vp" else "vp")
        return VpInfo(True, kind, str(path), ver, display, None)

    return VpInfo(
        False,
        "none",
        "",
        "",
        "",
        "未检测到 Vite+ (vp)，请在终端运行 irm https://vite.plus/ps1 | iex 安装后点「重新检测」。",
    )


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def is_t3_source_repo(directory: Path) -> bool:
    """Strictly verify a directory is a T3 Code monorepo checkout before running workspace tasks."""
    if not directory.is_dir():
        return False
    required = (
        directory / "package.json",
        directory / "pnpm-workspace.yaml",
        directory / "apps" / "server" / "package.json",
        directory / "apps" / "web" / "package.json",
    )
    if not all(p.is_file() for p in required):
        return False
    server_pkg = _read_json(directory / "apps" / "server" / "package.json")
    web_pkg = _read_json(directory / "apps" / "web" / "package.json")
    return server_pkg.get("name") == "t3" and web_pkg.get("name") == "@t3tools/web"


def _sanitize_git_origin(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""
    if text.startswith("https://") or text.startswith("http://"):
        # Strip any embedded credentials if present
        without_scheme = text.split("://", 1)[1]
        if "@" in without_scheme.split("/", 1)[0]:
            without_scheme = without_scheme.split("@", 1)[1]
        return without_scheme.removesuffix(".git")
    return text.removesuffix(".git")


def inspect_source_repo(directory: Path) -> SourceRepoInfo | None:
    if not is_t3_source_repo(directory):
        return None
    root = directory.resolve()
    root_pkg = _read_json(root / "package.json")
    server_pkg = _read_json(root / "apps" / "server" / "package.json")
    version = server_pkg.get("version") if isinstance(server_pkg.get("version"), str) else ""
    engines = server_pkg.get("engines") if isinstance(server_pkg.get("engines"), dict) else root_pkg.get("engines")
    engines_node = engines.get("node", "") if isinstance(engines, dict) and isinstance(engines.get("node"), str) else ""

    deps_installed = (root / "node_modules" / ".pnpm").is_dir() or (root / "node_modules" / "vite-plus").is_dir()
    server_built = (root / "apps" / "server" / "dist" / "bin.mjs").is_file()
    web_built = (root / "apps" / "server" / "dist" / "client" / "index.html").is_file()
    artifacts_built = server_built and web_built
    has_dev_runner = (root / "scripts" / "dev-runner.ts").is_file()

    git_branch = ""
    git_commit = ""
    git_dirty = False
    git_origin = ""
    if (root / ".git").exists() and shutil.which("git"):
        rc_b, out_b, _ = _run_short(["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"], timeout=3.0)
        if rc_b == 0:
            git_branch = out_b
        rc_c, out_c, _ = _run_short(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], timeout=3.0)
        if rc_c == 0:
            git_commit = out_c
        rc_s, out_s, _ = _run_short(["git", "-C", str(root), "status", "--porcelain"], timeout=3.0)
        if rc_s == 0:
            git_dirty = bool(out_s.strip())
        rc_o, out_o, _ = _run_short(["git", "-C", str(root), "remote", "get-url", "origin"], timeout=3.0)
        if rc_o == 0:
            git_origin = _sanitize_git_origin(out_o)

    return SourceRepoInfo(
        isRepo=True,
        repoRoot=str(root),
        version=version,
        enginesNode=engines_node,
        depsInstalled=deps_installed,
        serverBuilt=server_built,
        webBuilt=web_built,
        artifactsBuilt=artifacts_built,
        hasDevRunner=has_dev_runner,
        gitBranch=git_branch,
        gitCommit=git_commit,
        gitDirty=git_dirty,
        gitOrigin=git_origin,
    )


def _resolve_cmd_shim_target(cmd_path: Path) -> Path | None:
    """Resolve official ~/.local/bin/t3.cmd shim pointing to .../t3.exe."""
    try:
        text = cmd_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    match = re.search(r'"([^"]+t3\.exe)"', text, re.IGNORECASE)
    if match:
        target = Path(match.group(1))
        if target.is_file():
            return target.resolve()
    return None


def _version_sort_key(name: str) -> tuple:
    nums = [int(part) for part in re.findall(r"\d+", name)]
    is_prerelease = 0 if "-" in name else 1
    return (tuple(nums), is_prerelease, name)


def resolve_managed_cli(data_dir: Path) -> T3Entry:
    """Locate self-contained t3.exe installed into <OPENDESK_MODULE_DATA_DIR>/runtime-cli."""
    cli_root = data_dir / "runtime-cli"
    current_meta = _read_json(cli_root / "current.json")
    current_ver = current_meta.get("version")
    if isinstance(current_ver, str) and current_ver:
        exe = cli_root / "versions" / current_ver / "t3.exe"
        marker = cli_root / "versions" / current_ver / ".install-complete"
        if exe.is_file() and marker.is_file():
            return T3Entry(True, "executable", "managed-cli", str(exe.resolve()), "", current_ver, None)

    versions_dir = cli_root / "versions"
    if versions_dir.is_dir():
        candidates: list[tuple[str, Path]] = []
        for child in versions_dir.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            exe = child / "t3.exe"
            marker = child / ".install-complete"
            if exe.is_file() and marker.is_file():
                candidates.append((child.name, exe.resolve()))
        if candidates:
            candidates.sort(key=lambda item: _version_sort_key(item[0]), reverse=True)
            ver, exe = candidates[0]
            return T3Entry(True, "executable", "managed-cli", str(exe), "", ver, None)

    return T3Entry(False, "none", "none", "", "", "", None)


def resolve_system_t3() -> T3Entry:
    """Detect an existing user-installed T3 Code CLI without modifying system files."""
    home = Path.home()

    local_bin = home / ".local" / "bin"
    for name in ("t3.exe", "t3.cmd"):
        cand = local_bin / name
        if not cand.is_file():
            continue
        if cand.suffix.lower() == ".cmd":
            target = _resolve_cmd_shim_target(cand)
            if target is not None:
                ver = _probe_binary_version(str(target)) or target.parent.name
                return T3Entry(True, "executable", "local-bin", str(target), "", ver, None)
        resolved = str(cand.resolve())
        ver = _probe_binary_version(resolved)
        return T3Entry(True, "executable", "local-bin", resolved, "", ver, None)

    runtime_versions = home / ".t3" / "runtime" / "versions"
    if runtime_versions.is_dir():
        found_versions: list[tuple[str, Path]] = []
        for child in runtime_versions.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            exe = child / "t3.exe"
            if exe.is_file():
                found_versions.append((child.name, exe.resolve()))
        if found_versions:
            found_versions.sort(key=lambda item: _version_sort_key(item[0]), reverse=True)
            ver, exe = found_versions[0]
            return T3Entry(True, "executable", "t3-runtime", str(exe), "", ver, None)

    for name in ("t3.exe", "t3.cmd", "t3") if os.name == "nt" else ("t3",):
        which = shutil.which(name)
        if not which:
            continue
        path = Path(which).resolve()
        if path.suffix.lower() == ".cmd":
            target = _resolve_cmd_shim_target(path)
            if target is not None:
                ver = _probe_binary_version(str(target)) or target.parent.name
                return T3Entry(True, "executable", "path", str(target), "", ver, None)
        ver = _probe_binary_version(str(path))
        return T3Entry(True, "executable", "path", str(path), "", ver, None)

    return T3Entry(
        False,
        "none",
        "none",
        "",
        "",
        "",
        "推荐使用本地源码仓（utxnimda/t3code）：将「程序来源」切为「本地源码仓 / 自定义入口」并填入克隆路径；或点击上方下载官方 t3.exe。",
    )


def _resolve_repo_server_bin(repo_dir: Path) -> tuple[str, str]:
    for rel in (
        "apps/server/dist/bin.mjs",
        "apps/server/dist/index.mjs",
        "apps/server/dist/bin.js",
    ):
        cand = (repo_dir / rel).resolve()
        if cand.is_file():
            server_pkg = _read_json(repo_dir / "apps" / "server" / "package.json")
            root_pkg = _read_json(repo_dir / "package.json")
            version = (
                server_pkg.get("version")
                if isinstance(server_pkg.get("version"), str)
                else (root_pkg.get("version") if isinstance(root_pkg.get("version"), str) else "")
            )
            return str(cand), version
    return "", ""


def resolve_custom_t3(
    custom_path: str,
    node_info: NodeInfo,
    vp_info: VpInfo | None = None,
    source_launch_mode: str = "built",
) -> tuple[T3Entry, SourceRepoInfo | None]:
    path = Path(custom_path)
    if not path.is_absolute() or not path.exists():
        return (T3Entry(False, "none", "custom-file", "", "", "", "指定的 T3 Code 路径不存在。"), None)

    if path.is_dir():
        repo_info = inspect_source_repo(path)
        if repo_info is not None and source_launch_mode == "dev":
            if vp_info is None or not vp_info.available:
                return (
                    T3Entry(
                        False,
                        "source-dev",
                        "custom-repo",
                        "",
                        repo_info.repoRoot,
                        repo_info.version,
                        (vp_info.error if vp_info else None) or "源码热开发模式需要安装 Vite+ (vp)。",
                    ),
                    repo_info,
                )
            if not repo_info.hasDevRunner:
                return (
                    T3Entry(
                        False,
                        "source-dev",
                        "custom-repo",
                        "",
                        repo_info.repoRoot,
                        repo_info.version,
                        "该源码仓缺少 scripts/dev-runner.ts，无法使用热开发模式。",
                    ),
                    repo_info,
                )
            if not repo_info.depsInstalled:
                return (
                    T3Entry(
                        False,
                        "source-dev",
                        "custom-repo",
                        "",
                        repo_info.repoRoot,
                        repo_info.version,
                        "源码仓尚未安装依赖，请先点击「1. 安装依赖 (vp install)」。",
                    ),
                    repo_info,
                )
            return (
                T3Entry(True, "source-dev", "custom-repo", vp_info.executable, repo_info.repoRoot, repo_info.version, None),
                repo_info,
            )

        if repo_info is not None:
            if not repo_info.depsInstalled:
                return (
                    T3Entry(
                        False,
                        "none",
                        "custom-repo",
                        "",
                        "",
                        repo_info.version,
                        "已识别 T3 Code 本地源码仓，但尚未安装依赖；请依次点击「1. 安装依赖 (vp install)」与「2. 构建产物」。",
                    ),
                    repo_info,
                )
            if not repo_info.artifactsBuilt:
                return (
                    T3Entry(
                        False,
                        "none",
                        "custom-repo",
                        "",
                        "",
                        repo_info.version,
                        "已识别 T3 Code 本地源码仓，但尚未完成产物构建（缺少 apps/server/dist/bin.mjs 或 dist/client/index.html）；请点击「2. 构建产物」或「构建并启动 / 重启」。",
                    ),
                    repo_info,
                )

        direct_exe = (path / "t3.exe").resolve()
        if direct_exe.is_file():
            ver = _probe_binary_version(str(direct_exe))
            return (T3Entry(True, "executable", "custom-file", str(direct_exe), "", ver, None), repo_info)

        script, version = _resolve_repo_server_bin(path)
        if script:
            if not node_info.available:
                return (
                    T3Entry(
                        False,
                        "node-script",
                        "custom-repo",
                        "",
                        script,
                        version,
                        node_info.error or "运行本地源码构建的 bin.mjs 需要 Node.js。",
                    ),
                    repo_info,
                )
            return (T3Entry(True, "node-script", "custom-repo", node_info.path, script, version, None), repo_info)

        return (
            T3Entry(
                False,
                "none",
                "custom-repo",
                "",
                "",
                "",
                "目录中未找到 t3.exe 或已构建的 apps/server/dist/bin.mjs；若为源码仓请先安装依赖并构建产物。",
            ),
            repo_info,
        )

    suffix = path.suffix.lower()
    if suffix in (".js", ".mjs", ".cjs"):
        if not node_info.available:
            return (
                T3Entry(
                    False,
                    "node-script",
                    "custom-file",
                    "",
                    str(path.resolve()),
                    "",
                    node_info.error or "运行 JS/MJS 入口需要 Node.js。",
                ),
                None,
            )
        pkg = _read_json(path.resolve().parent.parent / "package.json")
        version = pkg.get("version") if isinstance(pkg.get("version"), str) else ""
        return (T3Entry(True, "node-script", "custom-file", node_info.path, str(path.resolve()), version, None), None)

    if suffix == ".cmd":
        target = _resolve_cmd_shim_target(path)
        if target is not None:
            ver = _probe_binary_version(str(target))
            return (T3Entry(True, "executable", "custom-file", str(target), "", ver, None), None)
        return (T3Entry(True, "executable", "custom-file", str(path.resolve()), "", "", None), None)

    if suffix in (".exe", ""):
        resolved = str(path.resolve())
        ver = _probe_binary_version(resolved)
        return (T3Entry(True, "executable", "custom-file", resolved, "", ver, None), None)

    return (T3Entry(False, "none", "custom-file", "", "", "", f"不支持的 T3 Code 入口文件类型：{suffix}"), None)


def _common_cli_dirs() -> list[Path]:
    """Standard per-user CLI directories mirrored from T3 Code's shell.ts / vendorCliInstall.ts."""
    home = Path.home()
    local_app = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else None
    roaming_app = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else None
    dirs: list[Path] = [
        home / ".local" / "bin",
        home / ".bun" / "bin",
        home / "scoop" / "shims",
    ]
    if roaming_app is not None:
        dirs.append(roaming_app / "npm")
    if local_app is not None:
        dirs.extend([
            local_app / "pnpm",
            local_app / "Volta" / "bin",
            local_app / "Microsoft" / "WinGet" / "Links",
        ])
    return dirs


def _expand_in_dirs(dirs: Sequence[Path], bin_names: Sequence[str]) -> list[Path]:
    exts = (".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
    out: list[Path] = []
    for folder in dirs:
        for name in bin_names:
            for ext in exts:
                out.append(folder / f"{name}{ext}")
    return out


def _extra_provider_candidates(pid: str, bins: Sequence[str]) -> list[Path]:
    """Known per-user installation locations for vendor/desktop CLIs that may not be on system PATH."""
    home = Path.home()
    local_app = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else None
    prog_files = Path(os.environ["ProgramFiles"]) if os.environ.get("ProgramFiles") else None
    candidates: list[Path] = []

    if pid == "codex":
        # 1. Windows OpenAI Codex desktop app: %LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe
        if local_app is not None:
            codex_bin_root = local_app / "OpenAI" / "Codex" / "bin"
            if codex_bin_root.is_dir():
                nested: list[tuple[float, Path]] = []
                for child in codex_bin_root.iterdir():
                    if child.is_dir():
                        exe = child / "codex.exe"
                        if exe.is_file():
                            try:
                                mtime = exe.stat().st_mtime
                            except OSError:
                                mtime = 0.0
                            nested.append((mtime, exe))
                nested.sort(key=lambda item: item[0], reverse=True)
                candidates.extend(exe for _, exe in nested)
                candidates.append(codex_bin_root / "codex.exe")
            # 2. Official chatgpt.com/codex/install.ps1 install dir (T3 vendorCliInstall.ts)
            candidates.append(local_app / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe")
        candidates.append(home / ".codex" / "bin" / "codex.exe")
    elif pid == "claude":
        candidates.append(home / ".claude" / "local" / "claude.exe")
        if local_app is not None:
            candidates.append(local_app / "Programs" / "claude" / "claude.exe")
            winget_pkgs = local_app / "Microsoft" / "WinGet" / "Packages"
            if winget_pkgs.is_dir():
                for child in winget_pkgs.iterdir():
                    if child.is_dir() and child.name.lower().startswith("anthropic.claudecode"):
                        candidates.append(child / "claude.exe")
    elif pid == "antigravity":
        # Official antigravity.google/cli/install.ps1 dir (T3 vendorCliInstall.ts): %LOCALAPPDATA%\agy\bin\agy.exe
        if local_app is not None:
            candidates.append(local_app / "agy" / "bin" / "agy.exe")
    elif pid == "cursor":
        if local_app is not None:
            candidates.extend([
                local_app / "cursor-agent" / "cursor-agent.exe",
                local_app / "cursor-agent" / "cursor-agent.cmd",
                local_app / "cursor-agent" / "agent.exe",
                local_app / "cursor-agent" / "agent.cmd",
                local_app / "Programs" / "cursor" / "resources" / "app" / "bin" / "cursor-agent.cmd",
            ])
    elif pid == "opencode":
        candidates.append(home / ".opencode" / "bin" / "opencode.exe")
    elif pid == "kiro":
        if local_app is not None:
            candidates.append(local_app / "Programs" / "kiro-cli" / "kiro-cli.exe")
        candidates.append(home / ".kiro" / "bin" / "kiro-cli.exe")
    elif pid == "muse":
        candidates.append(home / ".muse" / "bin" / "muse.exe")
    elif pid == "fx":
        candidates.append(home / ".fx" / "bin" / "fx.exe")
    elif pid == "git":
        if prog_files is not None:
            candidates.append(prog_files / "Git" / "cmd" / "git.exe")
        if local_app is not None:
            candidates.append(local_app / "Programs" / "Git" / "cmd" / "git.exe")
    elif pid == "gh":
        if prog_files is not None:
            candidates.append(prog_files / "GitHub CLI" / "gh.exe")
        if local_app is not None:
            candidates.append(local_app / "Programs" / "GitHub CLI" / "gh.exe")

    # Generic fallback across standard per-user CLI bin folders (npm, pnpm, bun, scoop, ~/.local/bin, WinGet Links)
    candidates.extend(_expand_in_dirs(_common_cli_dirs(), bins))
    return candidates


def discover_provider_binary(pid: str, bins: Sequence[str]) -> tuple[str, bool]:
    """Return (resolved_path, from_extra_location). Never executes candidate binaries."""
    for bin_name in bins:
        loc = shutil.which(bin_name)
        if loc:
            return (str(Path(loc).resolve()), False)
    for cand in _extra_provider_candidates(pid, bins):
        try:
            if cand.is_file():
                return (str(cand.resolve()), True)
        except OSError:
            continue
    return ("", False)


def extra_provider_bin_dirs(providers: Sequence[ProviderProbe]) -> list[tuple[str, str]]:
    """Return [(provider_id, parent_dir)] for discovered providers not already resolvable on PATH."""
    extra: list[tuple[str, str]] = []
    seen: set[str] = set()
    spec_map = {pid: bins for pid, _label, bins, _hint in PROVIDER_PROBES}
    for item in providers:
        if not item.available or not item.path:
            continue
        bins = spec_map.get(item.id, ())
        if any(shutil.which(b) for b in bins):
            continue
        parent = str(Path(item.path).parent.resolve())
        key = os.path.normcase(os.path.normpath(parent))
        if key not in seen:
            seen.add(key)
            extra.append((item.id, parent))
    return extra


def probe_providers() -> tuple[ProviderProbe, ...]:
    """Read-only discovery of installed coding agents & git tools on PATH and standard desktop locations."""
    found: list[ProviderProbe] = []
    for pid, label, bins, hint in PROVIDER_PROBES:
        hit, _from_extra = discover_provider_binary(pid, bins)
        found.append(ProviderProbe(id=pid, label=label, available=bool(hit), path=hit, hint=hint))
    return tuple(found)


def probe_environment(
    data_dir: Path,
    *,
    t3_source: str = "auto",
    custom_t3_path: str = "",
    node_path: str = "",
    source_launch_mode: str = "built",
) -> ProbeResult:
    node_info = probe_node(node_path)
    repo_root_hint: Path | None = None
    if t3_source == "custom" and custom_t3_path:
        custom_path_obj = Path(custom_t3_path)
        if custom_path_obj.is_absolute() and custom_path_obj.is_dir() and is_t3_source_repo(custom_path_obj):
            repo_root_hint = custom_path_obj.resolve()
        elif custom_path_obj.is_absolute() and custom_path_obj.is_file():
            for parent in custom_path_obj.resolve().parents:
                if is_t3_source_repo(parent):
                    repo_root_hint = parent
                    break
    vp_info = probe_vp(source_repo_root=repo_root_hint)
    managed_dir = data_dir / "runtime-cli"
    managed_entry = resolve_managed_cli(data_dir)
    managed_installed = managed_entry.available
    source_repo: SourceRepoInfo | None = None

    if t3_source == "custom" and custom_t3_path:
        t3_entry, source_repo = resolve_custom_t3(
            custom_t3_path,
            node_info,
            vp_info=vp_info,
            source_launch_mode=source_launch_mode,
        )
    else:
        if managed_entry.available:
            t3_entry = managed_entry
        else:
            t3_entry = resolve_system_t3()

    return ProbeResult(
        t3=t3_entry,
        node=node_info,
        vp=vp_info,
        sourceRepo=source_repo,
        providers=probe_providers(),
        managedCliDir=str(managed_dir),
        managedCliInstalled=managed_installed,
        systemT3Home=str((Path.home() / ".t3").resolve()),
    )
