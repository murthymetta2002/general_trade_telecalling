"""Order state machine (#18).

  DRAFT --read_back()--> READ_BACK(version) --confirm(evidence)--> CONFIRMED
    ^                        |
    +---- any edit ----------+            any state except CONFIRMED --cancel()--> CANCELLED

Every edit bumps `version`. Editing after a read-back returns the cart to DRAFT, so the retailer must
hear the corrected order in full again before confirming (CS17). The latest quantity always wins (CS04).
`confirm` only succeeds when the read-back covered the current version, explicit evidence of the
retailer's "yes" is supplied, and an optional re-validation (stock may have changed) passes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Literal

from pydantic import BaseModel, Field

Status = Literal["DRAFT", "READ_BACK", "CONFIRMED", "CANCELLED"]


class CartError(Exception):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details

    def as_dict(self) -> dict:
        return {"ok": False, "error": self.code, "message": self.message, **self.details}


class Change(BaseModel):
    version: int
    op: str
    sku_id: str | None = None
    qty: int | None = None
    note: str = ""
    at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))


# validator(sku_id, qty) -> None or raises CartError ; revalidator() -> list[CartError] for all lines
LineValidator = Callable[[str, int], None]


class Cart(BaseModel):
    retailer_id: str
    call_id: str
    lines: dict[str, int] = Field(default_factory=dict)   # sku_id -> quantity (selling units)
    version: int = 0
    status: Status = "DRAFT"
    read_back_version: int | None = None
    confirmation_evidence: str | None = None
    history: list[Change] = Field(default_factory=list)

    # ---------- edits
    def _edit(self, op: str, sku: str | None, qty: int | None, note: str = "") -> None:
        if self.status in ("CONFIRMED", "CANCELLED"):
            raise CartError("ORDER_CLOSED", f"Order is already {self.status.lower()}.")
        self.version += 1
        if self.status == "READ_BACK":
            self.status = "DRAFT"
            note = (note + " " if note else "") + "read-back invalidated"
        self.history.append(Change(version=self.version, op=op, sku_id=sku, qty=qty, note=note))

    def add(self, sku_id: str, qty: int, validate: LineValidator | None = None) -> None:
        """Add a line; if the SKU is already in the cart, its quantity is replaced (latest wins)."""
        self._check_qty(qty)
        if validate:
            validate(sku_id, qty)
        op = "update" if sku_id in self.lines else "add"
        self._edit(op, sku_id, qty)
        self.lines[sku_id] = qty

    def update(self, sku_id: str, qty: int, validate: LineValidator | None = None) -> None:
        if sku_id not in self.lines:
            raise CartError("NOT_IN_CART", "That item is not in the order yet.", sku_id=sku_id)
        if qty == 0:
            return self.remove(sku_id)
        self._check_qty(qty)
        if validate:
            validate(sku_id, qty)
        self._edit("update", sku_id, qty)
        self.lines[sku_id] = qty

    def replace(self, old_sku: str, new_sku: str, qty: int, validate: LineValidator | None = None) -> None:
        if old_sku not in self.lines:
            raise CartError("NOT_IN_CART", "That item is not in the order yet.", sku_id=old_sku)
        self._check_qty(qty)
        if validate:
            validate(new_sku, qty)
        self._edit("replace", new_sku, qty, note=f"replaces {old_sku}")
        del self.lines[old_sku]
        self.lines[new_sku] = qty

    def remove(self, sku_id: str) -> None:
        if sku_id not in self.lines:
            raise CartError("NOT_IN_CART", "That item is not in the order.", sku_id=sku_id)
        self._edit("remove", sku_id, None)
        del self.lines[sku_id]

    @staticmethod
    def _check_qty(qty: int) -> None:
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            raise CartError("INVALID_QUANTITY", "Quantity must be a whole number greater than zero.", qty=qty)

    # ---------- read-back / confirm / cancel
    def read_back(self) -> dict:
        if self.status in ("CONFIRMED", "CANCELLED"):
            raise CartError("ORDER_CLOSED", f"Order is already {self.status.lower()}.")
        if not self.lines:
            raise CartError("EMPTY_ORDER", "There is nothing in the order yet.")
        self.status = "READ_BACK"
        self.read_back_version = self.version
        self.history.append(Change(version=self.version, op="read_back"))
        return {"version": self.version, "lines": dict(self.lines)}

    def confirm(self, evidence: str, revalidate: Callable[[], list[CartError]] | None = None) -> None:
        if self.status != "READ_BACK" or self.read_back_version != self.version:
            raise CartError("READ_BACK_REQUIRED",
                            "Read back the complete current order and get the retailer's yes before confirming.")
        if not evidence or not evidence.strip():
            raise CartError("EXPLICIT_YES_REQUIRED", "Confirmation needs the retailer's explicit yes.")
        if revalidate:
            problems = revalidate()
            if problems:
                self.status = "DRAFT"
                self.history.append(Change(version=self.version, op="confirm_rejected",
                                           note="; ".join(p.message for p in problems)))
                raise CartError("REVALIDATION_FAILED", "Stock changed since the read-back.",
                                problems=[p.as_dict() for p in problems])
        self.status = "CONFIRMED"
        self.confirmation_evidence = evidence.strip()
        self.history.append(Change(version=self.version, op="confirm", note=evidence.strip()))

    def snapshot(self) -> tuple[str, int, dict[str, int]]:
        """(status, version, a copy of the lines) from one moment, for a reader on another thread (D-35).
        Every edit bumps `version`, so a read that saw the same version before and after is consistent."""
        for _ in range(10):
            version, status = self.version, self.status
            lines = dict(self.lines)
            if self.version == version and self.status == status:
                return status, version, lines
        return self.status, self.version, dict(self.lines)

    def cancel(self, reason: str = "") -> bool:
        """Cancel the order being built. Returns False when it was already cancelled (a no-op, no new history)."""
        if self.status == "CONFIRMED":
            raise CartError("ORDER_CLOSED", "Order is already confirmed.")
        if self.status == "CANCELLED":
            return False
        self.status = "CANCELLED"
        self.history.append(Change(version=self.version, op="cancel", note=reason))
        return True
