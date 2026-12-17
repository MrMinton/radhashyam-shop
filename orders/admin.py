# Developer-only admin. The owner uses /dashboard/ instead.
from django.contrib import admin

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


admin.site.register(MenuItem)
