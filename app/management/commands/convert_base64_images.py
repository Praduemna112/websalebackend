from django.core.management.base import BaseCommand

from app.images import EXTENSIONS, save_data_image
from app.models import Advertisement, HeroSlide, Product, ProductImage


class Command(BaseCommand):
    help = "Move Base64 photos out of the database into files. Back up the database first."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only count, change nothing.")

    def handle(self, *args, **options):
        for model in (Product, ProductImage, HeroSlide, Advertisement):
            converted = failed = 0
            rows = model.objects.filter(image_url__startswith="data:")
            for pk in list(rows.values_list("pk", flat=True)):
                value = model.objects.values_list("image_url", flat=True).get(pk=pk)
                try:
                    if value.split(",", 1)[0] not in EXTENSIONS:
                        raise ValueError("unsupported image type")
                    if not options["dry_run"]:
                        model.objects.filter(pk=pk).update(image_url=save_data_image(value))
                    converted += 1
                except ValueError as exc:
                    failed += 1
                    self.stderr.write(f"{model.__name__} {pk}: left unchanged ({exc})")
            verb = "to convert" if options["dry_run"] else "converted"
            self.stdout.write(f"{model.__name__}: {converted} {verb}, {failed} skipped")
