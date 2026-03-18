"""Telegram Bot API notifications for trade alerts.

Fire-and-forget notifications — errors are logged, never propagated to callers.
Config via env vars: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.

Usage (async):
    from trading_toolkit.notifications.telegram import notify_trade_executed
    await notify_trade_executed("RELIANCE", "BUY", 10, 2500.0, "CNC")

Usage (sync):
    from trading_toolkit.notifications.telegram import notify_trade_executed_sync
    notify_trade_executed_sync("RELIANCE", "BUY", 10, 2500.0, "CNC")
"""
from __future__ import annotations

import logging
import os
from typing import List

import httpx

logger = logging.getLogger(__name__)

TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/sendMessage"


# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------

def _get_token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "")


def _get_chat_id() -> str:
    return os.environ.get("TELEGRAM_CHAT_ID", "")


def is_configured() -> bool:
    """Return True if both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set."""
    return bool(_get_token()) and bool(_get_chat_id())


# ---------------------------------------------------------------------------
# Core send function
# ---------------------------------------------------------------------------

async def send_alert(message: str, parse_mode: str = "HTML") -> bool:
    """Send a message via Telegram Bot API.

    Returns True on success, False on failure (never raises).
    """
    token = _get_token()
    chat_id = _get_chat_id()

    if not token or not chat_id:
        logger.debug("Telegram not configured — skipping alert")
        return False

    url = TELEGRAM_API_URL.format(token=token)
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": parse_mode,
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200 and resp.json().get("ok"):
                return True
            else:
                logger.warning(
                    "Telegram API error: status=%s body=%s",
                    resp.status_code, resp.text[:200],
                )
                return False
    except Exception:
        logger.warning("Telegram send failed", exc_info=True)
        return False


