from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("ledger", "0018_invoice_line_returned_qty"),
    ]

    operations = [
        migrations.AddField(
            model_name="bankstatementline",
            name="is_excluded",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="bankstatementline",
            name="exclude_reason",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
    ]
