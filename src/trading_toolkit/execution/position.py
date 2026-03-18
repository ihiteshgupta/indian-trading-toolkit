from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Dict, List, Literal, Optional


class PositionStatus(Enum):
    OPEN = "open"
    CLOSED = "closed"
    PARTIAL = "partial"


@dataclass
class Position:
    """Represents a trading position."""
    id: str
    symbol: str
    direction: Literal["LONG", "SHORT"]
    entry_price: float
    quantity: int
    entry_time: datetime
    timeframe: str

    stop_loss: float
    target_1: float
    target_2: float

    trailing_activated: bool = False
    original_stop_loss: Optional[float] = None
    high_water_mark: Optional[float] = None
    trail_factor: float = 1.0  # 1.0 = full risk distance, 0.75 = tighter trail

    status: PositionStatus = PositionStatus.OPEN
    exit_price: Optional[float] = None
    exit_time: Optional[datetime] = None
    exit_reason: Optional[str] = None

    realized_pnl: float = 0.0

    @property
    def unrealized_pnl(self) -> float:
        """Calculate unrealized P&L (needs current price)."""
        return 0.0  # Will be calculated with current price

    def calculate_pnl(self, current_price: float) -> float:
        """Calculate P&L at given price."""
        if self.direction == "LONG":
            return (current_price - self.entry_price) * self.quantity
        else:
            return (self.entry_price - current_price) * self.quantity

    def should_stop_loss(self, current_price: float) -> bool:
        """Check if stop loss is hit."""
        if self.direction == "LONG":
            return current_price <= self.stop_loss
        else:
            return current_price >= self.stop_loss

    def should_take_profit(self, current_price: float, target: int = 1) -> bool:
        """Check if target is hit."""
        target_price = self.target_1 if target == 1 else self.target_2
        if self.direction == "LONG":
            return current_price >= target_price
        else:
            return current_price <= target_price

    def activate_trailing_stop(self, current_price: float) -> None:
        """Activate trailing stop when target_1 is hit.

        Moves stop to breakeven initially, then trails the high-water mark
        at the original risk distance as price moves further in favor.
        """
        if not self.trailing_activated:
            self.original_stop_loss = self.stop_loss
            self.stop_loss = self.entry_price
            self.high_water_mark = current_price
            self.trailing_activated = True

    def update_trailing_stop(self, current_price: float) -> None:
        """Ratchet trailing stop up (longs) or down (shorts) as price moves.

        Uses trail_factor to control tightness: 1.0 = full risk distance,
        0.75 = tighter (locks in more profit but more prone to whipsaws).
        """
        if not self.trailing_activated:
            return
        trail_dist = abs(self.entry_price - self.original_stop_loss) * self.trail_factor
        if self.direction == "LONG":
            if current_price > self.high_water_mark:
                self.high_water_mark = current_price
                new_stop = self.high_water_mark - trail_dist
                if new_stop > self.stop_loss:
                    self.stop_loss = new_stop
        else:  # SHORT
            if current_price < self.high_water_mark:
                self.high_water_mark = current_price
                new_stop = self.high_water_mark + trail_dist
                if new_stop < self.stop_loss:
                    self.stop_loss = new_stop

    def close(self, exit_price: float, reason: str,
              timestamp: Optional[datetime] = None) -> None:
        """Close the position."""
        self.status = PositionStatus.CLOSED
        self.exit_price = exit_price
        self.exit_time = timestamp or datetime.now()
        self.exit_reason = reason
        self.realized_pnl = self.calculate_pnl(exit_price)


@dataclass
class PositionTracker:
    """Tracks all positions across pools."""

    positions: Dict[str, Position] = field(default_factory=dict)
    closed_positions: List[Position] = field(default_factory=list)
    _position_counter: int = 0

    def generate_id(self) -> str:
        self._position_counter += 1
        return f"POS-{self._position_counter:06d}"

    def open_position(self, symbol: str, direction: str, entry_price: float,
                      quantity: int, timeframe: str, stop_loss: float,
                      target_1: float, target_2: float,
                      timestamp: Optional[datetime] = None) -> Position:
        """Open a new position."""
        pos_id = self.generate_id()
        position = Position(
            id=pos_id,
            symbol=symbol,
            direction=direction,
            entry_price=entry_price,
            quantity=quantity,
            entry_time=timestamp or datetime.now(),
            timeframe=timeframe,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2
        )
        self.positions[pos_id] = position
        return position

    def close_position(self, pos_id: str, exit_price: float, reason: str,
                       timestamp: Optional[datetime] = None) -> Optional[Position]:
        """Close a position by ID."""
        if pos_id not in self.positions:
            return None

        position = self.positions.pop(pos_id)
        position.close(exit_price, reason, timestamp=timestamp)
        self.closed_positions.append(position)
        return position

    def get_open_positions(self, symbol: Optional[str] = None,
                           timeframe: Optional[str] = None) -> List[Position]:
        """Get open positions, optionally filtered."""
        positions = list(self.positions.values())
        if symbol:
            positions = [p for p in positions if p.symbol == symbol]
        if timeframe:
            positions = [p for p in positions if p.timeframe == timeframe]
        return positions

    def get_position_count(self, timeframe: Optional[str] = None) -> int:
        """Count open positions."""
        if timeframe:
            return len([p for p in self.positions.values() if p.timeframe == timeframe])
        return len(self.positions)

    def has_open_position(self, symbol: str) -> bool:
        """Check if there's already an open position for this symbol."""
        return any(p.symbol == symbol for p in self.positions.values())

    def check_stops_and_targets(
        self,
        prices: Dict[str, float],
        highs: Optional[Dict[str, float]] = None,
        lows: Optional[Dict[str, float]] = None,
        timestamp: Optional[datetime] = None,
    ) -> List[Position]:
        """Check all positions against current prices. Returns closed positions.

        Args:
            prices: Close prices per symbol.
            highs: Day high prices per symbol (for intraday target detection).
            lows: Day low prices per symbol (for intraday stop detection).
            timestamp: Simulation timestamp.
        """
        closed = []
        for pos_id, position in list(self.positions.items()):
            if position.symbol not in prices:
                continue

            current_price = prices[position.symbol]
            day_high = (highs or {}).get(position.symbol, current_price)
            day_low = (lows or {}).get(position.symbol, current_price)

            # Use favorable price for trailing stop ratchet
            favorable = day_high if position.direction == "LONG" else day_low
            position.update_trailing_stop(favorable)

            # Use adverse price for stop-loss detection
            adverse = day_low if position.direction == "LONG" else day_high

            if position.should_stop_loss(adverse):
                reason = "TRAILING_STOP" if position.trailing_activated else "STOP_LOSS"
                # Exit at the stop level, not the market extreme
                exit_price = position.stop_loss
                self.close_position(pos_id, exit_price, reason,
                                    timestamp=timestamp)
                closed.append(position)
            elif position.should_take_profit(favorable, target=2):
                # Exit at target_2 level
                self.close_position(pos_id, position.target_2, "TARGET_2",
                                    timestamp=timestamp)
                closed.append(position)
            elif position.should_take_profit(favorable, target=1):
                position.activate_trailing_stop(favorable)

        return closed
