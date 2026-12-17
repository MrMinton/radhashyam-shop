import datetime
import io
import re
import shutil
import tempfile
from collections import namedtuple
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .cart import MAX_QTY, Cart
from .dashboard import date_choices, default_date, prep_totals
from .forms import CheckoutForm, PickupCutoffForm, PickupDateForm
from .models import MenuItem, Order, OrderItem, PickupDate
from .pickup import (
    cutoff_label, end_of_day, is_closed, is_open_pickup_date, open_pickup_dates, upcoming_pickup_dates,
)

# Fixed reference dates (Asia/Kuala_Lumpur).
MON = datetime.date(2026, 11, 23)
FRI = datetime.date(2026, 11, 27)
SAT = datetime.date(2026, 11, 28)
SUN = datetime.date(2026, 11, 29)
NEXT_SAT = datetime.date(2026, 12, 5)

Opened = namedtuple('Opened', 'date cutoff')  # stands in for PickupDate in pure tests


def kl(day, hour, minute=0):
    """An aware datetime in the project's time zone (Asia/Kuala_Lumpur)."""
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


def local_input(dt):
    """Format a datetime the way the browser's datetime-local input sends it."""
    return timezone.localtime(dt).strftime('%Y-%m-%dT%H:%M')


def open_soon(days_ahead=3):
    """Create a PickupDate a few days from the real today, open for orders right now."""
    day = timezone.localdate() + datetime.timedelta(days=days_ahead)
    return PickupDate.objects.create(date=day, cutoff=kl(day - datetime.timedelta(days=1), 21))


def make_order(day, lines, completed=False):
    """lines: list of (menu_item, quantity). Uses each item's current price."""
    order = Order.objects.create(customer_name='Test', phone='0123456789', pickup_date=day, completed=completed)
    for item, qty in lines:
        OrderItem.objects.create(order=order, menu_item=item, quantity=qty, price=item.price)
    return order


def login_owner(client):
    User.objects.create_user('owner', password='pw')
    client.login(username='owner', password='pw')


def image_upload(size=(3000, 2000), fmt='JPEG', name='photo.jpg', **save_kwargs):
    """An uploaded image file, as a browser would send it."""
    buf = io.BytesIO()
    Image.new('RGB', size, (200, 120, 40)).save(buf, fmt, **save_kwargs)
    return SimpleUploadedFile(name, buf.getvalue(), content_type=f'image/{fmt.lower()}')


