"""Congela el código: guarda (o verifica con --check) el SHA-256 de cada archivo del sistema en CODE_SHA256.txt."""
import glob, hashlib, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = sorted(glob.glob(os.path.join(ROOT, "reviewer", "*.py")) + [os.path.join(ROOT, "review.py"), os.path.join(ROOT, "requirements.txt")])


def digest() -> dict[str, str]:
    return {os.path.relpath(f, ROOT).replace("\\", "/"): hashlib.sha256(open(f, "rb").read()).hexdigest() for f in FILES}


if __name__ == "__main__":
    path = os.path.join(ROOT, "CODE_SHA256.txt")
    cur = digest()
    if "--check" in sys.argv:
        saved = dict(line.split("  ", 1)[::-1] for line in open(path, encoding="utf-8").read().splitlines() if line.strip())
        diff = [k for k in set(cur) | set(saved) if cur.get(k) != saved.get(k)]
        print("CÓDIGO IGUAL AL CONGELADO" if not diff else f"CAMBIÓ: {sorted(diff)}")
        sys.exit(1 if diff else 0)
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(f"{h}  {k}" for k, h in cur.items()) + "\n")
    print(f"{len(cur)} archivos congelados en CODE_SHA256.txt")
