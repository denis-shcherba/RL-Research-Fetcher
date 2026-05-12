"""rl-paper-tracker: arXiv robotics paper digest emails.

Modules:
    fetch_researchers   OpenAlex → ranked author watchlist
    fetch_papers        arXiv cs.RO → recent papers, watchlist-ranked
    classify            Claude relevance filter
    send                SMTP digest sender
"""
from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    """Repository root. Override with REPO_ROOT env var (useful for testing
    or when the package is pip-installed and not under a checkout)."""
    env = os.environ.get("REPO_ROOT")
    if env:
        return Path(env).resolve()
    # this file → .../src/rl_paper_tracker/__init__.py
    return Path(__file__).resolve().parent.parent.parent


def data_dir() -> Path:
    d = repo_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_dir() -> Path:
    d = data_dir() / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_dir() -> Path:
    return repo_root() / "config"


__all__ = ["repo_root", "data_dir", "state_dir", "config_dir"]
