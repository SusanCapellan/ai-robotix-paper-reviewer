"""Se ejecuta DENTRO del subprocess:  python -I sandbox_runner.py <workdir> <script> <hosts_permitidos>

Instala un hook de auditoría (sys.addaudithook; no se puede quitar) y luego ejecuta el script del modelo.
  * Escritura: solo dentro de <workdir>/out.
  * Lectura: solo <workdir>, el intérprete/librerías de Python y el directorio del sistema.
  * Procesos nuevos (subprocess, os.system, exec, spawn): bloqueados.
  * Red: bloqueada, salvo resolución DNS de hosts explícitamente permitidos.
Es defensa en profundidad contra errores del código generado, NO una frontera de seguridad contra código malicioso.
"""
import os
import runpy
import sys

WORK = os.path.normcase(os.path.realpath(sys.argv[1]))
SCRIPT = sys.argv[2]
HOSTS = {h for h in (sys.argv[3] if len(sys.argv) > 3 else "").split(",") if h}
OUT = os.path.join(WORK, "out")

_roots = [WORK, sys.prefix, sys.base_prefix, getattr(sys, "exec_prefix", sys.prefix)]
_roots += [os.environ.get(k, "") for k in ("SYSTEMROOT", "WINDIR")]
READ_OK = [os.path.normcase(os.path.realpath(r)) for r in _roots if r]
_NULLS = {os.devnull.lower(), "nul", "/dev/null"}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_BLOCKED_PROC = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile", "os.fork", "os.forkpty"}
_NET = {"socket.connect", "socket.bind", "socket.sendto", "socket.gethostbyname", "socket.gethostbyaddr"}
_PATH_WRITE = {"os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.chmod", "os.truncate", "os.symlink", "os.link",
               "os.utime", "os.chown", "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.copytree",
               "shutil.rmtree", "shutil.move", "shutil.make_archive", "shutil.unpack_archive"}


def _inside(path, roots):
    p = os.path.normcase(os.path.realpath(path))
    return any(p == r or p.startswith(r.rstrip("\\/") + os.sep) for r in roots)


def _hook(event, args):
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if path is None or isinstance(path, int):
            return
        sp = os.fsdecode(path)
        if sp.lower() in _NULLS:
            return
        write = bool(mode and any(c in str(mode) for c in "wax+")) or bool(flags and (flags & _WRITE_FLAGS))
        if write:
            if not _inside(sp, [OUT]):
                raise PermissionError(f"sandbox: writing outside ./out is not allowed: {sp}")
        elif not _inside(sp, READ_OK):
            raise PermissionError(f"sandbox: reading outside the work folder is not allowed: {sp}")
    elif event in _BLOCKED_PROC:
        raise PermissionError(f"sandbox: starting processes is not allowed ({event})")
    elif event in _PATH_WRITE:
        for a in args:
            if isinstance(a, (str, bytes, os.PathLike)) and not _inside(os.fsdecode(a), [OUT]):
                raise PermissionError(f"sandbox: {event} outside ./out is not allowed")
    elif event == "socket.getaddrinfo":
        host = args[0]
        host = host.decode() if isinstance(host, bytes) else str(host)
        if host not in HOSTS:
            raise PermissionError(f"sandbox: network access to {host} is not allowed")
    elif event in _NET:
        if not HOSTS:
            raise PermissionError("sandbox: network access is not allowed")


os.makedirs(OUT, exist_ok=True)
os.chdir(WORK)
sys.addaudithook(_hook)
runpy.run_path(SCRIPT, run_name="__main__")
