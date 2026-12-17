"""Customer-facing pages: menu + cart, checkout, order confirmation."""
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_POST

from .cart import Cart
from .forms import CheckoutForm
from .models import MenuItem, Order, OrderItem
from .pickup import open_pickup_dates, upcoming_pickup_dates


def menu(request):
    cart = Cart(request.session)
    items = list(MenuItem.objects.filter(available=True))
    for item in items:
        item.qty = cart.qty(item)
    contents = cart.contents()
    now = timezone.now()
    return render(request, 'orders/menu.html', {
        'items': items,
        'open_dates': open_pickup_dates(now, upcoming_pickup_dates(now)),
        'count': contents.count,
        'total': contents.total,
    })


def item_sheet(request, pk):
    """htmx partial: the item details bottom sheet."""
    item = get_object_or_404(MenuItem, pk=pk, available=True)
    item.qty = Cart(request.session).qty(item)
    return render(request, 'orders/_item_sheet.html', {'item': item})


@require_POST
def cart_update(request):
    try:
        item_id = int(request.POST.get('item_id', ''))
        delta = int(request.POST.get('delta', ''))
    except ValueError:
        return redirect('menu')
    item = get_object_or_404(MenuItem, pk=item_id, available=True)

    cart = Cart(request.session)
    item.qty = cart.change(item, delta)

    if not request.headers.get('HX-Request'):
        return redirect('menu')
    contents = cart.contents()
    return render(request, 'orders/_cart_update.html', {
        'item': item,
        'count': contents.count,
        'total': contents.total,
    })


def checkout(request):
    cart = Cart(request.session)
    contents = cart.contents()
    lines = contents.lines
    if not lines:
        return redirect('menu')

    form = CheckoutForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            order = Order.objects.create(
                customer_name=form.cleaned_data['customer_name'],
                phone=form.cleaned_data['phone'],
                pickup_date=form.cleaned_data['pickup_date'],
            )
            OrderItem.objects.bulk_create([
                OrderItem(order=order, menu_item=line['item'], quantity=line['qty'], price=line['item'].price)
                for line in lines
            ])
        cart.clear()
        return redirect('order_detail', token=order.token)

    return render(request, 'orders/checkout.html', {
        'lines': lines,
        'total': contents.total,
        'form': form,
        'pickup_hours': settings.PICKUP_HOURS_TEXT,
    })


def order_detail(request, token):
    order = get_object_or_404(Order.objects.prefetch_related('items__menu_item'), token=token)
    lines = order.items.all()

    message = '\n'.join(
        [f'Hi! New order {order.number}', f'Name: {order.customer_name}',
         f'Pickup: {date_format(order.pickup_date, "l, j F")}', '']
        + [f'{line.quantity} x {line.menu_item.name} (RM {line.line_total:.2f})' for line in lines]
        + ['', f'Total: RM {order.total:.2f}']
    )
    whatsapp_url = f'https://wa.me/{settings.OWNER_WHATSAPP}?text={quote(message)}'

    return render(request, 'orders/order_detail.html', {
        'order': order,
        'lines': lines,
        'whatsapp_url': whatsapp_url,
        'pickup_hours': settings.PICKUP_HOURS_TEXT,
    })
