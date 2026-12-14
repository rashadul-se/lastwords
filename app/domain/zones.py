"""Centre floor-plan zones (metres east/north of the centre point) + pure geometry helpers."""
import math
import random
from dataclasses import dataclass

OFFSITE = "Off-site"
_M_PER_DEG = 111_320.0


@dataclass(frozen=True)
class Zone:
    name: str
    dx: float
    dy: float
    radius: float
    restricted: bool = False


ZONES = (
    Zone("Lobby", 0, 0, 15), Zone("Dining Hall", 30, 10, 20), Zone("Garden", -40, 30, 30),
    Zone("Gym", 40, -25, 15), Zone("Activity Room", 10, 35, 15), Zone("Chapel", -30, -20, 12),
    Zone("Nurse Station", 0, -30, 10), Zone("Resident Wing", -10, 60, 35),
    Zone("Main Gate", 0, -80, 15, restricted=True),
)


def zone_names() -> list[str]:
    return [z.name for z in ZONES]


def restricted_names() -> list[str]:
    return [z.name for z in ZONES if z.restricted] + [OFFSITE]


def find_zone(name: str) -> Zone | None:
    return next((z for z in ZONES if z.name == name), None)


def zone_point(zone: Zone, lat0: float, lon0: float) -> tuple[float, float]:
    """A point inside the zone (jittered so map markers don't all stack)."""
    r, a = zone.radius * 0.5 * math.sqrt(random.random()), random.uniform(0, 2 * math.pi)
    dx, dy = zone.dx + r * math.cos(a), zone.dy + r * math.sin(a)
    return lat0 + dy / _M_PER_DEG, lon0 + dx / (_M_PER_DEG * math.cos(math.radians(lat0)))


def resolve_zone(lat: float, lon: float, lat0: float, lon0: float) -> str:
    """Nearest zone whose radius contains the GPS fix, else Off-site."""
    dy = (lat - lat0) * _M_PER_DEG
    dx = (lon - lon0) * _M_PER_DEG * math.cos(math.radians(lat0))
    best, best_d = None, float("inf")
    for z in ZONES:
        d = math.hypot(dx - z.dx, dy - z.dy)
        if d <= z.radius and d < best_d:
            best, best_d = z, d
    return best.name if best else OFFSITE
