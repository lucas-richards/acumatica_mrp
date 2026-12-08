import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('mrp', '0016_po_unit_cost'),
    ]

    operations = [
        migrations.CreateModel(
            name='VendorSchedule',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('vendor_id', models.CharField(max_length=30, unique=True)),
                ('order_every_days', models.PositiveSmallIntegerField(default=14, validators=[
                    django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(90)])),
                ('auto_draft', models.BooleanField(default=False)),
                ('next_due', models.DateField(blank=True, null=True)),
                ('last_drafted', models.DateField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('set_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                             to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
