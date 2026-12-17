import uuid

from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from . import photos


class MenuItem(models.Model):
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=200, blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    photo = models.ImageField(upload_to=photos.FOLDER + '/', blank=True, validators=[photos.validate_upload])
    available = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        old_photo = MenuItem.objects.filter(pk=self.pk).values_list('photo', flat=True).first() if self.pk else ''
        if self.photo and not self.photo._committed:  # a newly uploaded file
            self.photo = photos.compress(self.photo)
        super().save(*args, **kwargs)
        if old_photo and old_photo != self.photo.name:
            # Replaced or cleared: free the space, but only once the save has really gone through.
            photos.delete_later(old_photo)


@receiver(post_delete, sender=MenuItem)
def delete_menu_item_photo(sender, instance, **kwargs):
    # A signal, not delete(): bulk deletes (admin's "delete selected") skip delete().
    if instance.photo:
        photos.delete_later(instance.photo.name)


class Order(models.Model):
    # Random token for the customer's receipt URL, so order pages can't be guessed.
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    customer_name = models.CharField(max_length=100)
    phone = models.CharField(max_length=20)
    pickup_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    paid = models.BooleanField(default=False)
    completed = models.BooleanField(default=False)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return self.number

    @property
    def number(self):
        return f'RS-{1000 + self.pk}'

    @property
    def total(self):
        return sum((line.line_total for line in self.items.all()), 0)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    menu_item = models.ForeignKey(MenuItem, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    # Price at the time of ordering; menu prices may change later.
    price = models.DecimalField(max_digits=8, decimal_places=2)

    def __str__(self):
        return f'{self.quantity} x {self.menu_item.name}'

    @property
    def line_total(self):
        return self.price * self.quantity


class PickupDate(models.Model):
    """A day the owner has opened for pickup. Customers can order until `cutoff`."""
    date = models.DateField(unique=True)
    cutoff = models.DateTimeField('stop orders at')

    class Meta:
        ordering = ['date']

    def __str__(self):
        return str(self.date)
