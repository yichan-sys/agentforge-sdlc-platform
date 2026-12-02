import unittest
from booking_service import BookingService


class TestBookingService(unittest.TestCase):
    def test_create_and_idempotency(self) -> None:
        svc = BookingService()
        b1 = svc.create_booking("bk-1", "sup-jp", "Tokyo", 3, 2500.0, idempotency_key="req-123")
        b2 = svc.create_booking("bk-2", "sup-jp", "Tokyo", 3, 2500.0, idempotency_key="req-123")
        self.assertEqual(b1.booking_id, b2.booking_id)
        self.assertEqual(b1.total_twd, 7500.0)


if __name__ == "__main__":
    unittest.main()
