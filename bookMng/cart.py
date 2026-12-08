from dataclasses import dataclass
from decimal import Decimal

from .models import CartItem


@dataclass(frozen=True)
class CartSummary:
    items: tuple[CartItem, ...]
    total: Decimal

    @property
    def item_count(self) -> int:
        return sum(item.quantity for item in self.items)


def get_cart_summary(user) -> CartSummary:
    """Read the current listings and prices for a signed-in user's cart."""
    items = tuple(
        CartItem.objects.filter(user=user).select_related("book__username").order_by("pk")
    )
    total = sum((item.subtotal for item in items), Decimal("0.00"))
    return CartSummary(items=items, total=total)
