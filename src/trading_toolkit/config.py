"""Unified configuration: pydantic-settings (env vars) + YAML business rules.

Merges the two previously separate config systems:
- YAML-only, rich business rules (universe, warehouse)
- pydantic-settings with env vars for infra (DB, Redis, API keys)
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import List, Optional

import yaml
from pydantic import BaseModel

try:
    from pydantic_settings import BaseSettings
except ImportError:
    import warnings
    warnings.warn("pydantic-settings not installed, using BaseModel fallback")
    BaseSettings = BaseModel  # type: ignore[misc,assignment]


class RiskConfig(BaseModel):
    max_risk_per_trade: float = 0.02
    max_daily_drawdown: float = 0.02
    max_positions_per_pool: int = 8
    max_sector_exposure: float = 0.20
    max_single_stock: float = 0.09


class AllocationConfig(BaseModel):
    long_term: float = 0.20
    positional: float = 0.30
    swing: float = 0.30
    intraday: float = 0.20


class ThresholdsConfig(BaseModel):
    intraday_score: int = 80
    swing_score: int = 70
    positional_score: int = 65
    long_term_score: int = 60


class UniverseProfileConfig(BaseModel):
    min_volume_cr: float = 5.0
    min_price: float = 50.0
    max_price: float = 5000.0
    tiers: List[str] = ["large", "mid"]


class UniverseConfig(BaseModel):
    model_config = {"extra": "ignore"}
    min_volume_cr: float = 5.0
    min_price: float = 50.0
    max_price: float = 5000.0
    max_gap_percent: float = 1.0
    max_vix: float = 18.0
    source: str = "kite_instruments"
    refresh_daily: bool = True
    profiles: dict[str, UniverseProfileConfig] = {}
    excluded_sectors: List[str] = []
    excluded_symbols: List[str] = []


class RefreshIntervalsConfig(BaseModel):
    quotes: int = 60
    technicals: int = 300
    fundamentals: int = 86400
    news: int = 900


class DataConfig(BaseModel):
    refresh_intervals: RefreshIntervalsConfig = RefreshIntervalsConfig()


class ClickHouseConfig(BaseModel):
    host: str = "localhost"
    port: int = 8123
    database: str = "investment"


class ETLConfig(BaseModel):
    run_at: str = "04:00"
    retention_timescale_days: int = 30
    backfill_years: int = 10


class ParquetConfig(BaseModel):
    base_path: str = "./data/warehouse"
    compression: str = "snappy"


class WarehouseConfig(BaseModel):
    clickhouse: ClickHouseConfig = ClickHouseConfig()
    etl: ETLConfig = ETLConfig()
    parquet: ParquetConfig = ParquetConfig()


class PoolConfig(BaseModel):
    enabled: bool = True
    product: str = "CNC"
    universe: str = "nifty500"
    score_threshold: int = 60
    max_new_positions: int = 5
    sl_atr_mult: float = 2.5
    t1_rr: float = 1.5
    t2_rr: float = 2.5
    t1_exit_pct: float = 0.50
    max_hold_days: int = 7
    risk_per_trade: float = 0.02
    max_single_stock_pct: float = 0.10
    capital_pct: float = 0.60
    volume_gate: float = 1.0


class SchedulerConfig(BaseModel):
    enabled: bool = True
    dry_run: bool = True        # True = scan only, no orders placed
    capital: float = 100000.0   # Capital for market_open_scan sizing
    top: int = 5                # Max signals per scan
    swing: PoolConfig = PoolConfig()
    intraday: PoolConfig = PoolConfig(
        product="MIS",
        universe="fno",
        score_threshold=70,
        sl_atr_mult=1.5,
        t1_rr=0.7,
        t2_rr=1.5,
        t1_exit_pct=1.0,
        max_hold_days=0,
        risk_per_trade=0.01,
        capital_pct=0.20,
        volume_gate=1.5,
    )


class NewsConfig(BaseModel):
    newsapi_key: str = ""               # also readable from NEWSAPI_KEY env var
    nse_enabled: bool = True            # NSE corporate announcements (free)
    newsapi_enabled: bool = True        # NewsAPI.org (requires newsapi_key)
    finbert_enabled: bool = True        # use FinBERT; False = keyword fallback
    finbert_model: str = "ProsusAI/finbert"
    max_articles_per_symbol: int = 10
    nse_session_ttl: int = 1800         # seconds to reuse NSE session cookies


class Settings(BaseSettings):
    # Runtime mode
    app_env: str = "development"  # development | test | production
    enable_live_market_data: bool = True
    allow_synthetic_data: bool = True

    # Infrastructure (from env vars / .env)
    database_url: str = "postgresql+asyncpg://invest:invest_local@localhost:5432/investment"
    database_url_sync: str = "postgresql://invest:invest_local@localhost:5432/investment"
    redis_url: str = "redis://localhost:6380/0"
    single_user_token: str = ""
    kite_api_key: str = ""
    kite_api_secret: str = ""
    newsapi_key: str = ""               # NewsAPI.org key (optional)
    telegram_bot_token: str = ""        # BotFather token (optional)
    telegram_chat_id: str = ""          # Your personal chat ID (optional)

    # Business rules (from YAML)
    risk: RiskConfig = RiskConfig()
    allocation: AllocationConfig = AllocationConfig()
    thresholds: ThresholdsConfig = ThresholdsConfig()
    universe: UniverseConfig = UniverseConfig()
    data: DataConfig = DataConfig()
    warehouse: WarehouseConfig = WarehouseConfig()
    news: NewsConfig = NewsConfig()
    scheduler: SchedulerConfig = SchedulerConfig()

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    @classmethod
    def from_yaml(
        cls,
        yaml_path: str | Path = "config/settings.yaml",
        **env_overrides,
    ) -> "Settings":
        yaml_data: dict = {}
        path = Path(yaml_path)
        if path.exists():
            with open(path) as f:
                yaml_data = yaml.safe_load(f) or {}

        # Allow env vars to override specific scheduler settings
        scheduler_data = yaml_data.get("scheduler", {})
        dry_run_env = os.environ.get("SCHEDULER_DRY_RUN")
        if dry_run_env is not None:
            scheduler_data["dry_run"] = dry_run_env.lower() not in ("false", "0", "no")
            yaml_data["scheduler"] = scheduler_data

        return cls(**yaml_data, **env_overrides)


_settings: Optional[Settings] = None
_settings_lock = threading.Lock()


def get_settings() -> Settings:
    """Get cached settings singleton (loads from YAML + env).

    Uses double-checked locking for thread safety.
    """
    global _settings
    if _settings is None:
        with _settings_lock:
            if _settings is None:
                _settings = Settings.from_yaml()
    return _settings


def load_settings(path: str | Path) -> Settings:
    """Load settings from a specific YAML file."""
    return Settings.from_yaml(path)


def reset_settings() -> None:
    """Clear cached settings (useful for testing)."""
    global _settings
    with _settings_lock:
        _settings = None
