"""Indian NSE equity transaction cost model (Zerodha fee structure, incl. CDSL DP charge)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CostBreakdown:
    turnover: float
    brokerage: float
    stt: float
    exchange_txn: float
    sebi_charges: float
    stamp_duty: float
    gst: float
    dp_charges: float = 0.0

    @property
    def total(self) -> float:
        return round(
            self.brokerage
            + self.stt
            + self.exchange_txn
            + self.sebi_charges
            + self.stamp_duty
            + self.gst
            + self.dp_charges,
            2,
        )


def calculate_nse_equity_cost(
    side: str,
    price: float,
    quantity: int,
    product_type: str = "CNC",
) -> CostBreakdown:
    """Compute realistic Zerodha NSE equity statutory, brokerage, and CDSL DP charges."""
    side_u = side.upper()
    prod_u = product_type.upper()
    if side_u not in ("BUY", "SELL"):
        raise ValueError(f"Unsupported side: {side}")
    if prod_u not in ("CNC", "MIS"):
        raise ValueError(f"Unsupported product_type: {product_type}")
    if price <= 0 or quantity <= 0:
        raise ValueError("price and quantity must be positive")

    turnover = price * quantity
    brokerage = 0.0 if prod_u == "CNC" else min(20.0, turnover * 0.0003)
    if prod_u == "CNC":
        stt = turnover * 0.001
    else:
        stt = turnover * 0.00025 if side_u == "SELL" else 0.0
    exchange_txn = turnover * 0.0000297
    sebi_charges = turnover * 0.000001
    stamp_duty = turnover * (0.00015 if prod_u == "CNC" else 0.00003) if side_u == "BUY" else 0.0
    gst = 0.18 * (brokerage + exchange_txn + sebi_charges)
    # Zerodha CDSL DP charge: ₹13.50 + 18% GST = ₹15.93 per CNC sell scrip
    dp_charges = 15.93 if (prod_u == "CNC" and side_u == "SELL") else 0.0

    return CostBreakdown(
        turnover=round(turnover, 2),
        brokerage=round(brokerage, 2),
        stt=round(stt, 2),
        exchange_txn=round(exchange_txn, 2),
        sebi_charges=round(sebi_charges, 4),
        stamp_duty=round(stamp_duty, 2),
        gst=round(gst, 2),
        dp_charges=round(dp_charges, 2),
    )
