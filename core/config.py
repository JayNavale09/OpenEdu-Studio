#!/usr/bin/env python3
"""Shared configuration loader for OpenEdu-Studio."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG: dict[str, Any] = {
    "storage_path": "./media_workspace",
    "brand": {
        "name": "OpenEdu",
        "creator": "Educator",
        "subtitle": "Open Education Initiative | Board Prep",
        "tagline": "Master conceptual clarity and elite exam strategy.",
    },
    "links": {
        "youtube": "https://youtube.com/@YourChannel",
        "telegram": "https://t.me/YourChannelInvite",
        "whatsapp": "https://whatsapp.com/channel/YourChannel",
    },
    "pdf": {
        "engine": "auto",
        "stamp_links": True,
        "stamp_mode": "overlay",
    },
    "corpus": {
        "db_path": "./corpus_index/openedu_corpus.db",
        "diagrams_dir": "./corpus_index/diagrams",
        "default_token_budget": 3500,
    },
    "simulator": {
        "default_time_sec": 45,
        "inline_diagrams": True,
    },
    "ffmpeg": {
        "threads": 4,
        "preset": "ultrafast",
        "crf": 26,
        "silence_noise_db": -32,
        "silence_min_duration": 0.6,
        "silence_pad_sec": 0.12,
        "shorts_resolution": "720x1280",
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def resolve_config_path(config_path: str | os.PathLike[str] | None = None) -> Path | None:
    if config_path is not None:
        candidate = Path(config_path)
        if candidate.exists():
            return candidate
        raise FileNotFoundError(f"Config file not found: {candidate}")

    env_path = os.environ.get("OPENEDU_CONFIG")
    if env_path:
        candidate = Path(env_path)
        if candidate.exists():
            return candidate

    for name in ("config.json", "config.json.example"):
        candidate = REPO_ROOT / name
        if candidate.exists():
            return candidate
    return None


def load_config(config_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    path = resolve_config_path(config_path)
    if path is None:
        return copy.deepcopy(DEFAULT_CONFIG)
    with path.open("r", encoding="utf-8") as fh:
        user_cfg = json.load(fh)
    return _deep_merge(DEFAULT_CONFIG, user_cfg)
