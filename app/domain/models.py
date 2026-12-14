"""Domain layer: plain immutable data, no I/O."""
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

INCOME_CATEGORIES = ["Room & Care Fee", "Deposit", "Meal Plan", "Therapy Package", "Donation", "Other Income"]
EXPENSE_CATEGORIES = ["Staff Salary", "Medication", "Food & Supplies", "Utilities", "Maintenance",
                      "Refund", "Transport", "Other Expense"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id() -> str:
    return uuid.uuid4().hex


class _Event:
    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VitalEvent(_Event):
    resident_id: int
    hr: int
    temp: float
    spo2: int
    sleep_hrs: float
    steps: int
    mood: int          # 1 (low) .. 5 (great)
    fluids_ml: int
    ts: str = field(default_factory=_now)
    event_id: str = field(default_factory=_id)   # idempotency key for sync


@dataclass(frozen=True)
class MedicationEvent(_Event):
    resident_id: int
    drug: str
    status: str        # GIVEN | REFUSED | MISSED
    ts: str = field(default_factory=_now)
    event_id: str = field(default_factory=_id)


@dataclass(frozen=True)
class StayEvent(_Event):
    resident_id: int
    action: str        # IN | OUT
    ts: str
    event_id: str = field(default_factory=_id)


@dataclass(frozen=True)
class LedgerEvent(_Event):
    resident_id: int | None    # None = centre-wide entry
    kind: str                  # INCOME | EXPENSE
    category: str
    description: str
    amount: float
    ts: str = field(default_factory=_now)
    receipt_no: str = ""
    event_id: str = field(default_factory=_id)


@dataclass(frozen=True)
class PointsEvent(_Event):
    resident_id: int
    points: int        # negative = redemption
    reason: str
    ts: str = field(default_factory=_now)
    event_id: str = field(default_factory=_id)


@dataclass(frozen=True)
class LocationEvent(_Event):
    resident_id: int
    zone: str
    lat: float
    lon: float
    accuracy: float | None
    source: str        # BEACON | GPS | MANUAL | PHOTO
    ts: str
    event_id: str = field(default_factory=_id)


@dataclass(frozen=True)
class PhotoEvent(_Event):
    resident_id: int
    caption: str
    zone: str
    lat: float
    lon: float
    image_b64: str
    thumb_b64: str
    ts: str
    mime: str = "image/jpeg"
    event_id: str = field(default_factory=_id)
