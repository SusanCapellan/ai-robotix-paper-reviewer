"""Ejecución aislada de código generado: subprocess + python -I + carpeta temporal + límites.

  * Carpeta de trabajo temporal con COPIA de solo lectura de los datos necesarios (nunca los originales).
  * Límite de tiempo (kill) y de memoria (vigilancia con psutil sobre el árbol de procesos).
  * Entorno mínimo: NO hereda variables (ni GEMINI_API_KEY).
  * Restricciones de escritura / lectura / red / procesos: ver sandbox_runner.py.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

import psutil

RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sandbox_runner.py")
MAX_OUT = 200_000


@dataclass
class SandboxResult:
    returncode: int | None
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool = False
    memory_killed: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.memory_killed


def _tree_rss(proc: psutil.Process) -> int:
    total = 0
    try:
        for p in [proc, *proc.children(recursive=True)]:
            try:
                total += p.memory_info().rss
            except psutil.Error:
                pass
    except psutil.Error:
        pass
    return total


def _kill_tree(proc: psutil.Process) -> None:
    try:
        for p in [*proc.children(recursive=True), proc]:
            try:
                p.kill()
            except psutil.Error:
                pass
    except psutil.Error:
        pass


def _rmtree(path: str) -> None:
    def onerr(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, onerror=onerr)


def run_python(
    code: str,
    files: dict[str, str],
    *,
    timeout_s: int,
    memory_mb: int,
    allowed_hosts: list[str] | None = None,
) -> SandboxResult:
    """files: {ruta_relativa_en_la_carpeta_de_trabajo: ruta_absoluta_origen}. Se copian como solo lectura."""
    work = tempfile.mkdtemp(prefix="review_sbx_")
    try:
        for rel, src in files.items():
            dst = os.path.join(work, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            os.chmod(dst, stat.S_IREAD)
        os.makedirs(os.path.join(work, "out"), exist_ok=True)
        script = os.path.join(work, "analysis.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(code)

        env = {
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PATH": os.environ.get("PATH", ""),
            "TEMP": os.path.join(work, "out"), "TMP": os.path.join(work, "out"), "TMPDIR": os.path.join(work, "out"),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8",
            "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2", "MPLBACKEND": "Agg",
        }
        cmd = [sys.executable, "-I", RUNNER, work, script, ",".join(allowed_hosts or [])]
        t0 = time.perf_counter()
        proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        ps = psutil.Process(proc.pid)
        timed_out = mem_killed = False
        out = err = b""
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if time.perf_counter() - t0 > timeout_s:
                    timed_out = True
                elif _tree_rss(ps) > memory_mb * 1024 * 1024:
                    mem_killed = True
                if timed_out or mem_killed:
                    _kill_tree(ps)
                    try:
                        out, err = proc.communicate(timeout=5)
                    except Exception:  # noqa: BLE001
                        out, err = b"", b""
                    break
        secs = time.perf_counter() - t0
        return SandboxResult(
            returncode=proc.returncode,
            stdout=out.decode("utf-8", "replace")[-MAX_OUT:],
            stderr=err.decode("utf-8", "replace")[-MAX_OUT:],
            seconds=secs, timed_out=timed_out, memory_killed=mem_killed,
        )
    finally:
        _rmtree(work)
