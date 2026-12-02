"""Isolated execution sandbox for agent file operations and command execution."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List


ALLOWED_COMMAND_PREFIXES = (
    "python -m unittest",
    "python3 -m unittest",
    "pytest",
    "ruff check",
    "git status",
    "git diff",
)


@dataclass
class SandboxCommandResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    mode: str


class SandboxWorkspace:
    """Per-run isolated workspace copy with path containment and command allowlist."""

    def __init__(
        self,
        workspace_dir: Path,
        mode: str = "subprocess",
        docker_image: str = "python:3.12-slim",
    ) -> None:
        self.workspace_dir = workspace_dir.resolve()
        self.mode = mode
        self.docker_image = docker_image

    @classmethod
    def provision_from_repo(
        cls,
        source_repo: Path,
        runs_root: Path,
        run_id: str,
        mode: str = "subprocess",
        docker_image: str = "python:3.12-slim",
    ) -> "SandboxWorkspace":
        dest = (runs_root / run_id / "workspace").resolve()
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_repo, dest)
        return cls(workspace_dir=dest, mode=mode, docker_image=docker_image)

    def _safe_path(self, rel_path: str) -> Path:
        candidate = (self.workspace_dir / rel_path).resolve()
        if candidate != self.workspace_dir and self.workspace_dir not in candidate.parents:
            raise PermissionError(f"Path traversal blocked outside sandbox: {rel_path}")
        return candidate

    def list_files(self) -> List[str]:
        files: List[str] = []
        for path in sorted(self.workspace_dir.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                files.append(str(path.relative_to(self.workspace_dir)))
        return files

    def read_file(self, rel_path: str) -> str:
        target = self._safe_path(rel_path)
        if not target.exists():
            raise FileNotFoundError(f"File not found in sandbox: {rel_path}")
        return target.read_text(encoding="utf-8")

    def write_file(self, rel_path: str, content: str) -> str:
        target = self._safe_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} bytes to {rel_path}"

    def search_code(self, keyword: str) -> List[str]:
        matches: List[str] = []
        needle = keyword.lower()
        for rel in self.list_files():
            content = self.read_file(rel)
            for idx, line in enumerate(content.splitlines(), start=1):
                if needle in line.lower():
                    matches.append(f"{rel}:{idx}: {line.strip()}")
        return matches[:30]

    def run_command(self, command: str, timeout_sec: int = 15) -> SandboxCommandResult:
        normalized = " ".join(command.strip().split())
        if not any(normalized.startswith(prefix) for prefix in ALLOWED_COMMAND_PREFIXES):
            return SandboxCommandResult(
                ok=False,
                returncode=126,
                stdout="",
                stderr=f"Command blocked by sandbox allowlist: {normalized}",
                mode=self.mode,
            )

        if self.mode == "docker":
            return self._run_in_docker(normalized, timeout_sec)
        return self._run_in_subprocess(normalized, timeout_sec)

    def _run_in_subprocess(self, command: str, timeout_sec: int) -> SandboxCommandResult:
        parts = command.split()
        if parts[0] == "python":
            parts[0] = "python3"
        clean_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        }
        try:
            proc = subprocess.run(
                parts,
                cwd=str(self.workspace_dir),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            return SandboxCommandResult(
                ok=proc.returncode == 0,
                returncode=proc.returncode,
                stdout=proc.stdout[-4000:],
                stderr=proc.stderr[-4000:],
                mode="subprocess",
            )
        except subprocess.TimeoutExpired:
            return SandboxCommandResult(
                ok=False,
                returncode=124,
                stdout="",
                stderr=f"Sandbox command timed out after {timeout_sec}s",
                mode="subprocess",
            )

    def _run_in_docker(self, command: str, timeout_sec: int) -> SandboxCommandResult:
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--memory=256m",
            "--cpus=0.5",
            "-v",
            f"{self.workspace_dir}:/workspace",
            "-w",
            "/workspace",
            self.docker_image,
            "sh",
            "-c",
            command,
        ]
        try:
            proc = subprocess.run(docker_cmd, capture_output=True, text=True, timeout=timeout_sec)
            return SandboxCommandResult(
                ok=proc.returncode == 0,
                returncode=proc.returncode,
                stdout=proc.stdout[-4000:],
                stderr=proc.stderr[-4000:],
                mode="docker",
            )
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            return SandboxCommandResult(
                ok=False,
                returncode=125,
                stdout="",
                stderr=f"Docker sandbox execution error: {exc}",
                mode="docker",
            )
