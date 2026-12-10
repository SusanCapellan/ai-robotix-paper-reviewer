"""Comando único:  python review.py --input <carpeta> --output <carpeta> [--lang es|en]"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

from dotenv import find_dotenv, load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    load_dotenv(find_dotenv(usecwd=True))
    load_dotenv(os.path.join(HERE, ".env"))  # no pisa variables ya definidas en el entorno

    ap = argparse.ArgumentParser(description="Scientific paper reviewer with traceable, validated citations.")
    ap.add_argument("--input", required=True, help="Folder with one sub-folder per paper (or a single paper folder).")
    ap.add_argument("--output", default="output", help="Folder where dossiers are written (default: ./output).")
    ap.add_argument("--lang", choices=["en", "es"], default="en", help="Dossier language (default: en).")
    ap.add_argument("--cache-dir", default=os.path.join(HERE, "cache"), help="Disk cache for model responses.")
    ap.add_argument("--no-cache", action="store_true", help="Ignore and do not write the cache.")
    ap.add_argument("--rerun-degraded", action="store_true",
                    help="Ignore cached results produced by fallback models and re-ask the preferred model (only those parts are re-run).")
    ap.add_argument("--only", help="Only review papers whose folder name contains this text.")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    from reviewer.config import Settings
    from reviewer.pipeline import discover_papers, review_all

    os.makedirs(args.output, exist_ok=True)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=[logging.StreamHandler(), logging.FileHandler(os.path.join(args.output, "run.log"), encoding="utf-8")],
    )
    for noisy in ("httpx", "httpcore", "google_genai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if not os.environ.get("GEMINI_API_KEY"):
        print("ERROR: GEMINI_API_KEY is not defined. Put it in a .env file or in the environment.", file=sys.stderr)
        return 2

    papers = discover_papers(args.input)
    if args.only:
        papers = [p for p in papers if args.only.lower() in os.path.basename(p).lower()]
    if not papers:
        print(f"No paper folders found in {args.input}", file=sys.stderr)
        return 1

    st = Settings(cache_dir=args.cache_dir, use_cache=not args.no_cache, rerun_degraded=args.rerun_degraded)
    status = asyncio.run(review_all(papers, args.output, args.lang, st))
    print("\n=== Summary ===")
    for pid, s in status.items():
        print(f"{pid}: {s}")
    return 0 if all(s == "ok" for s in status.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
