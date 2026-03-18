from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from trading_toolkit.models import FundamentalData


@dataclass
class FundamentalScore:
    """Fundamental analysis score breakdown."""
    symbol: str
    valuation_score: float  # P/E, P/B
    profitability_score: float  # ROE, margins
    growth_score: float  # Revenue, profit growth
    quality_score: float  # Debt, promoter holding
    total_score: float

    @property
    def is_strong(self) -> bool:
        return self.total_score >= 60


class FundamentalScorer:
    """Calculates fundamental analysis scores."""

    def __init__(self):
        self.weights = {
            "valuation": 0.25,
            "profitability": 0.30,
            "growth": 0.25,
            "quality": 0.20
        }

    def score_valuation(self, pe: Optional[float], pb: Optional[float]) -> float:
        """Score valuation metrics. Lower PE/PB = better (within reason)."""
        score = 50.0
        count = 0

        if pe is not None and pe > 0:
            count += 1
            if pe < 15:
                score += 25
            elif pe < 25:
                score += 10
            elif pe > 40:
                score -= 20

        if pb is not None and pb > 0:
            count += 1
            if pb < 2:
                score += 25
            elif pb < 4:
                score += 10
            elif pb > 6:
                score -= 20

        return max(0, min(100, score))

    def score_profitability(self, roe: Optional[float]) -> float:
        """Score profitability. Higher ROE = better."""
        if roe is None:
            return 50.0

        if roe >= 20:
            return 90
        elif roe >= 15:
            return 75
        elif roe >= 10:
            return 60
        elif roe >= 5:
            return 40
        else:
            return 20

    def score_growth(self, revenue_growth: Optional[float],
                     profit_growth: Optional[float]) -> float:
        """Score growth metrics."""
        scores = []

        for growth in [revenue_growth, profit_growth]:
            if growth is not None:
                if growth >= 20:
                    scores.append(90)
                elif growth >= 10:
                    scores.append(70)
                elif growth >= 0:
                    scores.append(50)
                else:
                    scores.append(30)

        return sum(scores) / len(scores) if scores else 50.0

    def score_quality(self, debt_to_equity: Optional[float],
                      promoter_holding: Optional[float]) -> float:
        """Score quality metrics."""
        score = 50.0

        if debt_to_equity is not None:
            if debt_to_equity < 0.5:
                score += 25
            elif debt_to_equity < 1:
                score += 10
            elif debt_to_equity > 2:
                score -= 25

        if promoter_holding is not None:
            if promoter_holding >= 50:
                score += 25
            elif promoter_holding >= 40:
                score += 15
            elif promoter_holding < 25:
                score -= 15

        return max(0, min(100, score))

    def score(self, fundamental: FundamentalData) -> FundamentalScore:
        """Calculate comprehensive fundamental score."""
        valuation = self.score_valuation(fundamental.pe_ratio, fundamental.pb_ratio)
        profitability = self.score_profitability(fundamental.roe)
        growth = self.score_growth(fundamental.revenue_growth, fundamental.profit_growth)
        quality = self.score_quality(fundamental.debt_to_equity, fundamental.promoter_holding)

        total = (
            valuation * self.weights["valuation"] +
            profitability * self.weights["profitability"] +
            growth * self.weights["growth"] +
            quality * self.weights["quality"]
        )

        return FundamentalScore(
            symbol=fundamental.symbol,
            valuation_score=valuation,
            profitability_score=profitability,
            growth_score=growth,
            quality_score=quality,
            total_score=total
        )
