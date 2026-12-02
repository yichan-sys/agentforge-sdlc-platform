"""Sample car-rental booking service used as the target codebase for the SDLC pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict


SUPPORTED_CURRENCIES: Dict[str, float] = {
    "TWD": 1.0,
    "USD": 32.5,
    "JPY": 0.21,
}


@dataclass
class Booking:
    booking_id: str
    supplier_id: str
    pickup_city: str
    days: int
    daily_rate_twd: float
    currency: str = "TWD"
    idempotency_key: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def total_twd(self) -> float:
        return round(self.days * self.daily_rate_twd, 2)


class BookingService:
    def __init__(self) -> None:
        self._bookings: Dict[str, Booking] = {}
        self._idempotency_index: Dict[str, str] = {}

    def create_booking(
        self,
        booking_id: str,
        supplier_id: str,
        pickup_city: str,
        days: int,
        daily_rate_twd: float,
        idempotency_key: str = "",
    ) -> Booking:
        if days <= 0:
            raise ValueError("days must be positive")
        if idempotency_key and idempotency_key in self._idempotency_index:
            existing_id = self._idempotency_index[idempotency_key]
            return self._bookings[existing_id]

        booking = Booking(
            booking_id=booking_id,
            supplier_id=supplier_id,
            pickup_city=pickup_city,
            days=days,
            daily_rate_twd=daily_rate_twd,
            idempotency_key=idempotency_key,
        )
        self._bookings[booking_id] = booking
        if idempotency_key:
            self._idempotency_index[idempotency_key] = booking_id
        return booking

    def get_booking(self, booking_id: str) -> Booking | None:
        return self._bookings.get(booking_id)
