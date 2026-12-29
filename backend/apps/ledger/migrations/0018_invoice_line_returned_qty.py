from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("ledger", "0017_report_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoiceline",
            name="returned_qty",
            field=models.DecimalField(decimal_places=4, default=0, max_digits=18),
        ),
    ]
