from django.conf import settings


def shop(request):
    """Shop name and tagline for every template."""
    return {'SHOP_NAME': settings.SHOP_NAME, 'SHOP_TAGLINE': settings.SHOP_TAGLINE}
