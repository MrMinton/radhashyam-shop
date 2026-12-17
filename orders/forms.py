from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.formats import date_format

from . import photos
from .models import MenuItem, PickupDate
from .pickup import end_of_day, is_open_pickup_date, open_pickup_dates, upcoming_pickup_dates


class MenuItemForm(forms.ModelForm):
    price = forms.DecimalField(
        label='Price (RM)', min_value=Decimal('0.01'), max_digits=8, decimal_places=2,
        widget=forms.NumberInput(attrs={'step': '0.01', 'inputmode': 'decimal'}),
    )

    class Meta:
        model = MenuItem
        fields = ['name', 'description', 'price', 'photo', 'available']
        labels = {'available': 'Available to order', 'description': 'Description (optional)'}
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3, 'placeholder': 'e.g. Coconut rice, sambal, peanuts, egg'}),
            'photo': forms.ClearableFileInput(attrs={'accept': 'image/*'}),
        }
        # Also shown for iPhone HEIC files, which Pillow can't read.
        error_messages = {'photo': {'invalid_image': photos.UNREADABLE}}


CUTOFF_WIDGET = forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')


class PickupDateForm(forms.ModelForm):
    """Open a new pickup date. Both the date and the cutoff are required."""

    class Meta:
        model = PickupDate
        fields = ['date', 'cutoff']
        labels = {'date': 'Pickup date', 'cutoff': 'Stop orders at'}
        widgets = {'date': forms.DateInput(attrs={'type': 'date'}), 'cutoff': CUTOFF_WIDGET}
        error_messages = {'date': {'unique': 'That date is already open.'}}

    def clean_date(self):
        day = self.cleaned_data['date']
        if day < timezone.localdate():
            raise ValidationError('That date is in the past.')
        return day

    def clean(self):
        cleaned = super().clean()
        day = cleaned.get('date') or self.instance.date
        cutoff = cleaned.get('cutoff')
        if day and cutoff:
            if cutoff <= timezone.now():
                self.add_error('cutoff', 'That time has already passed.')
            elif cutoff >= end_of_day(day):
                self.add_error('cutoff', 'Orders must stop by the end of the pickup day.')
        return cleaned


class PickupCutoffForm(PickupDateForm):
    """Change the cutoff of an existing pickup date (the date itself can't change)."""

    class Meta(PickupDateForm.Meta):
        fields = ['cutoff']


class CheckoutForm(forms.Form):
    customer_name = forms.CharField(
        label='Your name', max_length=100,
        widget=forms.TextInput(attrs={'autocomplete': 'name', 'placeholder': 'e.g. Suraj'}),
    )
    phone = forms.RegexField(
        regex=r'^\+?[0-9 -]{8,20}$',
        label='Phone number',
        max_length=20,
        widget=forms.TextInput(attrs={
            'type': 'tel', 'inputmode': 'tel', 'autocomplete': 'tel', 'placeholder': 'e.g. 012-345 6789',
        }),
        error_messages={'invalid': 'Please enter a valid phone number, e.g. 012-345 6789.'},
    )
    pickup_date = forms.DateField(label='Pickup date', widget=forms.RadioSelect,
                                  error_messages={'required': 'Please choose a pickup date.'})

    def __init__(self, *args, now=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.now = now or timezone.now()
        self.pickup_dates = upcoming_pickup_dates(self.now)
        self.open_dates = open_pickup_dates(self.now, self.pickup_dates)
        self.fields['pickup_date'].widget.choices = [
            (p.date.isoformat(), f"{date_format(p.date, 'l, j F')} (order by {p.cutoff_text})")
            for p in self.open_dates
        ]

    def clean_pickup_date(self):
        day = self.cleaned_data['pickup_date']
        # Checked again here at submit time, not just by the dropdown.
        if not is_open_pickup_date(day, self.now, self.pickup_dates):
            raise ValidationError('Sorry, orders for that day are closed. Please choose another day.')
        return day