def send_alert_sync(message: str, parse_mode: str = "HTML") -> bool:
    """Synchronous wrapper around send_alert for use in sync callers."""
    token = _get_token()
    chat_id = _get_chat_id()

    if not token or not chat_id:
        logger.debug("Telegram not configured — skipping alert")
        return False

    url = TELEGRAM_API_URL.format(token=token)
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": parse_mode,
    }

    try:
        with httpx.Client(timeout=15) as client:
            resp = client.post(url, json=payload)
            if resp.status_code == 200 and resp.json().get("ok"):
                return True
            else:
                logger.warning(
                    "Telegram API error: status=%s body=%s",
                    resp.status_code, resp.text[:200],
                )
                return False
    except Exception:
        logger.warning("Telegram send failed", exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Convenience functions — async
# ---------------------------------------------------------------------------

async def notify_trade_executed(
    symbol: str, action: str, qty: int, price: float, order_type: str,
) -> bool:
    """Notify when a trade order is executed."""
    emoji = "\U0001f7e2" if action.upper() == "BUY" else "\U0001f534"
    msg = (
        f"{emoji} <b>{action.upper()}</b> {symbol} \u00d7 {qty} "
        f"@ \u20b9{price:,.2f} ({order_type})"
    )
    return await send_alert(msg)


async def notify_stop_loss_hit(
    symbol: str, entry_price: float, exit_price: float,
    pnl: float, pnl_pct: float,
) -> bool:
    """Notify when stop loss is triggered."""
    msg = (
        f"\U0001f534 <b>SL HIT</b> {symbol} "
        f"\u20b9{entry_price:,.2f}\u2192\u20b9{exit_price:,.2f} "
        f"({'+' if pnl >= 0 else ''}\u20b9{pnl:,.2f}, {pnl_pct:+.1f}%)"
    )
    return await send_alert(msg)


async def notify_target_hit(
    symbol: str, target_level: str, entry_price: float, exit_price: float,
    pnl: float, pnl_pct: float,
) -> bool:
    """Notify when a target level is hit."""
    msg = (
        f"\U0001f3af <b>{target_level} HIT</b> {symbol} "
        f"\u20b9{entry_price:,.2f}\u2192\u20b9{exit_price:,.2f} "
        f"({'+' if pnl >= 0 else ''}\u20b9{pnl:,.2f}, {pnl_pct:+.1f}%)"
    )
    return await send_alert(msg)


async def notify_scan_results(
    job_name: str, signals_count: int, top_picks: List[dict],
) -> bool:
    """Notify scan completion with top picks."""
    lines = [f"\U0001f4ca <b>{job_name}</b>: {signals_count} signal(s)"]
    for i, pick in enumerate(top_picks[:10], 1):
        symbol = pick.get("symbol", "?")
        score = pick.get("score", 0)
        lines.append(f"  {i}. <code>{symbol}</code> {score:.1f}")
    if not top_picks:
        lines.append("  No actionable picks")
    msg = "\n".join(lines)
    return await send_alert(msg)


async def notify_daily_summary(
    total_pnl: float, winners: int, losers: int, open_positions: int,
) -> bool:
    """Send end-of-day P&L summary."""
    pnl_emoji = "\U0001f4c8" if total_pnl >= 0 else "\U0001f4c9"
    msg = (
        f"{pnl_emoji} <b>EOD Summary</b>\n"
        f"P&L: {'+' if total_pnl >= 0 else ''}\u20b9{total_pnl:,.2f}\n"
        f"Winners: {winners} | Losers: {losers}\n"
        f"Open positions: {open_positions}"
    )
    return await send_alert(msg)


async def notify_error(context: str, error_msg: str) -> bool:
    """Notify about system errors."""
    msg = f"\u26a0\ufe0f <b>Error in {context}</b>: <code>{error_msg[:500]}</code>"
    return await send_alert(msg)


# ---------------------------------------------------------------------------
# Convenience functions — sync wrappers
# ---------------------------------------------------------------------------

def notify_trade_executed_sync(
    symbol: str, action: str, qty: int, price: float, order_type: str,
) -> bool:
    """Sync wrapper for notify_trade_executed."""
    emoji = "\U0001f7e2" if action.upper() == "BUY" else "\U0001f534"
    msg = (
        f"{emoji} <b>{action.upper()}</b> {symbol} \u00d7 {qty} "
        f"@ \u20b9{price:,.2f} ({order_type})"
    )
    return send_alert_sync(msg)


def notify_stop_loss_hit_sync(
    symbol: str, entry_price: float, exit_price: float,
    pnl: float, pnl_pct: float,
) -> bool:
    """Sync wrapper for notify_stop_loss_hit."""
    msg = (
        f"\U0001f534 <b>SL HIT</b> {symbol} "
        f"\u20b9{entry_price:,.2f}\u2192\u20b9{exit_price:,.2f} "
        f"({'+' if pnl >= 0 else ''}\u20b9{pnl:,.2f}, {pnl_pct:+.1f}%)"
    )
    return send_alert_sync(msg)


def notify_target_hit_sync(
    symbol: str, target_level: str, entry_price: float, exit_price: float,
    pnl: float, pnl_pct: float,
) -> bool:
    """Sync wrapper for notify_target_hit."""
    msg = (
        f"\U0001f3af <b>{target_level} HIT</b> {symbol} "
        f"\u20b9{entry_price:,.2f}\u2192\u20b9{exit_price:,.2f} "
        f"({'+' if pnl >= 0 else ''}\u20b9{pnl:,.2f}, {pnl_pct:+.1f}%)"
    )
    return send_alert_sync(msg)


def notify_scan_results_sync(
    job_name: str, signals_count: int, top_picks: List[dict],
) -> bool:
    """Sync wrapper for notify_scan_results."""
    lines = [f"\U0001f4ca <b>{job_name}</b>: {signals_count} signal(s)"]
    for i, pick in enumerate(top_picks[:10], 1):
        symbol = pick.get("symbol", "?")
        score = pick.get("score", 0)
        lines.append(f"  {i}. <code>{symbol}</code> {score:.1f}")
    if not top_picks:
        lines.append("  No actionable picks")
    msg = "\n".join(lines)
    return send_alert_sync(msg)


def notify_daily_summary_sync(
    total_pnl: float, winners: int, losers: int, open_positions: int,
) -> bool:
    """Sync wrapper for notify_daily_summary."""
    pnl_emoji = "\U0001f4c8" if total_pnl >= 0 else "\U0001f4c9"
    msg = (
        f"{pnl_emoji} <b>EOD Summary</b>\n"
        f"P&L: {'+' if total_pnl >= 0 else ''}\u20b9{total_pnl:,.2f}\n"
        f"Winners: {winners} | Losers: {losers}\n"
        f"Open positions: {open_positions}"
    )
    return send_alert_sync(msg)


def notify_error_sync(context: str, error_msg: str) -> bool:
    """Sync wrapper for notify_error."""
    msg = f"\u26a0\ufe0f <b>Error in {context}</b>: <code>{error_msg[:500]}</code>"
    return send_alert_sync(msg)
