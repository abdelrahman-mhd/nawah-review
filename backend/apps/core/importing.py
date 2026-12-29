"""استيراد العملاء والأصناف من ملف: قراءة، تحقق سطر بسطر، ثم تنفيذ.

الخطة §٤٫٢ (استيراد عملاء وأصناف من Excel): شاشة رفع + معاينة + تقرير أخطاء،
ومعيار الإنجاز أن ملف ٣٠٠ عميل يُستورد كاملًا والسطور الخاطئة تُشرح بالسبب.

القواعد:
1. القراءة تدعم CSV (UTF-8 أو Windows-1256) و XLSX لو openpyxl متاح.
2. التحقق كله قبل أي كتابة: لا نصف استيراد. المعاينة تُحفظ في ``ImportBatch``
   فتُنفَّذ على نفس الملف بلا رفع تانٍ.
3. كل خطأ يحمل رقم السطر في الملف واسم العمود والسبب بالعربي.
"""
import csv
import io
from decimal import Decimal, InvalidOperation

PARTY_KINDS = {
    "عميل": "customer", "مورد": "supplier", "عميل ومورد": "both",
    "customer": "customer", "supplier": "supplier", "both": "both",
}

# اسم الحقل ← الأسماء المقبولة في رأس الملف (عربي وإنجليزي).
HEADERS = {
    "name": {"name", "الاسم", "اسم", "اسم العميل", "اسم المورد", "اسم الصنف"},
    "kind": {"kind", "النوع", "نوع"},
    "phone": {"phone", "الهاتف", "هاتف", "الموبايل", "موبايل", "التليفون", "تليفون"},
    "email": {"email", "الايميل", "الإيميل", "البريد", "البريد الإلكتروني"},
    "tax_id": {"tax_id", "الرقم الضريبي", "الرقم الضريبى"},
    "credit_limit": {"credit_limit", "حد الائتمان", "حد الائتمان المسموح"},
    "code": {"code", "الكود", "كود", "كود الصنف", "رمز الصنف"},
    "uom": {"uom", "الوحدة", "وحدة القياس", "الوحده"},
    "valuation_rate": {"valuation_rate", "سعر التقييم", "السعر", "سعر الوحدة", "سعر الشراء"},
    "is_stock_item": {"is_stock_item", "صنف مخزني", "مخزني"},
}

REQUIRED = {"parties": ("name",), "items": ("code", "name")}
FIELD_LABELS = {"name": "الاسم", "code": "الكود"}


class ImportError_(Exception):
    """ملف لا يمكن قراءته أصلًا (نوع غير مدعوم، أو بلا صف رأس)."""


def _canonical_headers(raw_headers):
    """{اسم العمود في الملف: اسم الحقل} مع تجاهل الفراغات والتشكيل البسيط."""
    mapping = {}
    for raw in raw_headers:
        key = (raw or "").strip().lower().replace("ـ", "")
        if not key:
            continue
        for field, aliases in HEADERS.items():
            if key in aliases:
                mapping[raw] = field
                break
    return mapping


