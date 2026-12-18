"""Common 0.1 m² key for source quotes, transactions and historical checks."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def area_group(value: object) -> float:
    # Round the reported decimal, not the nearest binary floating-point value.
    try:
        area = Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError("invalid_area") from None
    if not area.is_finite() or area <= 0:
        raise ValueError("invalid_area")
    return float(area)


def area_hundredths(value: object) -> int:
    """Precision shared by the listing and sale feeds. This is not a floor plan ID."""
    try:
        area = Decimal(str(value))
        if area.is_finite() and Decimal("0.05") <= area <= 2000:
            return int((area * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        pass
    raise ValueError("invalid_area")
