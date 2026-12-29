"""مفتاح التطبيق بقى يستوعب مفاتيح التطبيقات الفرعية (مثال: purchasing.receipts)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0014_companyapp'),
    ]

    operations = [
        migrations.AlterField(
            model_name='companyapp',
            name='app_key',
            field=models.CharField(max_length=40),
        ),
    ]
