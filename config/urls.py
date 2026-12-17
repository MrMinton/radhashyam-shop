from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),  # developer only
    path('', include('orders.urls')),
]

# Serve uploaded photos locally (PythonAnywhere uses a static-files mapping instead).
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
