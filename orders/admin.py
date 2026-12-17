# Developer-only admin. The owner uses /dashboard/ instead.
from django.contrib import admin

from .forms import MenuItemForm
from .models import MenuItem, Order, OrderItem, PickupDate


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ['number', 'customer_name', 'pickup_date', 'paid', 'completed']
    inlines = [OrderItemInline]


@admin.register(PickupDate)
class PickupDateAdmin(admin.ModelAdmin):
    list_display = ['date', 'cutoff']


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    form = MenuItemForm  # same photo checks and messages as the dashboard
