# نشر النسخة التجريبية (بوصلة)

الهدف: لينك عام يفتح من الموبايل، بتطبيق حقيقي وقاعدة بيانات فيها بيانات واقعية.

## المتطلبات
- Postgres 15+ (مُدار من الاستضافة أو منفصل)
- متغيرات البيئة:
  - `DJANGO_SETTINGS_MODULE=config.settings.demo`
  - `DJANGO_SECRET_KEY`
  - `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_PORT`
  - `NAWAH_PII_KEY`, `NAWAH_PII_INDEX_KEY` (مفتاحان للنسخة التجريبية وحدها — لا تُستخدم مفاتيح بيانات حقيقية)
- لا تُرفع أي مفاتيح إلى git.

## Railway / Render (أسرع طريق)
1. اربط المستودع، واختر البناء من `backend/deploy/Dockerfile` (Railway: `RAILWAY_DOCKERFILE_PATH`).
2. أضف Postgres من لوحة الاستضافة واربط متغيرات قاعدة البيانات.
3. أضف متغيرات البيئة أعلاه.
4. أول نشر يشغّل `migrate` و`collectstatic` تلقائيًا (في الـCMD).
5. استورد البيانات التجريبية: `psql "$DATABASE_URL" < demo-seed.sql` (الملف يُسلَّم مع النسخة، مش في git).

## VPS
```bash
git clone <repo> && cd <repo>/backend
python3 -m venv .venv && . .venv/bin/activate && pip install -r deploy/requirements.txt
export $(grep -v '^#' .env | xargs)   # متغيرات البيئة
python manage.py migrate && python manage.py collectstatic --noinput
gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3
```
ثم Nginx + شهادة (certbot) على الدومين.

## البيانات التجريبية
`demo-seed.sql` = تفريغ قاعدة التطوير الحالية (٣ منشآت، ٢٤ فاتورة، ١٠ سندات، أطراف، قيود، كشف بنكي).
الحساب الجاهز: `demo@alnakheel.test` — الباسورد بيُسلَّم منفصلًا ولا يُكتب في الريبو؛ وأي حد يقدر يعمل حساب جديد من «إنشاء حساب».