def truncated_upload():
    """A JPEG cut off halfway, like an upload that didn't finish."""
    buf = io.BytesIO()
    Image.effect_noise((800, 600), 50).convert('RGB').save(buf, 'JPEG')
    return SimpleUploadedFile('cut.jpg', buf.getvalue()[:buf.tell() // 2], content_type='image/jpeg')


def stored_image(item):
    """Open an item's stored photo with Pillow."""
    item.refresh_from_db()
    with item.photo.open('rb') as f:
        img = Image.open(io.BytesIO(f.read()))
        img.load()
    return img


def is_processed_name(name):
    """Written out here, not imported, so the tests check the naming rule independently."""
    return re.fullmatch(r'menu/[0-9a-f]{32}\.webp', name) is not None


class TempMediaMixin:
    """Each test gets its own empty media folder, so real uploads are never touched."""

    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        self.enterContext(override_settings(MEDIA_ROOT=media))


class PickupRuleTests(SimpleTestCase):
    sat = Opened(SAT, kl(FRI, 21))       # Sat pickup, closes Fri 9pm
    sun = Opened(SUN, kl(SUN, 10))       # same-day cutoff: Sun pickup, closes Sun 10am
    wed = Opened(datetime.date(2026, 12, 2), kl(datetime.date(2026, 12, 1), 18))  # a weekday

    def test_open_before_cutoff_closed_at_cutoff(self):
        self.assertEqual(open_pickup_dates(kl(FRI, 20, 59), [self.sat]), [self.sat])
        self.assertEqual(open_pickup_dates(kl(FRI, 21, 0), [self.sat]), [])

    def test_same_day_cutoff(self):
        self.assertTrue(is_open_pickup_date(SUN, kl(SUN, 9, 59), [self.sun]))
        self.assertFalse(is_open_pickup_date(SUN, kl(SUN, 10, 0), [self.sun]))

    def test_any_weekday_can_be_opened(self):
        self.assertTrue(is_open_pickup_date(self.wed.date, kl(MON, 10), [self.wed]))

    def test_unopened_date_rejected(self):
        self.assertFalse(is_open_pickup_date(FRI, kl(MON, 10), [self.sat, self.sun]))

    def test_past_date_excluded_even_with_late_cutoff(self):
        odd = Opened(MON, kl(NEXT_SAT, 0))  # bad data: cutoff after the day
        self.assertEqual(open_pickup_dates(kl(FRI, 10), [odd]), [])

    def test_sorted_by_date(self):
        self.assertEqual(open_pickup_dates(kl(MON, 10), [self.wed, self.sun, self.sat]), [self.sat, self.sun, self.wed])

    def test_uses_local_time_not_utc(self):
        utc_now = kl(FRI, 21, 0).astimezone(datetime.timezone.utc)
        self.assertEqual(open_pickup_dates(utc_now, [self.sat]), [])

    def test_closed_from_cutoff_onwards(self):
        self.assertFalse(is_closed(self.sat, kl(FRI, 20, 59)))
        self.assertTrue(is_closed(self.sat, kl(FRI, 21, 0)))

    def test_cutoff_label(self):
        self.assertEqual(cutoff_label(kl(FRI, 21)), 'Fri 27 Nov, 9:00pm')
        self.assertEqual(cutoff_label(kl(SUN, 10, 30)), 'Sun 29 Nov, 10:30am')


class UpcomingPickupDatesTests(TestCase):
    def test_upcoming_dates_carry_label_and_closed_flag(self):
        past = PickupDate.objects.create(date=MON, cutoff=kl(MON - datetime.timedelta(days=1), 21))
        closed = PickupDate.objects.create(date=SAT, cutoff=kl(FRI, 21))
        still_open = PickupDate.objects.create(date=SUN, cutoff=kl(SUN, 10))

        upcoming = upcoming_pickup_dates(kl(SAT, 9))

        self.assertEqual([p.pk for p in upcoming], [closed.pk, still_open.pk])
        self.assertNotIn(past.pk, [p.pk for p in upcoming])
        self.assertEqual([p.is_closed for p in upcoming], [True, False])
        self.assertEqual(upcoming[1].cutoff_text, 'Sun 29 Nov, 10:00am')


class PickupDateFormTests(TestCase):
    def setUp(self):
        self.day = timezone.localdate() + datetime.timedelta(days=3)

    def form(self, day, cutoff):
        return PickupDateForm({'date': day.isoformat(), 'cutoff': local_input(cutoff)})

    def test_valid(self):
        form = self.form(self.day, kl(self.day - datetime.timedelta(days=1), 21))
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertEqual(PickupDate.objects.get().cutoff, kl(self.day - datetime.timedelta(days=1), 21))

    def test_cutoff_required(self):
        self.assertFalse(PickupDateForm({'date': self.day.isoformat()}).is_valid())

    def test_same_day_cutoff_allowed_until_end_of_day(self):
        self.assertTrue(self.form(self.day, kl(self.day, 23, 59)).is_valid())
        self.assertFalse(self.form(self.day, end_of_day(self.day)).is_valid())

    def test_past_cutoff_rejected(self):
        form = self.form(self.day, timezone.now() - datetime.timedelta(hours=1))
        self.assertIn('cutoff', form.errors)

    def test_past_date_rejected(self):
        past = timezone.localdate() - datetime.timedelta(days=1)
        self.assertIn('date', self.form(past, kl(self.day, 9)).errors)

    def test_duplicate_date_rejected(self):
        open_soon(3)
        self.assertIn('date', self.form(self.day, kl(self.day, 9)).errors)

    def test_cutoff_form_changes_only_cutoff(self):
        pickup = open_soon(3)
        new_cutoff = kl(self.day, 8)
        form = PickupCutoffForm({'cutoff': local_input(new_cutoff), 'date': '2030-01-01'}, instance=pickup)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        pickup.refresh_from_db()
        self.assertEqual((pickup.date, pickup.cutoff), (self.day, new_cutoff))

    def test_cutoff_form_checks_end_of_day(self):
        pickup = open_soon(3)
        form = PickupCutoffForm({'cutoff': local_input(end_of_day(self.day))}, instance=pickup)
        self.assertFalse(form.is_valid())


class CheckoutFormTests(TestCase):
    """The pickup date is validated on the server, whatever the browser sends."""

    def setUp(self):
        PickupDate.objects.create(date=SAT, cutoff=kl(FRI, 21))

    def form(self, day, now):
        data = {'customer_name': 'Aisha', 'phone': '012-345 6789', 'pickup_date': day.isoformat()}
        return CheckoutForm(data, now=now)

    def test_open_date_accepted(self):
        self.assertTrue(self.form(SAT, kl(MON, 10)).is_valid())

    def test_date_past_cutoff_rejected(self):
        form = self.form(SAT, kl(FRI, 21, 0))
        self.assertFalse(form.is_valid())
        self.assertIn('pickup_date', form.errors)

    def test_unopened_date_rejected(self):
        self.assertFalse(self.form(SUN, kl(MON, 10)).is_valid())

    def test_dropdown_shows_cutoff(self):
        form = CheckoutForm(now=kl(MON, 10))
        self.assertIn(('2026-11-28', 'Saturday, 28 November (order by Fri 27 Nov, 9:00pm)'),
                      form.fields['pickup_date'].widget.choices)


class CheckoutViewTests(TestCase):
    def setUp(self):
        self.item = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('5.50'))
        self.pickup = open_soon()
        self.client.post(reverse('cart_update'), {'item_id': self.item.pk, 'delta': 1})
        self.client.post(reverse('cart_update'), {'item_id': self.item.pk, 'delta': 1})

    def post_checkout(self, day):
        return self.client.post(reverse('checkout'), {
            'customer_name': 'Aisha', 'phone': '0123456789', 'pickup_date': day.isoformat(),
        })

    def test_order_created_with_price_at_order_time(self):
        response = self.post_checkout(self.pickup.date)
        order = Order.objects.get()
        self.assertRedirects(response, reverse('order_detail', args=[order.token]))
        line = order.items.get()
        self.assertEqual((line.quantity, line.price), (2, Decimal('5.50')))
        self.assertEqual(order.total, Decimal('11.00'))

        # Later price changes don't affect the stored order.
        self.item.price = Decimal('7.00')
        self.item.save()
        self.assertEqual(Order.objects.get().total, Decimal('11.00'))

    def test_unopened_date_posted_directly_is_rejected(self):
        response = self.post_checkout(self.pickup.date + datetime.timedelta(days=1))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_date_after_cutoff_posted_directly_is_rejected(self):
        self.pickup.cutoff = timezone.now() - datetime.timedelta(minutes=1)
        self.pickup.save()
        self.post_checkout(self.pickup.date)
        self.assertFalse(Order.objects.exists())

    def test_confirmation_page_has_number_and_whatsapp_link(self):
        self.post_checkout(self.pickup.date)
        order = Order.objects.get()
        response = self.client.get(reverse('order_detail', args=[order.token]))
        self.assertContains(response, order.number)
        self.assertContains(response, 'https://wa.me/')

    def test_menu_lists_open_dates(self):
        response = self.client.get(reverse('menu'))
        self.assertEqual(response.context['open_dates'], [self.pickup])
        PickupDate.objects.all().delete()
        self.assertContains(self.client.get(reverse('menu')), 'No pickup dates open right now')


class PrepTotalsTests(TestCase):
    def setUp(self):
        self.nasi = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'))
        self.bun = MenuItem.objects.create(name='Bun', price=Decimal('2.50'))

    def totals(self, day):
        return {row['menu_item__name']: row['qty'] for row in prep_totals(day)}

    def test_sums_same_item_across_orders(self):
        make_order(SAT, [(self.nasi, 2), (self.bun, 1)])
        make_order(SAT, [(self.nasi, 3)])
        self.assertEqual(self.totals(SAT), {'Nasi Lemak': 5, 'Bun': 1})

    def test_excludes_completed_orders(self):
        make_order(SAT, [(self.nasi, 2)])
        make_order(SAT, [(self.nasi, 4), (self.bun, 6)], completed=True)
        self.assertEqual(self.totals(SAT), {'Nasi Lemak': 2})

    def test_excludes_other_dates(self):
        make_order(SAT, [(self.nasi, 2)])
        make_order(SUN, [(self.nasi, 7)])
        self.assertEqual(self.totals(SAT), {'Nasi Lemak': 2})
        self.assertEqual(self.totals(SUN), {'Nasi Lemak': 7})

    def test_unaffected_by_menu_changes(self):
        make_order(SAT, [(self.nasi, 2)])
        self.nasi.price = Decimal('9.00')
        self.nasi.available = False
        self.nasi.save()
        self.assertEqual(self.totals(SAT), {'Nasi Lemak': 2})

    def test_empty_day(self):
        self.assertEqual(prep_totals(SAT), [])

    def test_sorted_by_name(self):
        make_order(SAT, [(self.nasi, 1), (self.bun, 1)])
        self.assertEqual([row['menu_item__name'] for row in prep_totals(SAT)], ['Bun', 'Nasi Lemak'])


class DashboardTests(TestCase):
    def setUp(self):
        self.item = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'))
        self.order = make_order(SAT, [(self.item, 2)])

    def test_requires_login(self):
        for name in ['dash_orders', 'dash_orders_list', 'dash_prep', 'dash_menu', 'dash_pickup_dates']:
            response = self.client.get(reverse(name))
            self.assertRedirects(response, f"{reverse('login')}?next={reverse(name)}")
        response = self.client.post(reverse('dash_toggle_paid', args=[self.order.pk]))
        self.assertEqual(response.status_code, 302)
        self.order.refresh_from_db()
        self.assertFalse(self.order.paid)

    def test_toggles(self):
        login_owner(self.client)
        self.client.post(reverse('dash_toggle_paid', args=[self.order.pk]))
        self.client.post(reverse('dash_toggle_completed', args=[self.order.pk]))
        self.order.refresh_from_db()
        self.assertTrue(self.order.paid)
        self.assertTrue(self.order.completed)

        response = self.client.get(reverse('dash_orders') + f'?date={SAT.isoformat()}')
        self.assertContains(response, self.order.number)

    def test_default_date_is_next_opened_date(self):
        self.assertEqual(default_date(MON), MON)  # nothing opened: today
        PickupDate.objects.create(date=SUN, cutoff=kl(SAT, 21))
        PickupDate.objects.create(date=NEXT_SAT, cutoff=kl(FRI, 21))
        self.assertEqual(default_date(MON), SUN)
        self.assertEqual(default_date(SUN + datetime.timedelta(days=1)), NEXT_SAT)


class MenuPageTests(TestCase):
    def setUp(self):
        login_owner(self.client)

    def test_add_and_edit_menu_item(self):
        self.client.post(reverse('dash_menu_new'), {'name': 'Curry Puff', 'price': '1.80', 'available': 'on'})
        item = MenuItem.objects.get()
        self.assertEqual((item.price, item.available), (Decimal('1.80'), True))

        # Unchecked checkbox = not available.
        self.client.post(reverse('dash_menu_edit', args=[item.pk]), {'name': 'Curry Puff', 'price': '2.00'})
        item.refresh_from_db()
        self.assertEqual((item.price, item.available), (Decimal('2.00'), False))
        self.assertNotContains(self.client.get(reverse('menu')), 'Curry Puff')

    def test_price_must_be_positive(self):
        response = self.client.post(reverse('dash_menu_new'), {'name': 'Free', 'price': '0'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MenuItem.objects.exists())


class PickupDatesPageTests(TestCase):
    def setUp(self):
        login_owner(self.client)
        self.day = timezone.localdate() + datetime.timedelta(days=3)

    def test_open_edit_and_remove(self):
        cutoff = kl(self.day - datetime.timedelta(days=1), 21)
        self.client.post(reverse('dash_pickup_dates'), {'date': self.day.isoformat(), 'cutoff': local_input(cutoff)})
        pickup = PickupDate.objects.get()
        self.assertIn(pickup, CheckoutForm().open_dates)

        new_cutoff = kl(self.day, 9)
        self.client.post(reverse('dash_pickup_date_edit', args=[pickup.pk]), {'cutoff': local_input(new_cutoff)})
        pickup.refresh_from_db()
        self.assertEqual(pickup.cutoff, new_cutoff)

        self.client.post(reverse('dash_pickup_date_delete', args=[pickup.pk]))
        self.assertFalse(PickupDate.objects.exists())
        self.assertEqual(CheckoutForm().open_dates, [])

    def test_removing_date_keeps_its_orders(self):
        pickup = open_soon(3)
        order = make_order(pickup.date, [(MenuItem.objects.create(name='Bun', price=Decimal('2')), 1)])
        self.client.post(reverse('dash_pickup_date_delete', args=[pickup.pk]))
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())
        response = self.client.get(reverse('dash_orders') + f'?date={pickup.date.isoformat()}')
        self.assertContains(response, order.number)

    def test_list_shows_order_count_and_closed_badge(self):
        pickup = open_soon(3)
        make_order(pickup.date, [(MenuItem.objects.create(name='Bun', price=Decimal('2')), 1)])
        closed = PickupDate.objects.create(
            date=self.day + datetime.timedelta(days=1), cutoff=timezone.now() - datetime.timedelta(minutes=1),
        )
        response = self.client.get(reverse('dash_pickup_dates'))
        rows = {p.pk: p for p in response.context['pickup_dates']}
        self.assertEqual((rows[pickup.pk].order_count, rows[pickup.pk].is_closed), (1, False))
        self.assertTrue(rows[closed.pk].is_closed)
        self.assertContains(response, 'Orders closed')


class DateChoicesTests(TestCase):
    def setUp(self):
        self.item = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'))

    def test_counts_dates_with_orders_and_opened_dates_and_skips_past(self):
        PickupDate.objects.create(date=SAT, cutoff=kl(FRI, 21))  # opened, no orders
        make_order(MON - datetime.timedelta(days=2), [(self.item, 1)])  # past
        make_order(SUN, [(self.item, 1)])
        make_order(SUN, [(self.item, 1)], completed=True)
        make_order(NEXT_SAT, [(self.item, 1)])
        self.assertEqual(date_choices(MON), [
            {'day': SAT, 'count': 0},
            {'day': SUN, 'count': 2},
            {'day': NEXT_SAT, 'count': 1},
        ])

    def test_nothing_opened_lists_today(self):
        self.assertEqual(date_choices(MON), [{'day': MON, 'count': 0}])

    def test_includes_selected_past_date(self):
        past = MON - datetime.timedelta(days=2)
        make_order(past, [(self.item, 1)])
        self.assertEqual(date_choices(MON, selected=past)[0], {'day': past, 'count': 1})


class AllUpcomingOrdersTests(TestCase):
    def setUp(self):
        login_owner(self.client)
        item = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'))
        today = timezone.localdate()
        self.day1 = open_soon(3).date
        self.day2 = self.day1 + datetime.timedelta(days=7)
        self.order1 = make_order(self.day1, [(item, 1)])
        self.order2 = make_order(self.day2, [(item, 1)], completed=True)
        self.past = make_order(today - datetime.timedelta(days=7), [(item, 1)])

    def test_all_view_groups_upcoming_dates_and_skips_past(self):
        response = self.client.get(reverse('dash_orders') + '?date=all')
        groups = response.context['groups']
        self.assertEqual([g['day'] for g in groups], [self.day1, self.day2])
        self.assertEqual((groups[0]['pending'], groups[0]['completed']), ([self.order1], []))
        self.assertEqual((groups[1]['pending'], groups[1]['completed']), ([], [self.order2]))
        self.assertNotContains(response, self.past.number)

    def test_toggle_in_all_view_returns_all_view(self):
        response = self.client.post(
            reverse('dash_toggle_paid', args=[self.order1.pk]), {'date': 'all'}, headers={'HX-Request': 'true'},
        )
        self.assertContains(response, self.order1.number)
        self.assertContains(response, self.order2.number)

    def test_toggle_in_single_date_view_stays_on_that_date(self):
        response = self.client.post(
            reverse('dash_toggle_paid', args=[self.order1.pk]),
            {'date': self.day1.isoformat()}, headers={'HX-Request': 'true'},
        )
        self.assertContains(response, self.order1.number)
        self.assertNotContains(response, self.order2.number)

    def test_prep_ignores_all(self):
        response = self.client.get(reverse('dash_prep') + '?date=all')
        self.assertEqual(response.context['day'], self.day1)
        self.assertNotContains(response, 'All upcoming dates')


Item = namedtuple('Item', 'pk')  # stands in for MenuItem where only the id matters


class CartTests(SimpleTestCase):
    """The cart's rules, exercised with a plain dict as the session."""

    def setUp(self):
        self.session = {}
        self.cart = Cart(self.session)
        self.a, self.b = Item(1), Item(2)

    def test_empty(self):
        self.assertEqual(self.cart.qty(self.a), 0)

    def test_change_adds_and_subtracts(self):
        self.assertEqual(self.cart.change(self.a, 2), 2)
        self.assertEqual(self.cart.change(self.a, -1), 1)
        self.assertEqual(self.cart.qty(self.a), 1)
        self.assertEqual(self.cart.qty(self.b), 0)

    def test_never_below_zero_and_zero_is_removed(self):
        self.cart.change(self.a, 1)
        self.assertEqual(self.cart.change(self.a, -5), 0)
        self.assertEqual(self.session['cart'], {})

    def test_capped_at_max(self):
        self.assertEqual(self.cart.change(self.a, MAX_QTY + 10), MAX_QTY)

    def test_stored_in_session_by_item_id(self):
        self.cart.change(self.a, 3)
        self.assertEqual(self.session, {'cart': {'1': 3}})
        self.assertEqual(Cart(self.session).qty(self.a), 3)  # survives to the next request

    def test_clear(self):
        self.cart.change(self.a, 3)
        self.cart.clear()
        self.assertEqual(self.cart.qty(self.a), 0)


class CartContentsTests(TestCase):
    def test_lines_count_and_total_skip_unavailable_items(self):
        nasi = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'))
        kuih = MenuItem.objects.create(name='Kuih', price=Decimal('1.50'))
        gone = MenuItem.objects.create(name='Gone', price=Decimal('9.00'), available=False)
        cart = Cart({})
        cart.change(nasi, 2)
        cart.change(kuih, 3)
        cart.session['cart'][str(gone.pk)] = 1  # was in the cart before the owner hid it

        contents = cart.contents()

        self.assertEqual([(line['item'], line['qty']) for line in contents.lines], [(kuih, 3), (nasi, 2)])
        self.assertEqual(contents.count, 5)
        self.assertEqual(contents.total, Decimal('16.50'))

    def test_empty(self):
        contents = Cart({}).contents()
        self.assertEqual((contents.lines, contents.count, contents.total), ([], 0, Decimal('0')))


class ShopMenuTests(TestCase):
    def setUp(self):
        self.item = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'),
                                            description='Coconut rice, sambal, peanuts')

    def test_menu_shows_description_and_shop_name(self):
        response = self.client.get(reverse('menu'))
        self.assertContains(response, 'Coconut rice, sambal, peanuts')
        self.assertContains(response, 'class="shop-name"')

    def test_item_sheet(self):
        response = self.client.get(reverse('item_sheet', args=[self.item.pk]))
        self.assertContains(response, 'Coconut rice, sambal, peanuts')
        self.assertContains(response, f'id="sheet-qty-{self.item.pk}"')

        self.item.available = False
        self.item.save()
        self.assertEqual(self.client.get(reverse('item_sheet', args=[self.item.pk])).status_code, 404)

    def test_htmx_cart_update_returns_all_oob_fragments(self):
        response = self.client.post(reverse('cart_update'), {'item_id': self.item.pk, 'delta': 1},
                                    headers={'HX-Request': 'true'})
        html = response.content.decode()
        for fragment in [f'id="row-qty-{self.item.pk}"', f'id="sheet-qty-{self.item.pk}"', 'id="cart-bar"']:
            self.assertIn(fragment, html)
        self.assertEqual(html.count('hx-swap-oob="true"'), 3)
        self.assertIn('RM 6.00', html)

    def test_cart_update_without_js_redirects(self):
        response = self.client.post(reverse('cart_update'), {'item_id': self.item.pk, 'delta': 1})
        self.assertRedirects(response, reverse('menu'))
        self.assertEqual(self.client.session['cart'], {str(self.item.pk): 1})


