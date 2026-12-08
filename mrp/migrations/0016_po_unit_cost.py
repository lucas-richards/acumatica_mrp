from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('mrp', '0015_warning_ack')]

    operations = [
        migrations.AddField(
            model_name='pohistory',
            name='unit_cost',
            field=models.DecimalField(blank=True, decimal_places=6, max_digits=18, null=True),
        ),
    ]
