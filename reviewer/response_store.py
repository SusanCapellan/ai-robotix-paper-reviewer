"""Caché en disco de respuestas del modelo (carpeta cache/). Clave = hash de TODO lo que influye en la respuesta."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile


class DiskCache:
    def __init__(self, directory: str, enabled: bool = True):
        self.dir = directory
        self.enabled = enabled
        if enabled:
            os.makedirs(directory, exist_ok=True)

    @staticmethod
    def make_key(**parts) -> str:
        blob = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _path(self, key: str) -> str:
        return os.path.join(self.dir, key[:2], key + ".json")

    def get(self, key: str) -> dict | None:
        if not self.enabled:
            return None
        try:
            with open(self._path(key), "r", encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def put(self, key: str, value: dict) -> None:
        if not self.enabled:
            return
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
        os.replace(tmp, path)   # escritura atómica (varias tareas en paralelo)
