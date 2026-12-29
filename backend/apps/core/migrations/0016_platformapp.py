import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0015_companyapp_node_key'),
    ]

    operations = [
        migrations.CreateModel(
            name='PlatformApp',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.SlugField(max_length=40, unique=True, verbose_name='المفتاح')),
                ('name', models.CharField(max_length=80, verbose_name='الاسم')),
                ('tagline', models.CharField(blank=True, max_length=120, verbose_name='سطر تعريفي')),
                ('desc', models.TextField(blank=True, verbose_name='الوصف')),
                ('icon', models.CharField(default='grid', max_length=20, verbose_name='الأيقونة')),
                ('parent_key', models.CharField(blank=True, max_length=40, verbose_name='التطبيق الأب')),
                ('default', models.BooleanField(default=False, verbose_name='مفعّل افتراضيًا')),
                ('required', models.BooleanField(default=False, verbose_name='أساسي (مينفعش يتوقف)')),
                ('order', models.PositiveSmallIntegerField(default=100, verbose_name='الترتيب')),
                ('is_active', models.BooleanField(default=True, verbose_name='ظاهر في الكتالوج')),
                ('screens', models.JSONField(blank=True, default=list, verbose_name='الشاشات')),
                ('defaults', models.JSONField(blank=True, default=list, verbose_name='الافتراضيات')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'تطبيق المنصة',
                'verbose_name_plural': 'تطبيقات المنصة',
                'ordering': ['order', 'id'],
            },
        ),
    ]
