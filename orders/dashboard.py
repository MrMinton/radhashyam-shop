"""Owner dashboard: orders and prep totals for a pickup date."""
import datetime

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import MenuItemForm, PickupCutoffForm, PickupDateForm
from .models import MenuItem, Order, OrderItem, PickupDate
from .pickup import upcoming_pickup_dates


ALL = 'all'  # ?date=all shows every upcoming date (Orders tab only)


def default_date(today):
    """The next opened pickup date on or after today, or today if none is open."""
    upcoming = PickupDate.objects.filter(date__gte=today).values_list('date', flat=True).first()
    return upcoming or today


def parse_date(value, allow_all=False):
    """'YYYY-MM-DD' -> that date; 'all' -> None (if allowed); anything else -> default date."""
    if allow_all and value == ALL:
        return None
    try:
        return datetime.date.fromisoformat(value or '')
    except ValueError:
        return default_date(timezone.localdate())


def selected_date(request, allow_all=False):
    return parse_date(request.GET.get('date'), allow_all)


def order_counts(since):
    """{pickup_date: number of orders} for pickup dates on or after `since`."""
    return dict(
        Order.objects.filter(pickup_date__gte=since).values('pickup_date').annotate(n=Count('id'))
        .values_list('pickup_date', 'n')
    )


def date_choices(today, selected=None):
    """Upcoming opened dates and dates with orders, with order counts, for the date dropdown.

    Also includes today when nothing else is listed, and the selected date.
    """
    counts = order_counts(today)
    for day in PickupDate.objects.filter(date__gte=today).values_list('date', flat=True):
        counts.setdefault(day, 0)
    counts.setdefault(default_date(today), 0)
    if selected:
        counts.setdefault(selected, Order.objects.filter(pickup_date=selected).count())
    return [{'day': day, 'count': counts[day]} for day in sorted(counts)]


def prep_totals(day):
    """Total quantity per item across pending (not completed) orders for `day`."""
    return list(
        OrderItem.objects.filter(order__pickup_date=day, order__completed=False)
        .values('menu_item__name')
        .annotate(qty=Sum('quantity'))
        .order_by('menu_item__name')
    )


def order_list_context(day):
    """Orders grouped by pickup date. `day=None` means all upcoming dates."""
    if day is None:
        orders = Order.objects.filter(pickup_date__gte=timezone.localdate())
    else:
        orders = Order.objects.filter(pickup_date=day)
    orders = orders.order_by('pickup_date', 'created_at').prefetch_related('items__menu_item')

    groups = {}
    for order in orders:
        group = groups.setdefault(order.pickup_date, {'day': order.pickup_date, 'pending': [], 'completed': []})
        group['completed' if order.completed else 'pending'].append(order)
    if day is not None and day not in groups:
        groups[day] = {'day': day, 'pending': [], 'completed': []}

    return {
        'day': day,
        'date_param': ALL if day is None else day.isoformat(),
        'groups': list(groups.values()),
    }


@login_required
def orders_page(request):
    day = selected_date(request, allow_all=True)
    return render(request, 'orders/dashboard/orders.html', {
        **order_list_context(day),
        'choices': date_choices(timezone.localdate(), day),
        'show_all_option': True,
        'tab': 'orders',
    })


@login_required
def orders_list(request):
    """htmx partial, polled every 15s by the Orders tab."""
    day = selected_date(request, allow_all=True)
    return render(request, 'orders/dashboard/_order_list.html', order_list_context(day))


def order_list_response(request, order):
    """After a button press, re-show the same view she was on (one date or all)."""
    context = order_list_context(parse_date(request.POST.get('date') or order.pickup_date.isoformat(), allow_all=True))
    if not request.headers.get('HX-Request'):
        return redirect(f"{reverse('dash_orders')}?date={context['date_param']}")
    return render(request, 'orders/dashboard/_order_list.html', context)


@login_required
@require_POST
def toggle_completed(request, pk):
    order = get_object_or_404(Order, pk=pk)
    order.completed = not order.completed
    order.save(update_fields=['completed'])
    return order_list_response(request, order)


@login_required
@require_POST
def toggle_paid(request, pk):
    order = get_object_or_404(Order, pk=pk)
    order.paid = not order.paid
    order.save(update_fields=['paid'])
    return order_list_response(request, order)


@login_required
def prep_page(request):
    day = selected_date(request)
    return render(request, 'orders/dashboard/prep.html', {
        'day': day,
        'date_param': day.isoformat(),
        'choices': date_choices(timezone.localdate(), day),
        'totals': prep_totals(day),
        'tab': 'prep',
    })


@login_required
def menu_page(request):
    items = MenuItem.objects.order_by('-available', 'name')
    return render(request, 'orders/dashboard/menu.html', {'items': items, 'tab': 'menu'})


@login_required
def menu_edit(request, pk=None):
    """Add a new item (no pk) or edit an existing one."""
    item = get_object_or_404(MenuItem, pk=pk) if pk else None
    form = MenuItemForm(request.POST or None, request.FILES or None, instance=item)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return redirect('dash_menu')
    return render(request, 'orders/dashboard/menu_form.html', {'form': form, 'item': item, 'tab': 'menu'})


@login_required
def pickup_dates_page(request):
    form = PickupDateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return redirect('dash_pickup_dates')

    now = timezone.now()
    counts = order_counts(timezone.localtime(now).date())
    pickup_dates = upcoming_pickup_dates(now)
    for p in pickup_dates:
        p.order_count = counts.get(p.date, 0)
    return render(request, 'orders/dashboard/pickup_dates.html', {
        'form': form, 'pickup_dates': pickup_dates, 'tab': 'pickup_dates',
    })


@login_required
def pickup_date_edit(request, pk):
    """Change the cutoff of an opened date."""
    pickup_date = get_object_or_404(PickupDate, pk=pk)
    form = PickupCutoffForm(request.POST or None, instance=pickup_date)
    if request.method == 'POST' and form.is_valid():
        form.save()
        return redirect('dash_pickup_dates')
    return render(request, 'orders/dashboard/pickup_date_form.html', {
        'form': form, 'pickup_date': pickup_date, 'tab': 'pickup_dates',
    })


@login_required
@require_POST
def pickup_date_delete(request, pk):
    """Customers can no longer choose this date. Existing orders are kept."""
    get_object_or_404(PickupDate, pk=pk).delete()
    return redirect('dash_pickup_dates')
