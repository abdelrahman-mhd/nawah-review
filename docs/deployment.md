# نشر نواة

## ١. قاعدة البيانات والدور

قاعدة البيانات تعتمد على Row Level Security لعزل الشركات. **مالك الجداول والـ superuser يتجاوزان RLS تلقائيًا**، لذلك الاتصال في الإنتاج يجب أن يكون بدور غير مالك وغير superuser:

```sql
CREATE ROLE nawah_app LOGIN PASSWORD '...';
GRANT CONNECT ON DATABASE nawah TO nawah_app;
GRANT USAGE ON SCHEMA public TO nawah_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nawah_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nawah_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nawah_app;
```

الهجرات تُشغَّل بدور مالك (migrator) لا بدور التطبيق.

## ٢. الإعدادات

`config.settings.prod` يقرأ من متغيرات البيئة: `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DB_*`.

## ٣. المعاملة لكل طلب

`ATOMIC_REQUESTS` مغلق بقصد. `apps.core.middleware.TenantTransactionMiddleware` يفتح معاملة واحدة حول الطلب كله ويضبط `app.company_ids` داخلها، وبهذا تنجح سياسات RLS.

## ٤. ما يفرضه مستوى قاعدة البيانات

- `gl_balance_deferred`: كل ترحيل يجب أن يكون متوازنًا، بسطرين على الأقل، وبلا سطر سالب أو مزدوج الجانب.
- `posting_entries_deferred`: لا ترحيل بدون سطور دفتر تطابق إجمالياته.
- `gl_no_update` / `gl_no_delete`: الدفتر مضاف فقط (append-only).
- `audit_no_update` / `audit_no_delete`: سجل التدقيق مضاف فقط.
