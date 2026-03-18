from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from trading_toolkit.config import get_settings
from trading_toolkit.execution.position import PositionTracker


@dataclass
class RiskCheck:
    """Result of a risk check."""
    passed: bool
    reason: str


class RiskManager:
    """Manages risk limits and checks."""

    def __init__(self, capital: float):
        self.capital = capital
        self.peak_equity = capital
        self.settings = get_settings()
        self.daily_pnl: float = 0.0
        self.sector_exposure: Dict[str, float] = {}

    def reset_daily(self) -> None:
        """Reset daily tracking."""
        self.daily_pnl = 0.0

    def update_pnl(self, pnl: float) -> None:
        """Update daily P&L and current capital for accurate position sizing."""
        self.daily_pnl += pnl
        self.capital += pnl
        self.peak_equity = max(self.peak_equity, self.capital)

    def check_daily_drawdown(self) -> RiskCheck:
        """Check if daily drawdown limit is breached."""
        max_loss = self.capital * self.settings.risk.max_daily_drawdown
        if self.daily_pnl < -max_loss:
            return RiskCheck(
                False,
                f"Daily drawdown {self.daily_pnl:.2f} exceeds limit {-max_loss:.2f}",
            )
        return RiskCheck(True, "Daily drawdown within limits")

    def check_position_limit(self, tracker: PositionTracker, timeframe: str) -> RiskCheck:
        """Check if position limit is reached for timeframe."""
        count = tracker.get_position_count(timeframe)
        max_positions = self.settings.risk.max_positions_per_pool
        if count >= max_positions:
            return RiskCheck(False, f"Position limit reached: {count}/{max_positions}")
        return RiskCheck(True, f"Position count OK: {count}/{max_positions}")

    def check_position_size(self, entry_price: float, stop_loss: float,
                            quantity: int) -> RiskCheck:
        """Check if position size is within risk limits."""
        risk_per_share = abs(entry_price - stop_loss)
        total_risk = risk_per_share * quantity
        max_risk = self.capital * self.settings.risk.max_risk_per_trade

        if total_risk > max_risk:
            return RiskCheck(False, f"Position risk {total_risk:.2f} exceeds limit {max_risk:.2f}")
        return RiskCheck(True, f"Position risk OK: {total_risk:.2f}")

    def check_sector_exposure(self, sector: str, position_value: float) -> RiskCheck:
        """Check sector exposure limits."""
        current = self.sector_exposure.get(sector, 0.0)
        new_exposure = (current + position_value) / self.capital
        max_exposure = self.settings.risk.max_sector_exposure

        if new_exposure > max_exposure:
            return RiskCheck(
                False,
                f"Sector {sector} exposure {new_exposure:.1%} exceeds {max_exposure:.1%}",
            )
        return RiskCheck(True, f"Sector exposure OK: {new_exposure:.1%}")

    def check_portfolio_heat(self, tracker: PositionTracker,
                             max_heat: float = 0.30) -> RiskCheck:
        """Check total portfolio heat (sum of open risk / capital)."""
        total_risk = 0.0
        for pos in tracker.positions.values():
            risk_per_share = abs(pos.entry_price - pos.stop_loss)
            total_risk += risk_per_share * pos.quantity
        heat = total_risk / self.capital if self.capital > 0 else 0
        if heat > max_heat:
            return RiskCheck(False, f"Portfolio heat {heat:.1%} > {max_heat:.1%}")
        return RiskCheck(True, f"Portfolio heat OK: {heat:.1%}")

    def validate_stop_loss(self, entry_price: float, stop_loss: float,
                           direction: str = "LONG") -> RiskCheck:
        """Validate that stop loss is on the correct side of entry price.

        For LONG: stop_loss must be below entry_price.
        For SHORT: stop_loss must be above entry_price.
        """
        if direction == "LONG" and stop_loss >= entry_price:
            return RiskCheck(
                False,
                f"LONG stop loss {stop_loss:.2f} must be below entry {entry_price:.2f}",
            )
        if direction == "SHORT" and stop_loss <= entry_price:
            return RiskCheck(
                False,
                f"SHORT stop loss {stop_loss:.2f} must be above entry {entry_price:.2f}",
            )
        return RiskCheck(True, "Stop loss placement OK")

    def calculate_position_size(self, entry_price: float, stop_loss: float,
                                direction: str = "LONG") -> int:
        """Calculate optimal position size based on risk.

        Scales down during drawdowns to limit further damage:
        - 0-10% DD: full size
        - 10-15% DD: 75% size
        - 15-20% DD: 50% size
        - 20%+ DD: 25% size
        """
        # Validate stop loss is on the correct side
        sl_check = self.validate_stop_loss(entry_price, stop_loss, direction)
        if not sl_check.passed:
            return 0

        risk_per_share = abs(entry_price - stop_loss)
        if risk_per_share == 0:
            return 0

        max_risk = self.capital * self.settings.risk.max_risk_per_trade
        max_position_value = self.capital * self.settings.risk.max_single_stock

        # Drawdown-based scaling
        drawdown = ((self.peak_equity - self.capital) / self.peak_equity
                    if self.peak_equity > 0 else 0)
        if drawdown > 0.20:
            scale = 0.25
        elif drawdown > 0.15:
            scale = 0.50
        elif drawdown > 0.10:
            scale = 0.75
        else:
            scale = 1.0

        # Size based on risk (scaled)
        size_by_risk = int(max_risk / risk_per_share * scale)

        # Size based on max position value
        size_by_value = int(max_position_value / entry_price)

        return min(size_by_risk, size_by_value)

    def can_trade(self, tracker: PositionTracker, timeframe: str,
                  entry_price: float, stop_loss: float, quantity: int,
                  sector: Optional[str] = None) -> Tuple[bool, List[str]]:
        """Comprehensive pre-trade risk check."""
        checks = []
        failed = []

        # Daily drawdown
        check = self.check_daily_drawdown()
        if not check.passed:
            failed.append(check.reason)
        checks.append(check)

        # Position limit
        check = self.check_position_limit(tracker, timeframe)
        if not check.passed:
            failed.append(check.reason)
        checks.append(check)

        # Position size
        check = self.check_position_size(entry_price, stop_loss, quantity)
        if not check.passed:
            failed.append(check.reason)
        checks.append(check)

        # Sector exposure
        if sector:
            check = self.check_sector_exposure(sector, entry_price * quantity)
            if not check.passed:
                failed.append(check.reason)
            checks.append(check)

        # Portfolio heat
        check = self.check_portfolio_heat(tracker)
        if not check.passed:
            failed.append(check.reason)
        checks.append(check)

        return len(failed) == 0, failed
