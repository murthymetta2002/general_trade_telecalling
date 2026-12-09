"""Order-line validation (#19).

Checks on every add/update: SKU exists; quantity is a whole number >= MOQ; unit (if given) is the SKU's
selling unit; quantity <= available stock at the retailer's mapped distributor (C3).
Errors are CartError with a stable code and a short message the agent can say:
  UNKNOWN_SKU, INVALID_QUANTITY, BELOW_MOQ, UNIT_NEEDS_CLARIFICATION, UNKNOWN_UNIT,
  OUT_OF_STOCK{alternative}, EXCEEDS_STOCK{available}
"""
from __future__ import annotations

from gtt.brain.recommend import find_alternative
from gtt.data.repo import NotFound, Repo
from gtt.orders.cart import Cart, CartError

# Words that name a multi-unit container. The data has no conversion, so these always need clarification (CS07).
CONTAINER_WORDS = {"box", "boxes", "peti", "petis", "carton", "cartons", "case", "cases", "crate", "crates",
                   "dabba", "dabbe", "dibba", "outer", "outers", "bundle", "bundles"}

UNIT_SYNONYMS = {
    "piece": {"piece", "pieces", "pc", "pcs", "nag", "unit", "units", "bottle", "bottles", "packet", "packets",
              "pack", "packs", "jar", "jars", "tube", "tubes", "can", "cans", "tin", "tins"},
    "1-litre pack": {"1-litre pack", "pack", "packs", "packet", "packets", "pouch", "pouches", "bottle", "bottles",
                     "piece", "pieces", "unit", "units", "litre", "litres", "liter", "liters", "l", "ltr"},
    "5-litre pack": {"5-litre pack", "pack", "packs", "can", "cans", "tin", "tins", "jar", "jars", "piece",
                     "pieces", "unit", "units"},
    "sachet": {"sachet", "sachets", "packet", "packets", "pouch", "pouches", "piece", "pieces", "unit", "units"},
}


def check_unit(selling_unit: str, unit: str | None) -> None:
    if unit is None:
        return
    u = unit.strip().lower()
    if u in CONTAINER_WORDS:
        raise CartError("UNIT_NEEDS_CLARIFICATION",
                        f"How many pieces are in one {u}? Or tell me the number of {selling_unit}s.",
                        unit=u, selling_unit=selling_unit)
    if u not in UNIT_SYNONYMS.get(selling_unit, {selling_unit}):
        raise CartError("UNKNOWN_UNIT", f"This item is sold per {selling_unit}. How many {selling_unit}s?",
                        unit=u, selling_unit=selling_unit)


def validate_line(repo: Repo, retailer_id: str, sku_id: str, qty: int, unit: str | None = None) -> None:
    try:
        product = repo.get_product(sku_id)
    except NotFound:
        raise CartError("UNKNOWN_SKU", "I could not find that product.", sku_id=sku_id) from None
    check_unit(product.selling_unit, unit)
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise CartError("INVALID_QUANTITY", "Quantity must be a whole number greater than zero.", qty=qty)
    if qty < product.moq_units:
        raise CartError("BELOW_MOQ", f"The minimum order is {product.moq_units}.", moq=product.moq_units)
    stock = repo.get_stock(retailer_id, sku_id)
    if stock.available_units == 0:
        alt = find_alternative(repo, retailer_id, product)
        details = {"sku_id": sku_id, "product": product.display_name}
        msg = f"{product.display_name} is out of stock at your distributor right now."
        if alt:
            details.update(alternative_sku_id=alt[0].sku_id, alternative=alt[0].display_name,
                           alternative_available=alt[1].available_units)
            msg += f" {alt[0].display_name} is available."
        raise CartError("OUT_OF_STOCK", msg, **details)
    if qty > stock.available_units:
        raise CartError("EXCEEDS_STOCK",
                        f"Only {stock.available_units} of {product.display_name} are available right now.",
                        sku_id=sku_id, product=product.display_name, requested=qty,
                        available=stock.available_units)


def make_validator(repo: Repo, retailer_id: str):
    return lambda sku_id, qty: validate_line(repo, retailer_id, sku_id, qty)


def make_revalidator(repo: Repo, retailer_id: str, cart: Cart):
    def revalidate() -> list[CartError]:
        problems = []
        for sku, qty in cart.lines.items():
            try:
                validate_line(repo, retailer_id, sku, qty)
            except CartError as e:
                problems.append(e)
        return problems
    return revalidate
