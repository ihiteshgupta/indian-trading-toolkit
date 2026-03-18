"""Kite Connect token refresh — pure HTTP, no browser required.

Credentials (from env vars):
  KITE_API_KEY      — Kite Connect API key
  KITE_API_SECRET   — Kite Connect API secret
  KITE_USER_ID      — Zerodha client ID
  KITE_PASSWORD     — Zerodha login password
  KITE_TOTP_SECRET  — Base32 TOTP secret from 2FA setup

Token storage: ~/.kite-mcp/token.json  (same location used by all commands)

Public API:
  load_kite_auth()      -> (api_key, access_token)  — read token.json
  is_token_valid()      -> bool  — token younger than TOKEN_MAX_AGE_HOURS
  refresh_token()       -> str   — full HTTP login + write token.json
  ensure_valid_token()  -> str   — refresh only if stale
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import parse_qs, urlparse

import httpx
import pyotp

logger = logging.getLogger(__name__)

# Default token directory — shared with Playwright auth script and all commands
_DEFAULT_TOKEN_DIR = Path.home() / ".kite-mcp"

# Kite tokens expire at 6 AM IST; treat anything older than 20 h as stale
TOKEN_MAX_AGE_HOURS = 20


def _token_dir() -> Path:
    d = Path(os.environ.get("TOKEN_DIR", str(_DEFAULT_TOKEN_DIR)))
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def load_kite_auth(token_dir: Optional[Path] = None) -> Tuple[str, str]:
    """Return (api_key, access_token) from token.json / credentials.json.

    If files are missing but KITE_* env vars are set, auto-refreshes the token.
    Raises RuntimeError if neither files nor env vars are available.
    """
    d = token_dir or _token_dir()
    creds_path = d / "credentials.json"
    token_path = d / "token.json"
    if not creds_path.exists() or not token_path.exists():
        # Try auto-refresh from env vars
        api_key = os.environ.get("KITE_API_KEY", "")
        if api_key and os.environ.get("KITE_USER_ID", ""):
            logger.info("[kite_auth] Token files missing — auto-refreshing from env vars")
            access_token = refresh_token(token_dir=d)
            return api_key, access_token
        raise FileNotFoundError(
            f"Token files not found at {d} and KITE env vars not set"
        )
    creds = json.loads(creds_path.read_text())
    token = json.loads(token_path.read_text())
    return creds["api_key"], token["access_token"]


def is_token_valid(token_dir: Optional[Path] = None) -> bool:
    """Return True if token was refreshed after today's 6 AM IST (Kite daily expiry)."""
    d = token_dir or _token_dir()
    token_path = d / "token.json"
    if not token_path.exists():
        return False
    try:
        data = json.loads(token_path.read_text())
        refreshed_at_str = data.get("refreshed_at", "")
        if not refreshed_at_str:
            return False
        refreshed_at = datetime.fromisoformat(refreshed_at_str.rstrip("Z"))
        if refreshed_at.tzinfo is None:
            refreshed_at = refreshed_at.replace(tzinfo=timezone.utc)

        # Kite tokens expire at 6:00 AM IST daily — token must be refreshed
        # AFTER today's 6 AM IST to be valid.
        ist = timezone(timedelta(hours=5, minutes=30))
        now_ist = datetime.now(tz=ist)
        today_6am_ist = now_ist.replace(hour=6, minute=0, second=0, microsecond=0)
        # If it's before 6 AM, yesterday's token is still valid
        if now_ist.hour < 6:
            today_6am_ist -= timedelta(days=1)
        refreshed_at_ist = refreshed_at.astimezone(ist)
        return refreshed_at_ist > today_6am_ist
    except Exception as exc:
        logger.debug("[kite_auth] Could not parse token age: %s", exc)
        return False


def refresh_token(
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    user_id: Optional[str] = None,
    password: Optional[str] = None,
    totp_secret: Optional[str] = None,
    token_dir: Optional[Path] = None,
    redis_url: Optional[str] = None,
) -> str:
    """Perform a full Kite HTTP login and return the new access_token.

    All credential parameters fall back to env vars (KITE_API_KEY, etc.).
    Raises RuntimeError on any failure.
    """
    api_key = api_key or os.environ.get("KITE_API_KEY", "")
    api_secret = api_secret or os.environ.get("KITE_API_SECRET", "")
    user_id = user_id or os.environ.get("KITE_USER_ID", "")
    password = password or os.environ.get("KITE_PASSWORD", "")
    totp_secret = totp_secret or os.environ.get("KITE_TOTP_SECRET", "")
    redis_url = redis_url or os.environ.get("REDIS_URL", "")

    missing = [
        name for name, val in [
            ("KITE_API_KEY", api_key),
            ("KITE_API_SECRET", api_secret),
            ("KITE_USER_ID", user_id),
            ("KITE_PASSWORD", password),
            ("KITE_TOTP_SECRET", totp_secret),
        ]
        if not val
    ]
    if missing:
        raise RuntimeError(f"Missing required Kite credentials: {', '.join(missing)}")

    logger.info("[kite_auth] Starting token refresh for user %s", user_id)
    request_token = _direct_login(api_key, user_id, password, totp_secret)
    access_token = _exchange_token(api_key, api_secret, request_token)
    _write_token(token_dir or _token_dir(), api_key, api_secret, access_token)
    if redis_url:
        _cache_redis(redis_url, access_token)
    logger.info("[kite_auth] Token refresh complete")
    return access_token