class ShopCheckoutPageTests(TestCase):
    def setUp(self):
        self.item = MenuItem.objects.create(name='Nasi Lemak', price=Decimal('6.00'))
        self.client.post(reverse('cart_update'), {'item_id': self.item.pk, 'delta': 1})
        self.first = open_soon(3)

    def test_radio_card_per_open_date(self):
        second = open_soon(4)
        response = self.client.get(reverse('checkout'))
        html = response.content.decode()
        self.assertEqual(html.count('name="pickup_date"'), 2)
        self.assertIn(f'value="{self.first.date.isoformat()}"', html)
        self.assertIn(f'value="{second.date.isoformat()}"', html)
        self.assertNotIn('checked', html)  # two choices: customer must pick one

    def test_single_open_date_is_preselected(self):
        self.assertContains(self.client.get(reverse('checkout')), 'checked')

    def test_missing_date_shows_error_and_keeps_details(self):
        open_soon(4)
        response = self.client.post(reverse('checkout'), {'customer_name': 'Aisha', 'phone': '0123456789'})
        self.assertContains(response, 'Please choose a pickup date.')
        self.assertContains(response, 'value="Aisha"')
        self.assertFalse(Order.objects.exists())

    def test_no_open_dates_hides_place_order(self):
        PickupDate.objects.all().delete()
        response = self.client.get(reverse('checkout'))
        self.assertContains(response, 'No pickup dates are open right now')
        self.assertNotContains(response, 'Place order')

    def test_receipt_has_copy_and_qr_download(self):
        self.client.post(reverse('checkout'), {
            'customer_name': 'Aisha', 'phone': '0123456789', 'pickup_date': self.first.date.isoformat(),
        })
        order = Order.objects.get()
        response = self.client.get(reverse('order_detail', args=[order.token]))
        self.assertContains(response, f'data-copy="{order.number}"')
        self.assertContains(response, f'download="DuitNow-{order.number}.png"')
        self.assertContains(response, 'Order placed!')



