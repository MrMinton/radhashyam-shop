"""The customer's cart.

Kept in the session as {item_id (str): qty}. Only this module knows that shape:
views ask a Cart for quantities and contents and never touch the session key.
Items the owner has since made unavailable are left out of `contents()`.
"""
from dataclasses import dataclass
from decimal import Decimal

from .models import MenuItem

MAX_QTY = 99  # sanity limit per item, not a stock limit
SESSION_KEY = 'cart'


@dataclass
class CartContents:
    lines: list  # [{'item': MenuItem, 'qty': int, 'line_total': Decimal}], sorted by item name
    count: int
    total: Decimal


class Cart:
    def __init__(self, session):
        """`session` is request.session, or any dict (in tests)."""
        self.session = session

    def _stored(self):
        return self.session.get(SESSION_KEY, {})

    def qty(self, item):
        return self._stored().get(str(item.pk), 0)

    def change(self, item, delta):
        """Add `delta` (may be negative) to the item's quantity, kept within 0..MAX_QTY. Returns the new quantity."""
        stored = dict(self._stored())
        key = str(item.pk)
        qty = max(0, min(MAX_QTY, stored.get(key, 0) + delta))
        if qty:
            stored[key] = qty
        else:
            stored.pop(key, None)
        # Assign a new dict so Django's session notices the change.
        self.session[SESSION_KEY] = stored
        return qty

    def clear(self):
        self.session[SESSION_KEY] = {}

    def contents(self):
        """Lines for available items, with item count and total. One database query."""
        stored = self._stored()
        lines = []
        for item in MenuItem.objects.filter(available=True, pk__in=stored.keys()):
            qty = stored.get(str(item.pk), 0)
            if qty > 0:
                lines.append({'item': item, 'qty': qty, 'line_total': item.price * qty})
        return CartContents(
            lines=lines,
            count=sum(line['qty'] for line in lines),
            total=sum((line['line_total'] for line in lines), Decimal('0')),
        )
