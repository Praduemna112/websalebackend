from django.core.management.base import BaseCommand
from django.db.models import F

from app.models import Advertisement, HeroSlide, Product

SLIDES = [
    {
        "eyebrow": "New season tech",
        "title": "Power for work,\nready for play.",
        "text": "Laptops and accessories chosen for everyday performance, delivered to your door.",
        "button_label": "Shop electronics",
        "image_url": "/hero/laptop.jpg",
    },
    {
        "eyebrow": "Sound that moves you",
        "title": "Hear every\nlittle detail.",
        "text": "Headphones and audio gear for commutes, calls and long playlists.",
        "button_label": "Explore audio",
        "image_url": "/hero/headphones.jpg",
    },
    {
        "eyebrow": "Everyday essentials",
        "title": "Your whole setup,\nin one place.",
        "text": "Phones, wearables and accessories that work together. Pay when your order arrives.",
        "button_label": "See today's offers",
        "button_link": "/?offers=1#collection",
        "image_url": "/hero/setup.jpg",
    },
]


class Command(BaseCommand):
    help = "Add starter hero slides and advertisements. Skips a table that already has rows."

    def handle(self, *args, **options):
        if not HeroSlide.objects.exists():
            for index, slide in enumerate(SLIDES):
                HeroSlide.objects.create(sort_order=index, **slide)
            self.stdout.write(f"Added {len(SLIDES)} hero slides.")

        if not Advertisement.objects.exists():
            products = Product.objects.filter(
                category__slug="electronics",
                category__is_active=True,
                is_active=True,
                stock__gt=0,
                original_price__gt=F("price"),
            )[:3]
            for index, product in enumerate(products):
                for placement in Advertisement.Placement.values:
                    Advertisement.objects.create(
                        placement=placement,
                        product=product,
                        label="Special offer",
                        title=product.name,
                        sort_order=index,
                    )
            self.stdout.write(f"Added {len(products)} sidebar and {len(products)} popup advertisements.")
