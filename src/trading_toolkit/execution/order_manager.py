from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Callable, Dict, List, Literal, Optional

logger = logging.getLogger(__name__)


class OrderStatus(Enum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    FILLED = "filled"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


class OrderType(Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL = "SL"
    SL_M = "SL-M"


@dataclass
class Order:
    """Represents a trading order."""
    id: str
    symbol: str
    exchange: str
    transaction_type: Literal["BUY", "SELL"]
    order_type: OrderType
    quantity: int
    price: Optional[float] = None  # For LIMIT orders
    trigger_price: Optional[float] = None  # For SL orders

    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: int = 0
    average_price: float = 0.0

    broker_order_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)

    error_message: Optional[str] = None

    @property
    def is_complete(self) -> bool:
        return self.status in [OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED]

    @property
    def is_active(self) -> bool:
        return self.status in [OrderStatus.PENDING, OrderStatus.SUBMITTED, OrderStatus.PARTIAL]


@dataclass
class OrderResult:
    """Result of order placement."""
    success: bool
    order_id: Optional[str] = None
    broker_order_id: Optional[str] = None
    message: str = ""


class OrderManager:
    """Manages order lifecycle and execution."""

    def __init__(self, execute_callback: Optional[Callable] = None):
        self.orders: Dict[str, Order] = {}
        self.execute_callback = execute_callback  # For actual broker execution
        self._order_listeners: List[Callable] = []

    def generate_order_id(self) -> str:
        return f"ORD-{uuid.uuid4().hex[:8].upper()}"

    def create_market_order(self, symbol: str, transaction_type: str,
                           quantity: int, exchange: str = "NSE") -> Order:
        """Create a market order."""
        order = Order(
            id=self.generate_order_id(),
            symbol=symbol,
            exchange=exchange,
            transaction_type=transaction_type,
            order_type=OrderType.MARKET,
            quantity=quantity
        )
        self.orders[order.id] = order
        return order

    def create_limit_order(self, symbol: str, transaction_type: str,
                          quantity: int, price: float, exchange: str = "NSE") -> Order:
        """Create a limit order."""
        order = Order(
            id=self.generate_order_id(),
            symbol=symbol,
            exchange=exchange,
            transaction_type=transaction_type,
            order_type=OrderType.LIMIT,
            quantity=quantity,
            price=price
        )
        self.orders[order.id] = order
        return order

    def create_sl_order(self, symbol: str, transaction_type: str,
                       quantity: int, trigger_price: float,
                       price: Optional[float] = None, exchange: str = "NSE") -> Order:
        """Create a stop-loss order."""
        order_type = OrderType.SL if price else OrderType.SL_M
        order = Order(
            id=self.generate_order_id(),
            symbol=symbol,
            exchange=exchange,
            transaction_type=transaction_type,
            order_type=order_type,
            quantity=quantity,
            price=price,
            trigger_price=trigger_price
        )
        self.orders[order.id] = order
        return order

    def submit_order(self, order_id: str) -> OrderResult:
        """Submit order for execution."""
        if order_id not in self.orders:
            return OrderResult(False, message="Order not found")

        order = self.orders[order_id]

        if self.execute_callback:
            try:
                result = self.execute_callback(order)
                if result.get("success"):
                    order.status = OrderStatus.SUBMITTED
                    order.broker_order_id = result.get("order_id")
                    order.updated_at = datetime.now()
                    self._notify_listeners(order)
                    return OrderResult(True, order.id, order.broker_order_id, "Order submitted")
                else:
                    order.status = OrderStatus.REJECTED
                    order.error_message = result.get("message", "Unknown error")
                    order.updated_at = datetime.now()
                    return OrderResult(False, order.id, message=order.error_message)
            except Exception as e:
                order.status = OrderStatus.REJECTED
                order.error_message = str(e)
                return OrderResult(False, order.id, message=str(e))
        else:
            # Simulate order execution for paper trading
            order.status = OrderStatus.FILLED
            order.filled_quantity = order.quantity
            order.average_price = order.price or 0
            order.updated_at = datetime.now()
            self._notify_listeners(order)
            return OrderResult(True, order.id, message="Order filled (simulated)")

    def cancel_order(self, order_id: str) -> OrderResult:
        """Cancel a pending order."""
        if order_id not in self.orders:
            return OrderResult(False, message="Order not found")

        order = self.orders[order_id]
        if not order.is_active:
            return OrderResult(False, order_id, message="Order is not active")

        order.status = OrderStatus.CANCELLED
        order.updated_at = datetime.now()
        self._notify_listeners(order)
        return OrderResult(True, order_id, message="Order cancelled")

    def update_order_status(self, order_id: str, status: OrderStatus,
                           filled_quantity: int = 0, average_price: float = 0.0) -> None:
        """Update order status (called by broker callback)."""
        if order_id in self.orders:
            order = self.orders[order_id]
            order.status = status
            order.filled_quantity = filled_quantity
            order.average_price = average_price
            order.updated_at = datetime.now()
            self._notify_listeners(order)

    def get_order(self, order_id: str) -> Optional[Order]:
        return self.orders.get(order_id)

    def get_active_orders(self) -> List[Order]:
        return [o for o in self.orders.values() if o.is_active]

    def add_listener(self, callback: Callable) -> None:
        self._order_listeners.append(callback)

    def _notify_listeners(self, order: Order) -> None:
        for listener in self._order_listeners:
            try:
                listener(order)
            except Exception as e:
                logger.warning(
                    "Order listener failed for order %s (%s): %s",
                    order.id, order.symbol, e,
                )