def read_table(filename, data):
    """صفوف الملف كقواميس بعناوين الحقول المعروفة. يرفع ImportError_ عند الفشل."""
    name = (filename or "").lower()
    rows = []
    if name.endswith((".xlsx", ".xlsm")):
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - يعتمد على البيئة
            raise ImportError_("قراءة ملفات Excel تحتاج مكتبة openpyxl — احفظ الملف CSV وارفعه.") from exc
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        except Exception as exc:
            raise ImportError_("الملف ليس ملف Excel صالحًا.") from exc
        sheet = workbook[workbook.sheetnames[0]]
        iterator = sheet.iter_rows(values_only=True)
        try:
            header_row = next(iterator)
        except StopIteration:
            raise ImportError_("الملف فارغ.")
        mapping = _canonical_headers([str(cell) if cell is not None else "" for cell in header_row])
        for raw in iterator:
            record = {}
            for index, value in enumerate(raw):
                if index >= len(header_row):
                    break
                field = mapping.get(str(header_row[index]) if header_row[index] is not None else "")
                if field:
                    record[field] = "" if value is None else str(value).strip()
            if any(record.values()):
                rows.append(record)
        return rows, mapping

    # CSV بترميزين محتملين
    text = None
    for encoding in ("utf-8-sig", "cp1256"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ImportError_("تعذّر قراءة ترميز الملف — احفظه UTF-8 وارفعه مرة أخرى.")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ImportError_("الملف بلا صف رأس (أسماء الأعمدة).")
    mapping = _canonical_headers(reader.fieldnames)
    if not mapping:
        raise ImportError_("لم أتعرّف على أي عمود في الملف. الأعمدة المتوقعة: " + ", ".join(sorted(HEADERS)))
    for raw in reader:
        record = {}
        for raw_header, value in raw.items():
            field = mapping.get(raw_header)
            if field:
                record[field] = (value or "").strip()
        if any(record.values()):
            rows.append(record)
    return rows, mapping


def _decimal(value):
    return Decimal(str(value).replace(",", "").strip())


def validate(company, kind, rows):
    """يرجع (السطور الصالحة، الأخطاء) — بلا أي كتابة في قاعدة البيانات."""
    from apps.parties.models import Party
    from apps.stock.models import Item

    valid, errors = [], []
    seen = set()
    for index, row in enumerate(rows, start=2):  # السطر ١ هو رأس الملف
        problems = []
        for field in REQUIRED.get(kind, ()):
            if not (row.get(field) or "").strip():
                problems.append(f"عمود «{FIELD_LABELS.get(field, field)}» مطلوب وفارغ")

        if kind == "parties":
            name = (row.get("name") or "").strip()
            raw_kind = (row.get("kind") or "").strip() or "customer"
            party_kind = PARTY_KINDS.get(raw_kind)
            if party_kind is None:
                problems.append(f"نوع غير معروف «{raw_kind}» — استخدم عميل أو مورد أو عميل ومورد")
            credit = row.get("credit_limit") or "0"
            try:
                credit_value = _decimal(credit)
                if credit_value < 0:
                    problems.append("حد الائتمان لا يكون سالبًا")
            except (InvalidOperation, AttributeError):
                credit_value = None
                problems.append(f"حد الائتمان «{credit}» ليس رقمًا")
            email = (row.get("email") or "").strip()
            if email and "@" not in email:
                problems.append(f"بريد إلكتروني غير صحيح «{email}»")
            key = (name, party_kind)
            if name and key in seen:
                problems.append("مكرر داخل الملف")
            elif name and party_kind and Party.objects.filter(
                    company=company, name=name, kind=party_kind).exists():
                problems.append("موجود بالفعل في المنشأة بنفس الاسم والنوع")
            if not problems:
                seen.add(key)
                valid.append({
                    "name": name, "kind": party_kind, "phone": (row.get("phone") or "").strip(),
                    "email": email, "tax_id": (row.get("tax_id") or "").strip(),
                    "credit_limit": str(credit_value),
                })
        else:
            code = (row.get("code") or "").strip()
            item_name = (row.get("name") or "").strip()
            rate = row.get("valuation_rate") or "0"
            try:
                rate_value = _decimal(rate)
                if rate_value < 0:
                    problems.append("سعر التقييم لا يكون سالبًا")
            except (InvalidOperation, AttributeError):
                rate_value = None
                problems.append(f"سعر التقييم «{rate}» ليس رقمًا")
            flag = (row.get("is_stock_item") or "").strip().lower()
            stock_item = flag not in {"لا", "0", "false", "no"}
            if code and code in seen:
                problems.append("مكرر داخل الملف")
            elif code and Item.objects.filter(company=company, code=code).exists():
                problems.append("يوجد صنف بنفس الكود في المنشأة")
            if not problems:
                seen.add(code)
                valid.append({
                    "code": code, "name": item_name,
                    "uom": (row.get("uom") or "").strip() or "وحدة",
                    "valuation_rate": str(rate_value), "is_stock_item": stock_item,
                })

        if problems:
            errors.append({"row": index, "name": row.get("name") or row.get("code") or "",
                           "message": " · ".join(problems)})
    return valid, errors


def commit(company, kind, valid_rows):
    """كتابة السطور الصالحة فقط. يرجع عدد ما أُنشئ."""
    from apps.parties.models import Party
    from apps.stock.models import Item

    created = 0
    for row in valid_rows:
        if kind == "parties":
            party = Party(company=company, name=row["name"], kind=row["kind"],
                          email=row.get("email", ""), tax_id=row.get("tax_id", ""),
                          credit_limit=Decimal(row.get("credit_limit") or "0"))
            if row.get("phone"):
                party.set_phone(row["phone"])
            party.save()
        else:
            Item.objects.create(company=company, code=row["code"], name=row["name"],
                                uom=row.get("uom") or "وحدة",
                                valuation_rate=Decimal(row.get("valuation_rate") or "0"),
                                is_stock_item=bool(row.get("is_stock_item", True)))
        created += 1
    return created