def ensure_valid_token(token_dir: Optional[Path] = None) -> str:
    """Return access_token, auto-refreshing if stale.

    Uses env vars for credentials if needed.
    Raises RuntimeError if refresh fails and no valid token exists.
    """
    d = token_dir or _token_dir()
    if not is_token_valid(d):
        logger.info("[kite_auth] Token stale or missing — refreshing...")
        return refresh_token(token_dir=d)
    _, access_token = load_kite_auth(d)
    return access_token


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _direct_login(api_key: str, user_id: str, password: str, totp_secret: str) -> str:
    """Direct HTTP Kite login (no browser). Returns request_token.

    Flow:
      1. GET  /connect/login   -> seed session cookies
      2. POST /api/login       -> get request_id
      3. POST /api/twofa       -> 302 with request_token in Location header
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "X-Kite-Version": "3",
        "Referer": f"https://kite.zerodha.com/connect/login?v=3&api_key={api_key}",
    }

    with httpx.Client(
        base_url="https://kite.zerodha.com",
        headers=headers,
        follow_redirects=True,
        timeout=30,
    ) as client:
        # Step 1: seed session cookies
        client.get(f"/connect/login?v=3&api_key={api_key}")

        # Step 2: password login -> get request_id
        resp = client.post(
            "/api/login",
            data={"user_id": user_id, "password": password},
        )
        try:
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            raise RuntimeError(
                f"Login request failed: {exc}. Body: {resp.text[:300]}"
            ) from exc

        if payload.get("status") != "success":
            raise RuntimeError(f"Login failed: {payload.get('message', payload)}")

        request_id = payload["data"]["request_id"]
        logger.debug("[kite_auth] Received request_id, sending TOTP...")

        # Step 3: TOTP
        totp_code = pyotp.TOTP(totp_secret).now()
        resp2 = client.post(
            "/api/twofa",
            data={
                "user_id": user_id,
                "request_id": request_id,
                "twofa_value": totp_code,
                "twofa_type": "totp",
            },
            follow_redirects=False,
        )

        # Check for request_token in redirect Location header (old flow)
        location = resp2.headers.get("location", "")
        if location:
            parsed = urlparse(location)
            params = parse_qs(parsed.query)
            if "request_token" in params:
                return params["request_token"][0]

        # New flow: TOTP returns 200 success, session is authenticated.
        # Follow up with GET /connect/login to trigger OAuth redirect.
        if resp2.status_code == 200:
            try:
                twofa_payload = resp2.json()
            except Exception:
                twofa_payload = {}
            if twofa_payload.get("status") == "success":
                logger.debug("[kite_auth] 2FA success, fetching connect redirect...")
                resp3 = client.get(
                    f"/connect/login?v=3&api_key={api_key}",
                    follow_redirects=False,
                )
                # Walk redirects manually to find request_token
                max_hops = 10
                for _ in range(max_hops):
                    loc = resp3.headers.get("location", "")
                    if not loc:
                        break
                    parsed = urlparse(loc)
                    params = parse_qs(parsed.query)
                    if "request_token" in params:
                        return params["request_token"][0]
                    # Follow the redirect
                    if loc.startswith("http"):
                        resp3 = client.get(loc, follow_redirects=False)
                    else:
                        resp3 = client.get(loc, follow_redirects=False)

    raise RuntimeError(
        f"Could not extract request_token after TOTP "
        f"(status {resp2.status_code}). Body: {resp2.text[:200]}"
    )


def _exchange_token(api_key: str, api_secret: str, request_token: str) -> str:
    """Exchange request_token -> access_token via Kite session API."""
    checksum = hashlib.sha256(
        f"{api_key}{request_token}{api_secret}".encode()
    ).hexdigest()

    resp = httpx.post(
        "https://api.kite.trade/session/token",
        data={
            "api_key": api_key,
            "request_token": request_token,
            "checksum": checksum,
        },
        headers={"X-Kite-Version": "3"},
        timeout=20,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Token exchange failed: HTTP {resp.status_code} — {resp.text[:400]}"
        )
    payload = resp.json()
    if payload.get("status") != "success":
        raise RuntimeError(f"Token exchange error: {payload}")
    return payload["data"]["access_token"]


def _write_token(token_dir: Path, api_key: str, api_secret: str, access_token: str) -> None:
    """Write token.json atomically. Write credentials.json only if absent."""
    token_dir.mkdir(parents=True, exist_ok=True)

    creds_path = token_dir / "credentials.json"
    if not creds_path.exists():
        creds_path.write_text(
            json.dumps({"api_key": api_key, "api_secret": api_secret}, indent=2)
        )

    refreshed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    token_data = {"access_token": access_token, "refreshed_at": refreshed_at}
    tmp = token_dir / "token.json.tmp"
    tmp.write_text(json.dumps(token_data, indent=2))
    tmp.replace(token_dir / "token.json")
    logger.info("[kite_auth] token.json written (refreshed_at=%s)", refreshed_at)


def _cache_redis(redis_url: str, access_token: str) -> None:
    """Cache access_token in Redis with 24 h TTL (non-fatal)."""
    try:
        import redis as redis_lib  # noqa: PLC0415
        client = redis_lib.from_url(redis_url, decode_responses=True)
        client.set("kite:access_token", access_token, ex=86400)
        client.close()
        logger.info("[kite_auth] access_token cached in Redis (TTL 86400 s)")
    except Exception as exc:
        logger.warning("[kite_auth] Redis cache failed (non-fatal): %s", exc)
