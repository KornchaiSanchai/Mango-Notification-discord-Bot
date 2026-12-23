#!/usr/bin/env python3
"""Verify the Canvas API token and find which CMU Mango base URL works.

Reads CANVAS_TOKEN (and optional CANVAS_BASE_URL) from .env, then calls
GET /api/v1/users/self/profile on each candidate base URL.

Usage:  python scripts/test_canvas_api.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import aiohttp
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
CANDIDATE_BASE_URLS = ["https://mango-cmu.instructure.com", "https://mango.cmu.ac.th"]
PROFILE_PATH = "/api/v1/users/self/profile"


def mask(token: str) -> str:
    return "****" if len(token) <= 8 else f"****{token[-4:]}"


async def check(session: aiohttp.ClientSession, base: str, token: str) -> tuple[bool, str]:
    url = base.rstrip("/") + PROFILE_PATH
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        # Redirects are NOT followed so the token is never sent to another host.
        async with session.get(url, headers=headers, allow_redirects=False) as resp:
            if resp.status == 200:
                data = await resp.json(content_type=None)
                name = data.get("name") or data.get("short_name") or "?"
                login = data.get("primary_email") or data.get("login_id") or "-"
                return True, f"OK - logged in as {name} ({login}), user id={data.get('id')}"
            if resp.status == 401:
                return False, "401 Unauthorized - token invalid/expired or not valid for this host"
            if 300 <= resp.status < 400:
                return False, f"{resp.status} redirect -> {resp.headers.get('Location')} (not followed)"
            body = (await resp.text())[:120].replace("\n", " ")
            return False, f"HTTP {resp.status}: {body}"
    except asyncio.TimeoutError:
        return False, "timeout"
    except aiohttp.ClientError as exc:
        return False, f"connection error: {type(exc).__name__}: {exc}"


async def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

    load_dotenv(ROOT / ".env")
    token = (os.getenv("CANVAS_TOKEN") or "").strip()
    if not token:
        print("ERROR: CANVAS_TOKEN is missing in .env")
        return 2
    configured = (os.getenv("CANVAS_BASE_URL") or "").strip().rstrip("/")
    bases = list(dict.fromkeys(b for b in [configured, *CANDIDATE_BASE_URLS] if b))

    print(f"CANVAS_TOKEN: {mask(token)}")
    print(f"CANVAS_BASE_URL (.env): {configured or '<not set>'}\n")

    working: list[str] = []
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for base in bases:
            ok, detail = await check(session, base, token)
            print(f"[{'PASS' if ok else 'FAIL'}] {base}\n       {detail}")
            if ok:
                working.append(base)

    print()
    if not working:
        print("No base URL worked. Check that CANVAS_TOKEN is correct and not expired.")
        return 1
    print(f"Working base URL(s): {', '.join(working)}")
    if configured not in working:
        print(f"-> Set CANVAS_BASE_URL={working[0]} in .env")
    else:
        print("-> Your CANVAS_BASE_URL is correct.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

