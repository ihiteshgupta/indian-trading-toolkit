"""Indian equity tax calculation engine.

Covers STCG/LTCG classification, FIFO lot consumption, tax computation
with exemption limits, STT, and tax-loss harvesting opportunity detection.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# ---------------------------------------------------------------------------
# Tax rates & thresholds (FY 2024-25 onwards)
# ---------------------------------------------------------------------------

STCG_RATE = 0.20  # 20% for holdings < 12 months
LTCG_RATE = 0.125  # 12.5% for holdings > 12 months
LTCG_EXEMPTION = 125000  # Rs 1.25 lakh annual exemption
GRANDFATHERING_DATE = date(2018, 1, 31)
STT_DELIVERY = 0.001  # 0.1% on sell side


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class TaxLot:
    """A single purchase lot for FIFO tracking."""

    buy_date: date
    buy_price: float
    quantity: int
    remaining_qty: int

    @property
    def is_ltcg(self) -> bool:
        """True if the lot qualifies as long-term (held >= 365 days)."""
        return (date.today() - self.buy_date).days >= 365

    @property
    def holding_type(self) -> str:
        return "LTCG" if self.is_ltcg else "STCG"

    @property
    def days_held(self) -> int:
        return (date.today() - self.buy_date).days


@dataclass
class TaxSummary:
    """Aggregated tax summary for a set of realized gains."""

    total_stcg: float
    total_ltcg: float
    stcg_tax: float
    ltcg_tax: float  # after exemption
    stt_paid: float
    total_tax: float
    ltcg_exemption_used: float = 0.0


# ---------------------------------------------------------------------------
# FIFO sell logic
# ---------------------------------------------------------------------------


def calculate_fifo_sell(
    lots: list[TaxLot], sell_qty: int, sell_price: float
) -> list[dict]:
    """Consume lots in FIFO order and return per-lot breakdown.

    Each returned dict contains:
        lot_index, quantity_consumed, buy_price, sell_price,
        cost, proceeds, pnl, holding_type, days_held, stt
    """
    results: list[dict] = []
    remaining = sell_qty

    for i, lot in enumerate(lots):
        if remaining <= 0:
            break
        if lot.remaining_qty <= 0:
            continue

        consumed = min(lot.remaining_qty, remaining)
        lot.remaining_qty -= consumed
        remaining -= consumed

        cost = consumed * lot.buy_price
        proceeds = consumed * sell_price
        pnl = proceeds - cost
        stt = round(proceeds * STT_DELIVERY, 2)

        results.append(
            {
                "lot_index": i,
                "quantity_consumed": consumed,
                "buy_price": lot.buy_price,
                "sell_price": sell_price,
                "buy_date": lot.buy_date.isoformat(),
                "cost": round(cost, 2),
                "proceeds": round(proceeds, 2),
                "pnl": round(pnl, 2),
                "holding_type": lot.holding_type,
                "days_held": lot.days_held,
                "stt": stt,
            }
        )

    return results


# ---------------------------------------------------------------------------
# Tax summary computation
# ---------------------------------------------------------------------------


def calculate_tax_summary(realized_gains: list[dict]) -> TaxSummary:
    """Compute tax summary from a list of realized lot dicts.

    Applies:
    - STCG at 20%
    - LTCG at 12.5% with Rs 1.25 lakh exemption
    - STT aggregation
    """
    total_stcg = 0.0
    total_ltcg = 0.0
    total_stt = 0.0

    for g in realized_gains:
        if g["holding_type"] == "STCG":
            total_stcg += g["pnl"]
        else:
            total_ltcg += g["pnl"]
        total_stt += g.get("stt", 0.0)

    # STCG tax (no exemption)
    stcg_tax = max(0, total_stcg) * STCG_RATE

    # LTCG tax with exemption
    taxable_ltcg = max(0, total_ltcg - LTCG_EXEMPTION)
    ltcg_exemption_used = min(max(0, total_ltcg), LTCG_EXEMPTION)
    ltcg_tax = taxable_ltcg * LTCG_RATE

    total_tax = round(stcg_tax + ltcg_tax, 2)

    return TaxSummary(
        total_stcg=round(total_stcg, 2),
        total_ltcg=round(total_ltcg, 2),
        stcg_tax=round(stcg_tax, 2),
        ltcg_tax=round(ltcg_tax, 2),
        stt_paid=round(total_stt, 2),
        total_tax=total_tax,
        ltcg_exemption_used=round(ltcg_exemption_used, 2),
    )


# ---------------------------------------------------------------------------
# Tax-loss harvesting
# ---------------------------------------------------------------------------


def find_harvest_opportunities(
    lots: list[TaxLot], current_prices: dict[str, float], symbol_map: dict[str, str] | None = None
) -> list[dict]:
    """Identify lots with unrealized losses suitable for tax-loss harvesting.

    Parameters:
        lots: list of TaxLot objects (each should logically belong to a symbol)
        current_prices: mapping of symbol -> current price
        symbol_map: mapping of lot index -> symbol (for multi-symbol portfolios)

    Returns list of dicts with: symbol, unrealized_loss, tax_savings, days_to_ltcg
    """
    opportunities: list[dict] = []

    for i, lot in enumerate(lots):
        if lot.remaining_qty <= 0:
            continue

        symbol = symbol_map.get(i, "UNKNOWN") if symbol_map else "UNKNOWN"
        current_price = current_prices.get(symbol, 0)
        if current_price <= 0:
            continue

        unrealized_pnl = (current_price - lot.buy_price) * lot.remaining_qty

        if unrealized_pnl >= 0:
            continue  # Only losses are harvest candidates

        # Tax savings depend on holding type
        if lot.is_ltcg:
            tax_savings = abs(unrealized_pnl) * LTCG_RATE
            days_to_ltcg = None
        else:
            tax_savings = abs(unrealized_pnl) * STCG_RATE
            days_to_ltcg = max(0, 365 - lot.days_held)

        opportunities.append(
            {
                "symbol": symbol,
                "unrealized_loss": round(unrealized_pnl, 2),
                "tax_savings": round(tax_savings, 2),
                "days_to_ltcg": days_to_ltcg,
            }
        )

    return opportunities