class MenuPhotoTests(TempMediaMixin, TestCase):
    """Photos uploaded in the owner dashboard are shrunk, cleaned and tidied away."""

    def setUp(self):
        super().setUp()
        login_owner(self.client)

    def post_item(self, photo, item=None, **fields):
        url = reverse('dash_menu_edit', args=[item.pk]) if item else reverse('dash_menu_new')
        data = {'name': 'Nasi Lemak', 'price': '8.00', 'available': 'on', **fields}
        if photo is not None:
            data['photo'] = photo
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, data)

    def test_large_photo_saved_as_1200px_webp_with_random_name(self):
        self.post_item(image_upload((3000, 2000), name='WhatsApp Image 2026.jpeg'))
        item = MenuItem.objects.get()
        img = stored_image(item)
        self.assertEqual(img.format, 'WEBP')
        self.assertEqual(img.size, (1200, 800))
        self.assertTrue(is_processed_name(item.photo.name))

    def test_small_photo_not_enlarged(self):
        self.post_item(image_upload((600, 400), fmt='PNG', name='small.png'))
        img = stored_image(MenuItem.objects.get())
        self.assertEqual((img.format, img.size), ('WEBP', (600, 400)))

    def test_phone_photo_rotated_upright_and_hidden_data_removed(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # Orientation: camera held sideways, show rotated 90°
        exif[0x8825] = {1: 'N', 2: (3.0, 8.0, 0.0)}  # GPS location
        self.post_item(image_upload((300, 200), exif=exif))
        img = stored_image(MenuItem.objects.get())
        self.assertEqual(img.size, (200, 300))
        self.assertEqual(dict(img.getexif()), {})

    def test_animated_gif_saved_as_still_photo(self):
        buf = io.BytesIO()
        frames = [Image.new('P', (100, 100), i) for i in range(3)]
        frames[0].save(buf, 'GIF', save_all=True, append_images=frames[1:])
        self.post_item(SimpleUploadedFile('anim.gif', buf.getvalue(), content_type='image/gif'))
        img = stored_image(MenuItem.objects.get())
        self.assertEqual(img.format, 'WEBP')
        self.assertEqual(getattr(img, 'n_frames', 1), 1)

    def test_photo_over_15mb_rejected(self):
        big = image_upload((100, 100))
        big = SimpleUploadedFile('big.jpg', big.read() + b'\0' * (15 * 1024 * 1024), content_type='image/jpeg')
        response = self.post_item(big)
        self.assertContains(response, 'Photo is too large (max 15 MB).')
        self.assertFalse(MenuItem.objects.exists())

    def test_unreadable_heic_or_cut_off_file_rejected(self):
        for photo in [
            SimpleUploadedFile('photo.heic', b'ftypheic....', content_type='image/heic'),
            SimpleUploadedFile('fake.jpg', b'not really a photo', content_type='image/jpeg'),
            truncated_upload(),
        ]:
            response = self.post_item(photo)
            self.assertContains(response, 'Please upload a JPEG, PNG or WebP photo.')
        self.assertFalse(MenuItem.objects.exists())

    def test_editing_other_fields_keeps_photo(self):
        self.post_item(image_upload())
        item = MenuItem.objects.get()
        name = item.photo.name
        item.photo.storage.delete(name)  # even if the stored file has gone missing
        self.post_item(None, item=item, price='9.00')
        item.refresh_from_db()
        self.assertEqual((item.price, item.photo.name), (Decimal('9.00'), name))

    def test_replacing_photo_deletes_old_file(self):
        self.post_item(image_upload())
        item = MenuItem.objects.get()
        old = item.photo.name
        self.post_item(image_upload((800, 800)), item=item)
        item.refresh_from_db()
        self.assertNotEqual(item.photo.name, old)
        self.assertTrue(item.photo.storage.exists(item.photo.name))
        self.assertFalse(item.photo.storage.exists(old))

    def test_clearing_photo_deletes_file(self):
        self.post_item(image_upload())
        item = MenuItem.objects.get()
        old, storage = item.photo.name, item.photo.storage
        self.post_item(None, item=item, **{'photo-clear': 'on'})
        item.refresh_from_db()
        self.assertFalse(item.photo)
        self.assertFalse(storage.exists(old))

    def test_failed_edit_keeps_photo(self):
        self.post_item(image_upload())
        item = MenuItem.objects.get()
        old = item.photo.name
        self.post_item(image_upload((800, 800)), item=item, price='0')
        item.refresh_from_db()
        self.assertEqual(item.photo.name, old)
        self.assertTrue(item.photo.storage.exists(old))


class MenuItemPhotoTests(TempMediaMixin, TestCase):
    """The same rules apply however an item is saved or deleted (e.g. in /admin/)."""

    def make_item(self, name='Bun'):
        with self.captureOnCommitCallbacks(execute=True):
            return MenuItem.objects.create(name=name, price=Decimal('2.00'), photo=image_upload())

    def test_saved_item_photo_is_shrunk(self):
        img = stored_image(self.make_item())
        self.assertEqual((img.format, img.size), ('WEBP', (1200, 800)))

    def test_admin_rejects_unreadable_photo_with_same_message(self):
        User.objects.create_superuser('dev', password='pw')
        self.client.login(username='dev', password='pw')
        response = self.client.post(reverse('admin:orders_menuitem_add'), {
            'name': 'Bun', 'price': '2.00', 'photo': truncated_upload(),
        })
        self.assertContains(response, 'Please upload a JPEG, PNG or WebP photo.')
        self.assertFalse(MenuItem.objects.exists())

    def test_old_photo_kept_if_save_is_rolled_back(self):
        item = self.make_item()
        old = item.photo.name
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError), transaction.atomic():
                item.photo = image_upload((800, 800))
                item.save()
                raise RuntimeError('database write failed')
        self.assertTrue(default_storage.exists(old))

    def test_deleting_items_deletes_their_photos(self):
        one, two = self.make_item('Bun'), self.make_item('Kuih')
        names = [one.photo.name, two.photo.name]
        with self.captureOnCommitCallbacks(execute=True):
            one.delete()
            MenuItem.objects.filter(pk=two.pk).delete()  # admin's "delete selected" works like this
        self.assertFalse(any(default_storage.exists(n) for n in names))


