from django.contrib.auth import views as auth_views
from django.urls import path

from . import dashboard, views

urlpatterns = [
    # Customer
    path('', views.menu, name='menu'),
    path('item/<int:pk>/', views.item_sheet, name='item_sheet'),
    path('cart/update/', views.cart_update, name='cart_update'),
    path('checkout/', views.checkout, name='checkout'),
    path('order/<uuid:token>/', views.order_detail, name='order_detail'),

    # Owner dashboard
    path('dashboard/login/', auth_views.LoginView.as_view(template_name='orders/dashboard/login.html'), name='login'),
    path('dashboard/logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('dashboard/', dashboard.orders_page, name='dash_orders'),
    path('dashboard/orders/', dashboard.orders_list, name='dash_orders_list'),
    path('dashboard/order/<int:pk>/complete/', dashboard.toggle_completed, name='dash_toggle_completed'),
    path('dashboard/order/<int:pk>/toggle-paid/', dashboard.toggle_paid, name='dash_toggle_paid'),
    path('dashboard/prep/', dashboard.prep_page, name='dash_prep'),
    path('dashboard/menu/', dashboard.menu_page, name='dash_menu'),
    path('dashboard/menu/new/', dashboard.menu_edit, name='dash_menu_new'),
    path('dashboard/menu/<int:pk>/', dashboard.menu_edit, name='dash_menu_edit'),
    path('dashboard/pickup-dates/', dashboard.pickup_dates_page, name='dash_pickup_dates'),
    path('dashboard/pickup-dates/<int:pk>/', dashboard.pickup_date_edit, name='dash_pickup_date_edit'),
    path('dashboard/pickup-dates/<int:pk>/delete/', dashboard.pickup_date_delete, name='dash_pickup_date_delete'),
]
