"""Technical indicators engine for historical OHLCV data."""
from __future__ import annotations

import math
from typing import List, Optional

from trading_toolkit.kite.client import TechnicalSummary


def _sma(prices: list[float], period: int) -> list[Optional[float]]:
    """Simple moving average."""
    result: list[Optional[float]] = [None] * len(prices)
    for i in range(period - 1, len(prices)):
        result[i] = sum(prices[i - period + 1: i + 1]) / period
    return result


def _ema(prices: list[float], period: int) -> list[Optional[float]]:
    """Exponential moving average."""
    result: list[Optional[float]] = [None] * len(prices)
    if len(prices) < period:
        return result
    multiplier = 2 / (period + 1)
    result[period - 1] = sum(prices[:period]) / period
    for i in range(period, len(prices)):
        result[i] = (prices[i] - result[i - 1]) * multiplier + result[i - 1]
    return result


def _rsi(prices: list[float], period: int = 14) -> list[Optional[float]]:
    """Relative Strength Index."""
    result: list[Optional[float]] = [None] * len(prices)
    if len(prices) < period + 1:
        return result
    gains = []
    losses = []
    for i in range(1, period + 1):
        change = prices[i] - prices[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        result[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        result[period] = 100.0 - 100.0 / (1 + rs)
    for i in range(period + 1, len(prices)):
        change = prices[i] - prices[i - 1]
        gain = max(change, 0)
        loss = max(-change, 0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        if avg_loss == 0:
            result[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            result[i] = 100.0 - 100.0 / (1 + rs)
    return result


def _bollinger_bands(prices: list[float], period: int = 20,
                     num_std: float = 2.0):
    """Bollinger Bands -> (upper, middle, lower) lists."""
    n = len(prices)
    upper: list[Optional[float]] = [None] * n
    middle: list[Optional[float]] = [None] * n
    lower: list[Optional[float]] = [None] * n
    for i in range(period - 1, n):
        window = prices[i - period + 1: i + 1]
        mean = sum(window) / period
        var = sum((x - mean) ** 2 for x in window) / period
        std = math.sqrt(var)
        middle[i] = mean
        upper[i] = mean + num_std * std
        lower[i] = mean - num_std * std
    return upper, middle, lower


def _atr(highs: list[float], lows: list[float], closes: list[float],
         period: int = 14) -> list[Optional[float]]:
    """Average True Range."""
    n = len(closes)
    result: list[Optional[float]] = [None] * n
    if n < 2:
        return result

    true_ranges = [highs[0] - lows[0]]  # first bar: just high-low
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        true_ranges.append(tr)

    if n < period:
        return result

    # Initial ATR = simple average of first `period` TRs
    result[period - 1] = sum(true_ranges[:period]) / period
    for i in range(period, n):
        result[i] = (result[i - 1] * (period - 1) + true_ranges[i]) / period
    return result


def _adx(highs: list[float], lows: list[float], closes: list[float],
         period: int = 14) -> list[Optional[float]]:
    """Average Directional Index — measures trend strength (0-100).

    Computes +DI and -DI from directional movement, then ADX as the
    smoothed average of the directional index (DX).
    ADX < 20 = no trend, 20-40 = trending, > 40 = strong trend.
    """
    n = len(closes)
    result: list[Optional[float]] = [None] * n
    if n < period + 1:
        return result

    # Step 1: True Range, +DM, -DM for each bar
    tr_list = []
    plus_dm_list = []
    minus_dm_list = []
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm = up_move if (up_move > down_move and up_move > 0) else 0.0
        minus_dm = down_move if (down_move > up_move and down_move > 0) else 0.0
        tr_list.append(tr)
        plus_dm_list.append(plus_dm)
        minus_dm_list.append(minus_dm)

    # Step 2: Wilder smoothing of TR, +DM, -DM (first value = sum of first `period`)
    smooth_tr = sum(tr_list[:period])
    smooth_plus = sum(plus_dm_list[:period])
    smooth_minus = sum(minus_dm_list[:period])

    # Step 3: Compute DX series, then smooth into ADX
    dx_values: list[float] = []

    for i in range(period - 1, len(tr_list)):
        if i == period - 1:
            # First smoothed values
            pass
        else:
            smooth_tr = smooth_tr - smooth_tr / period + tr_list[i]
            smooth_plus = smooth_plus - smooth_plus / period + plus_dm_list[i]
            smooth_minus = smooth_minus - smooth_minus / period + minus_dm_list[i]

        plus_di = (smooth_plus / smooth_tr * 100) if smooth_tr > 0 else 0
        minus_di = (smooth_minus / smooth_tr * 100) if smooth_tr > 0 else 0
        di_sum = plus_di + minus_di
        dx = (abs(plus_di - minus_di) / di_sum * 100) if di_sum > 0 else 0
        dx_values.append(dx)

        # bar index in original array = i + 1 (since tr_list starts at bar 1)
        bar_idx = i + 1

        if len(dx_values) == period:
            # First ADX = simple average of first `period` DX values
            result[bar_idx] = sum(dx_values) / period
        elif len(dx_values) > period:
            # Subsequent ADX = Wilder smoothed
            prev_adx = result[bar_idx - 1]
            if prev_adx is not None:
                result[bar_idx] = (prev_adx * (period - 1) + dx) / period

    return result


def _macd(prices: list[float], fast: int = 12, slow: int = 26,
          signal_period: int = 9):
    """MACD line, signal line, histogram."""
    n = len(prices)
    fast_ema = _ema(prices, fast)
    slow_ema = _ema(prices, slow)

    macd_line: list[Optional[float]] = [None] * n
    for i in range(n):
        if fast_ema[i] is not None and slow_ema[i] is not None:
            macd_line[i] = fast_ema[i] - slow_ema[i]

    # Build signal line as EMA of MACD values
    macd_vals = [v for v in macd_line if v is not None]
    signal_line: list[Optional[float]] = [None] * n
    histogram: list[Optional[float]] = [None] * n

    if len(macd_vals) < signal_period:
        return macd_line, signal_line, histogram

    first_idx = next(i for i in range(n) if macd_line[i] is not None)
    start_idx = first_idx + signal_period - 1

    if start_idx >= n:
        return macd_line, signal_line, histogram

    signal_line[start_idx] = sum(macd_vals[:signal_period]) / signal_period
    multiplier = 2 / (signal_period + 1)
    for i in range(start_idx + 1, n):
        if macd_line[i] is not None and signal_line[i - 1] is not None:
            signal_line[i] = ((macd_line[i] - signal_line[i - 1]) *
                              multiplier + signal_line[i - 1])

    for i in range(n):
        if macd_line[i] is not None and signal_line[i] is not None:
            histogram[i] = macd_line[i] - signal_line[i]

    return macd_line, signal_line, histogram


def compute_indicators(candles: List[dict]) -> List[TechnicalSummary]:
    """Compute all technical indicators on historical OHLCV data.

    For each candle where enough history exists, produces a TechnicalSummary
    compatible with the scoring system.

    Parameters
    ----------
    candles : list[dict]
        Each dict has: date, open, high, low, close, volume.

    Returns
    -------
    list[TechnicalSummary]
        One per candle. Candles without enough history have None indicators
        replaced with neutral defaults.
    """
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]

    rsi_vals = _rsi(closes, 14)
    macd_line, macd_signal, macd_hist = _macd(closes)
    bb_upper, bb_middle, bb_lower = _bollinger_bands(closes, 20)
    sma_20 = _sma(closes, 20)
    sma_50 = _sma(closes, 50)
    ema_12 = _ema(closes, 12)
    ema_26 = _ema(closes, 26)
    atr_vals = _atr(highs, lows, closes, 14)
    adx_vals = _adx(highs, lows, closes, 14)

    results = []
    for i, candle in enumerate(candles):
        price = candle["close"]
        symbol = candle.get("symbol", "")

        rsi = rsi_vals[i] if rsi_vals[i] is not None else 50.0
        macd_v = macd_line[i] if macd_line[i] is not None else 0.0
        macd_s = macd_signal[i] if macd_signal[i] is not None else 0.0
        macd_h = macd_hist[i] if macd_hist[i] is not None else 0.0

        # Determine rating
        bullish_signals = 0
        bearish_signals = 0
        if rsi < 40:
            bullish_signals += 1
        elif rsi > 60:
            bearish_signals += 1
        if macd_h > 0:
            bullish_signals += 1
        else:
            bearish_signals += 1
        if sma_20[i] is not None and price > sma_20[i]:
            bullish_signals += 1
        elif sma_20[i] is not None:
            bearish_signals += 1

        if bullish_signals > bearish_signals:
            rating = "BUY"
        elif bearish_signals > bullish_signals:
            rating = "SELL"
        else:
            rating = "NEUTRAL"

        rsi_signal = "OVERSOLD" if rsi < 30 else ("OVERBOUGHT" if rsi > 70 else "NEUTRAL")
        macd_trend = "BULLISH" if macd_h > 0 else "BEARISH"

        ts = TechnicalSummary(
            symbol=symbol,
            price=price,
            rating=rating,
            rsi=rsi,
            rsi_signal=rsi_signal,
            macd=macd_v,
            macd_signal=macd_s,
            macd_histogram=macd_h,
            macd_trend=macd_trend,
            bollinger_upper=bb_upper[i] if bb_upper[i] is not None else price * 1.04,
            bollinger_middle=bb_middle[i] if bb_middle[i] is not None else price,
            bollinger_lower=bb_lower[i] if bb_lower[i] is not None else price * 0.96,
            sma_20=sma_20[i] if sma_20[i] is not None else price,
            sma_50=sma_50[i] if sma_50[i] is not None else price,
            ema_12=ema_12[i] if ema_12[i] is not None else price,
            ema_26=ema_26[i] if ema_26[i] is not None else price,
            atr=atr_vals[i],
            adx=adx_vals[i],
        )
        results.append(ts)

    return results
