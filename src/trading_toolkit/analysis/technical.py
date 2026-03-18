from __future__ import annotations

import math
from dataclasses import dataclass

from trading_toolkit.kite.client import TechnicalSummary


@dataclass
class TechnicalScore:
    """Technical analysis score breakdown."""
    symbol: str
    rsi_score: float  # 0-100
    macd_score: float  # 0-100
    ma_score: float  # 0-100
    bollinger_score: float  # 0-100
    volume_score: float  # 0-100
    total_score: float  # 0-100
    signal: str  # BUY, SELL, NEUTRAL

    @property
    def is_bullish(self) -> bool:
        return self.signal == "BUY" or self.total_score >= 60

    @property
    def is_bearish(self) -> bool:
        return self.signal == "SELL" or self.total_score <= 40


class TechnicalScorer:
    """Calculates technical analysis scores."""

    def __init__(self):
        self.weights = {
            "rsi": 0.25,
            "macd": 0.25,
            "ma": 0.20,
            "bollinger": 0.15,
            "volume": 0.15
        }

    def score_rsi(self, rsi: float) -> float:
        """Score RSI (0-100). Oversold=high score, Overbought=low score for longs."""
        if rsi < 30:
            return 80 + (30 - rsi) * 0.67  # 80-100 for oversold
        elif rsi > 70:
            return 20 - (rsi - 70) * 0.67  # 0-20 for overbought
        else:
            return 50 + (50 - rsi) * 0.75  # 50 at RSI=50, higher for lower RSI

    def score_macd(self, macd: float, signal: float, histogram: float,
                   price: float = 0) -> float:
        """Score MACD. Bullish crossover = high score.

        Normalizes histogram by price so scoring is consistent across
        stocks of different price levels (Rs 50 vs Rs 5000).
        """
        score = 50.0
        if macd > signal:
            score += 25  # Bullish
        else:
            score -= 25  # Bearish

        if price > 0:
            # Normalize: 0.25% histogram/price = 25 points
            norm_hist = (histogram / price) * 100
            score += max(-25, min(25, norm_hist * 100))
        else:
            score += max(-25, min(25, histogram * 2))

        return max(0, min(100, score))

    def score_moving_averages(self, price: float, sma_20: float, sma_50: float,
                              ema_12: float, ema_26: float) -> float:
        """Score based on price distance from MAs (continuous 0-100).

        Each MA contributes a sub-score based on how far price is from it:
        - At the MA: 50
        - 3%+ above: ~75  (bullish)
        - 3%+ below: ~25  (bearish)
        Caps at roughly +/-6% distance.
        """
        scores = []
        for ma in [sma_20, sma_50, ema_12, ema_26]:
            if ma > 0:
                pct_diff = (price - ma) / ma
                # Sigmoid-like mapping: +/-6% maps to roughly 20-80 range
                sub = 50 + pct_diff * 400  # 1% = 4 points
                scores.append(max(0, min(100, sub)))

        if not scores:
            return 50.0
        return sum(scores) / len(scores)

    def score_bollinger(self, price: float, upper: float, middle: float, lower: float) -> float:
        """Score Bollinger position. Near lower band = potential buy."""
        if upper == lower:
            return 50.0

        band_width = upper - lower
        position = (price - lower) / band_width  # 0 at lower, 1 at upper

        # Below lower band = high score (oversold)
        if price < lower:
            return 80 + min((lower - price) / band_width * 100, 20)
        # Above upper band = low score (overbought)
        elif price > upper:
            return 20 - min((price - upper) / band_width * 100, 20)
        # In middle = moderate score, lower position = higher score
        else:
            return 80 - position * 60

    def score(self, technical: TechnicalSummary, current_volume: int = 0,
              avg_volume: int = 0) -> TechnicalScore:
        """Calculate comprehensive technical score."""
        rsi_score = self.score_rsi(technical.rsi)
        macd_score = self.score_macd(technical.macd, technical.macd_signal,
                                      technical.macd_histogram,
                                      price=technical.price)
        ma_score = self.score_moving_averages(
            technical.price, technical.sma_20, technical.sma_50,
            technical.ema_12, technical.ema_26
        )
        bollinger_score = self.score_bollinger(
            technical.price, technical.bollinger_upper,
            technical.bollinger_middle, technical.bollinger_lower
        )

        # Volume score — log-scaled so normal volume (1x) = 50,
        # 2x = 65, 4x = 80, 0.5x = 35. Avoids harsh penalty for
        # normal days and caps gracefully at high multiples.
        if avg_volume > 0 and current_volume > 0:
            vol_ratio = current_volume / avg_volume
            volume_score = max(0, min(100, 50 + math.log2(max(vol_ratio, 0.01)) * 15))
        else:
            volume_score = 50.0

        total = (
            rsi_score * self.weights["rsi"] +
            macd_score * self.weights["macd"] +
            ma_score * self.weights["ma"] +
            bollinger_score * self.weights["bollinger"] +
            volume_score * self.weights["volume"]
        )

        if total >= 65:
            signal = "BUY"
        elif total <= 35:
            signal = "SELL"
        else:
            signal = "NEUTRAL"

        return TechnicalScore(
            symbol=technical.symbol,
            rsi_score=rsi_score,
            macd_score=macd_score,
            ma_score=ma_score,
            bollinger_score=bollinger_score,
            volume_score=volume_score,
            total_score=total,
            signal=signal
        )
