from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

_KITE_API = "https://api.kite.trade"


def _load_auth() -> tuple[str, str]:
    """Load API key and access token from token dir."""
    from trading_toolkit.kite.auth import load_kite_auth
    return load_kite_auth()


def _kite_headers(api_key: str, access_token: str) -> dict:
    return {
        "X-Kite-Version": "3",
        "Authorization": f"token {api_key}:{access_token}",
    }


def fetch_holdings(
    api_key: str | None = None,
    access_token: str | None = None,
) -> list[dict]:
    """Fetch DEMAT holdings from Kite API."""
    if not api_key or not access_token:
        api_key, access_token = _load_auth()
    resp = httpx.get(
        f"{_KITE_API}/portfolio/holdings",
        headers=_kite_headers(api_key, access_token),
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("data", [])


def fetch_positions(
    api_key: str | None = None,
    access_token: str | None = None,
) -> dict[str, list[dict]]:
    """Fetch day/net positions from Kite API.

    Returns {"net": [...], "day": [...]}.
    """
    if not api_key or not access_token:
        api_key, access_token = _load_auth()
    resp = httpx.get(
        f"{_KITE_API}/portfolio/positions",
        headers=_kite_headers(api_key, access_token),
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("data", {})


def fetch_available_capital(
    api_key: str | None = None,
    access_token: str | None = None,
) -> float:
    """Fetch available cash margin from Kite API (equity segment).

    Returns the net available margin in INR that can be used for new orders.
    """
    if not api_key or not access_token:
        api_key, access_token = _load_auth()
    resp = httpx.get(
        f"{_KITE_API}/user/margins/equity",
        headers=_kite_headers(api_key, access_token),
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json().get("data", {})
    # "available.cash" is the free cash; "available.live_balance" includes collateral
    available = data.get("available", {})
    return float(available.get("cash", 0))


async def fetch_quotes_batch(
    instruments: list[str],
    api_key: str | None = None,
    access_token: str | None = None,
) -> dict[str, dict]:
    """Fetch full quotes for multiple instruments from Kite API.

    Args:
        instruments: List of instrument keys like ["NSE:RELIANCE", "NSE:TCS"].
                     Max 500 per call (Kite limit).
        api_key: Kite API key (auto-loaded if not provided).
        access_token: Kite access token (auto-loaded if not provided).

    Returns:
        Dict mapping instrument key -> quote data dict.
    """
    if not api_key or not access_token:
        api_key, access_token = _load_auth()
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(
            f"{_KITE_API}/quote",
            headers=_kite_headers(api_key, access_token),
            params={"i": instruments},
        )
        resp.raise_for_status()
        return resp.json().get("data", {})


@dataclass
class QuoteData:
    """Parsed quote data from Kite API."""
    symbol: str
    exchange: str
    instrument_token: int
    last_price: float
    day_open: float
    day_high: float
    day_low: float
    prev_close: float
    volume: int
    average_price: float
    buy_quantity: int = 0
    sell_quantity: int = 0

    @classmethod
    def from_api_response(cls, instrument_key: str, data: Dict[str, Any]) -> "QuoteData":
        """Parse Kite API quote response."""
        exchange, symbol = instrument_key.split(":")
        ohlc = data.get("ohlc", {})

        last_price = data.get("last_price", 0.0)
        prev_close = ohlc.get("close", 0.0)

        # Warn about missing or zero critical fields for data quality monitoring
        if not last_price:
            logger.warning(
                "Quote for %s: last_price is %s (missing or zero)", instrument_key, last_price
            )
        if not prev_close:
            logger.warning(
                "Quote for %s: prev_close is %s (missing or zero)", instrument_key, prev_close
            )

        return cls(
            symbol=symbol,
            exchange=exchange,
            instrument_token=data.get("instrument_token", 0),
            last_price=last_price,
            day_open=ohlc.get("open", 0.0),
            day_high=ohlc.get("high", 0.0),
            day_low=ohlc.get("low", 0.0),
            prev_close=prev_close,
            volume=data.get("volume", 0),
            average_price=data.get("average_price", 0.0),
            buy_quantity=data.get("buy_quantity", 0),
            sell_quantity=data.get("sell_quantity", 0)
        )

    @property
    def change(self) -> float:
        """Price change from previous close."""
        return self.last_price - self.prev_close

    @property
    def change_percent(self) -> float:
        """Percentage change from previous close."""
        if self.prev_close == 0:
            return 0.0
        return (self.change / self.prev_close) * 100

    @property
    def gap_percent(self) -> float:
        """Gap from previous close to day open."""
        if self.prev_close == 0:
            return 0.0
        return ((self.day_open - self.prev_close) / self.prev_close) * 100


@dataclass
class HistoricalBar:
    """Single OHLCV bar."""
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    _parsed_timestamp: Optional[datetime] = field(default=None, repr=False)

    def __post_init__(self):
        if isinstance(self.timestamp, str) and self._parsed_timestamp is None:
            try:
                self._parsed_timestamp = datetime.fromisoformat(
                    self.timestamp.replace("Z", "+00:00")
                )
            except ValueError:
                pass

    @property
    def datetime(self) -> Optional[datetime]:
        return self._parsed_timestamp


@dataclass
class TechnicalSummary:
    """Parsed technical analysis from Kite API."""
    symbol: str
    price: float
    rating: str

    rsi: float
    rsi_signal: str

    macd: float
    macd_signal: float
    macd_histogram: float
    macd_trend: str

    bollinger_upper: float
    bollinger_middle: float
    bollinger_lower: float

    sma_20: float
    sma_50: float
    ema_12: float
    ema_26: float

    atr: Optional[float] = None
    adx: Optional[float] = None
    support_levels: List[float] = field(default_factory=list)
    resistance_levels: List[float] = field(default_factory=list)

    @classmethod
    def from_api_response(cls, data: Dict[str, Any]) -> "TechnicalSummary":
        """Parse Kite API technical summary response."""
        instrument = data.get("instrument", "")
        symbol = instrument.split(":")[-1] if ":" in instrument else instrument

        rsi_data = data.get("rsi", {})
        macd_data = data.get("macd", {})
        bollinger = data.get("bollinger", {})
        mas = data.get("movingAverages", {})

        sma_values = {ma["period"]: ma["value"] for ma in mas.get("sma", [])}
        ema_values = {ma["period"]: ma["value"] for ma in mas.get("ema", [])}

        return cls(
            symbol=symbol,
            price=data.get("price", 0.0),
            rating=data.get("rating", "NEUTRAL"),
            rsi=rsi_data.get("value", 50.0),
            rsi_signal=rsi_data.get("signal", "NEUTRAL"),
            macd=macd_data.get("macd", 0.0),
            macd_signal=macd_data.get("signal", 0.0),
            macd_histogram=macd_data.get("histogram", 0.0),
            macd_trend=macd_data.get("trend", "NEUTRAL"),
            bollinger_upper=bollinger.get("upper", 0.0),
            bollinger_middle=bollinger.get("middle", 0.0),
            bollinger_lower=bollinger.get("lower", 0.0),
            sma_20=sma_values.get(20, 0.0),
            sma_50=sma_values.get(50, 0.0),
            ema_12=ema_values.get(12, 0.0),
            ema_26=ema_values.get(26, 0.0),
            support_levels=data.get("support", []),
            resistance_levels=data.get("resistance", [])
        )


class KiteClient:
    """Wrapper for Kite Connect API via MCP."""

    def __init__(self):
        self._cache: Dict[str, Any] = {}

    def parse_quotes(self, api_response: Dict[str, Dict]) -> Dict[str, QuoteData]:
        """Parse multi-instrument quote response."""
        result = {}
        for instrument_key, data in api_response.items():
            result[instrument_key] = QuoteData.from_api_response(instrument_key, data)
        return result

    def parse_historical(self, api_response: List[Dict]) -> List[HistoricalBar]:
        """Parse historical data response."""
        return [
            HistoricalBar(
                timestamp=bar["date"],
                open=bar["open"],
                high=bar["high"],
                low=bar["low"],
                close=bar["close"],
                volume=bar["volume"]
            )
            for bar in api_response
        ]

    def parse_technical_summary(self, api_response: Dict) -> TechnicalSummary:
        """Parse technical summary response."""
        return TechnicalSummary.from_api_response(api_response)
