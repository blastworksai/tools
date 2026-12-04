#!/usr/bin/env python3
"""Outline of a plan that has no TERN-SESSION block, read from the plan's text. Blastworks.ai; MIT.

The outline is never checkpoint state: it carries source 'plan text' so a view can
say so. Stdlib only; with `beneath` it uses plan_source.open_beneath."""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat

OUTLINE_BYTES = 1024 * 1024
MAX_LINE = 240
MAX_START_HERE = 12
MAX_CHECKPOINTS = 30
MAX_PROGRESS = 5
SOURCE = 'plan text'

FENCE = re.compile(r'^\s{0,3}(```|~~~)')
HEADING = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
CHECKPOINT = re.compile(r'^(?:CP\s?\d+\b|Checkpoint\b)', re.IGNORECASE)
BULLET = re.compile(r'^[-*+]\s+(.*\S)\s*$')


def _clip(text: str) -> str:
    text = ''.join(c for c in text if c == '\t' or ord(c) >= 32).strip()
    return text[:MAX_LINE]


def _read_text(path: Path, limit_bytes: int, beneath: Path | None = None) -> str:
    if not path.is_absolute():
        raise ValueError('PLAN path must be absolute')
    if beneath is not None:
        import plan_source  # the shared openat walk; both modules ship together
        fd = plan_source.open_beneath(path, beneath)
    else:
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        fd = os.open(path, flags)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('PLAN must be a regular file')
        data = stream.read(limit_bytes + 1)
    if len(data) > limit_bytes:
        raise ValueError(f'PLAN exceeds the {limit_bytes}-byte outline limit')
    return data.decode('utf-8')


def outline(path: Path, *, limit_bytes: int = OUTLINE_BYTES, beneath: Path | None = None) -> dict:
    """Title, START HERE lines, checkpoint headings and the last Progress bullets.

    Headings inside fenced code blocks are ignored."""
    text = _read_text(Path(path), limit_bytes, beneath)
    title_feature = title_first = None
    start_here: list[str] = []
    checkpoints: list[str] = []
    progress: list[str] = []
    section = None
    fenced = False
    for raw in text.splitlines():
        if FENCE.match(raw):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = HEADING.match(raw)
        if heading:
            level, words = len(heading.group(1)), heading.group(2)
            if level == 1:
                if title_feature is None and words.startswith('Feature:'):
                    title_feature = _clip(words[len('Feature:'):])
                if title_first is None:
                    title_first = _clip(words)
            if level == 2:
                name = words.strip().casefold()
                section = 'start' if name == 'start here' else 'progress' if name == 'progress' else None
            if level in (2, 3) and CHECKPOINT.match(words) and len(checkpoints) < MAX_CHECKPOINTS:
                checkpoints.append(_clip(words))
            if level == 1:
                section = None
            continue
        if not raw.strip():
            continue
        if section == 'start' and len(start_here) < MAX_START_HERE:
            start_here.append(_clip(raw))
        elif section == 'progress':
            bullet = BULLET.match(raw)  # top-level bullets only; nested lines are details
            if bullet:
                progress.append(_clip(bullet.group(1)))
    return {'title': title_feature or title_first or '', 'start_here': start_here,
            'checkpoints': checkpoints, 'progress': progress[-MAX_PROGRESS:], 'source': SOURCE}
