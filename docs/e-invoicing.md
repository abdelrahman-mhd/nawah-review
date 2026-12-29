# الفاتورة الإلكترونية (المرحلة ٩)

## ما هو مبني

1. **ملف المُصدر** (`EtaProfile`): الرقم الضريبي، كود النشاط، كود الفرع، العنوان، والبيئة (تجريبي/إنتاج). الإرسال لا يبدأ قبل اكتماله.
2. **بناء المستند** (`apps/einvoicing/builder.py`) على شكل **Invoice v1.0** المنشور في SDK مصلحة الضرائب:
   `issuer` / `receiver` / `documentType: "i"` / `documentTypeVersion: "1.0"` / `dateTimeIssued` / `taxpayerActivityCode` / `internalId` / `invoiceLines` / `totalSalesAmount` / `totalDiscountAmount` / `netAmount` / `taxTotals` / `totalAmount`.
   السطور: `itemType: "EGS"`، `unitType: "EA"`، `unitValue.currencySold`، وضريبة القيمة المضافة `taxType: "T1"`, `subType: "V009"`.
3. **المستند** (`EtaDocument`): معرّف داخلي، الحمولة، الحالة (مجهّز / في القائمة / مُرسل / مقبول / مرفوض)، معرّف الإرسال، معرّف المصلحة، `longId`، عدد المحاولات، آخر خطأ.
4. **الإرسال** (`apps/einvoicing/adapters.py`): واجهة `BaseAdapter`، ومهايئ تجريبي `SandboxAdapter` يولّد معرّفات بطول ٢٦ حرفًا كما في الخدمة الحقيقية، ومهايئ إنتاج `LiveAdapter` يستهدف `POST /api/v1.0/documentsubmissions/`.
5. **الشاشة** `/e-invoicing/`: حفظ الملف، تجهيز فاتورة، إرسال فردي أو إرسال كل المنتظر، وجدول بالحالات والأخطاء.

## ما لم يُبنَ بعد (بصراحة)

- **التوقيع الرقمي.** المصلحة تطلب توقيع المستند بشهادة صادرة للشركة؛ لا شهادة في هذه البيئة، لذلك `LiveAdapter` يرفض الإرسال برسالة واضحة بدلًا من الادعاء بأنه أرسل.
- **بيانات الاعتماد.** `NAWAH_ETA_CLIENT_ID` و`NAWAH_ETA_CLIENT_SECRET` و`NAWAH_ETA_CERT_PATH` مطلوبة، وهي للعميل بعد التسجيل في المنظومة.
- **الاستعلام عن الحالة النهائية** (`GET /api/v1.0/documents/{uuid}`) والإشعارات (webhooks) ومرتجعات إلكترونية (Credit Note) لم تُنفّذ.
- **المرفقات** وتوقيع المستلم غير مغطّاة.

## قبل التشغيل الحقيقي

1. تسجيل الشركة في منظومة الفاتورة الإلكترونية والحصول على client id/secret وشهادة التوقيع.
2. ضبط `environment = production` في ملف المُصدر.
3. تجربة أول ١٠ فواتير على بيئة الاختبار الرسمية ومقارنة النتائج.
4. ضبط مراقبة يومية للمستندات المرفوضة.