class TidyPhotosCommandTests(TempMediaMixin, TestCase):
    """`manage.py tidy_photos` shrinks old photos and removes unused files; only with --apply."""

    def setUp(self):
        super().setUp()
        # Uploaded before this feature: full size, original name.
        default_storage.save('menu/WhatsApp Image.jpeg', ContentFile(image_upload().read()))
        self.old = MenuItem.objects.create(name='Bun', price=Decimal('2.00'), photo='menu/WhatsApp Image.jpeg')
        # Already processed.
        with self.captureOnCommitCallbacks(execute=True):
            self.done = MenuItem.objects.create(name='Kuih', price=Decimal('1.00'), photo=image_upload())
        self.done_name = self.done.photo.name
        # Left behind by an earlier photo change, and a file outside menu/.
        default_storage.save('menu/unused.jpeg', ContentFile(b'x' * 1000))
        default_storage.save('other/keep.txt', ContentFile(b'keep'))

    def tidy(self, *args):
        out = io.StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command('tidy_photos', *args, stdout=out)
        return out.getvalue()

    def test_reports_without_changing_anything(self):
        out = self.tidy()
        self.assertRegex(out, r'shrink 1 photo')
        self.assertRegex(out, r'delete 1 unused file')
        self.assertIn('--apply', out)
        self.old.refresh_from_db()
        self.assertEqual(self.old.photo.name, 'menu/WhatsApp Image.jpeg')
        self.assertTrue(default_storage.exists('menu/WhatsApp Image.jpeg'))
        self.assertTrue(default_storage.exists('menu/unused.jpeg'))

    def test_apply_shrinks_old_photos_and_deletes_unused_files(self):
        out = self.tidy('--apply')
        self.assertNotIn('Nothing changed', out)
        img = stored_image(self.old)
        self.assertTrue(is_processed_name(self.old.photo.name))
        self.assertEqual(img.size, (1200, 800))
        self.assertFalse(default_storage.exists('menu/WhatsApp Image.jpeg'))
        self.assertFalse(default_storage.exists('menu/unused.jpeg'))
        self.done.refresh_from_db()
        self.assertEqual(self.done.photo.name, self.done_name)  # already processed: left alone
        self.assertTrue(default_storage.exists(self.done_name))
        self.assertTrue(default_storage.exists('other/keep.txt'))

    def test_broken_photo_skipped_and_others_still_shrunk(self):
        default_storage.save('menu/broken.jpg', ContentFile(truncated_upload().read()))
        broken = MenuItem.objects.create(name='Apam', price=Decimal('1.00'), photo='menu/broken.jpg')
        out = self.tidy('--apply')
        self.assertIn('Skipping "Apam"', out)
        broken.refresh_from_db()
        self.assertEqual(broken.photo.name, 'menu/broken.jpg')
        self.old.refresh_from_db()
        self.assertTrue(is_processed_name(self.old.photo.name))

    def test_photos_outside_menu_folder_left_alone(self):
        default_storage.save('other/photo.jpg', ContentFile(image_upload().read()))
        elsewhere = MenuItem.objects.create(name='Apam', price=Decimal('1.00'), photo='other/photo.jpg')
        self.tidy('--apply')
        elsewhere.refresh_from_db()
        self.assertEqual(elsewhere.photo.name, 'other/photo.jpg')
        self.assertTrue(default_storage.exists('other/photo.jpg'))

    def test_no_photo_folder_yet(self):
        MenuItem.objects.all().delete()
        shutil.rmtree(default_storage.path('menu'))
        self.assertRegex(self.tidy('--apply'), r'Shrank 0 photo')
