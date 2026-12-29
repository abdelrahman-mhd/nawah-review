"""استيراد العملاء والأصناف: ٣٠٠ سطر تُستورد كاملة، والخطأ يُشرح بسببه (الخطة §٤٫٢)."""
import io
from datetime import date
from decimal import Decimal

from django.test import TestCase, TransactionTestCase

from apps.core.importing import ImportError_, commit, read_table, validate
from apps.parties.models import Party
from apps.stock.models import Item

from .factories import make_company


def csv_bytes(header, rows):
    lines = [",".join(header)] + [",".join(str(cell) for cell in row) for row in rows]
    return ("\n".join(lines) + "\n").encode("utf-8-sig")


class ImportReadingTests(TestCase):
    def setUp(self):
        self.company, _ = make_company()

    # ١) رأس عربي يُترجم لحقول معروفة
    def test_arabic_headers_are_recognised(self):
        data = csv_bytes(["الاسم", "النوع", "الهاتف", "حد الائتمان"],
                         [["أحمد علي", "عميل", "01000000000", "5000"]])
        rows, mapping = read_table("parties.csv", data)
        self.assertEqual(rows[0]["name"], "أحمد علي")
        self.assertEqual(rows[0]["kind"], "عميل")
        self.assertEqual(len(rows), 1)

    # ٢) ملف بلا أي عمود معروف يُرفض برسالة واضحة
    def test_unknown_headers_are_rejected(self):
        with self.assertRaises(ImportError_):
            read_table("x.csv", csv_bytes(["aaa", "bbb"], [["1", "2"]]))

    # ٣) ملف Excel (xlsx) يُقرأ
    def test_xlsx_is_read(self):
        import openpyxl

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(["الكود", "الاسم", "الوحدة", "سعر التقييم"])
        sheet.append(["A-1", "كرتونة", "كرتونة", "25.5"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        rows, _ = read_table("items.xlsx", buffer.getvalue())
        self.assertEqual(rows[0]["code"], "A-1")
        self.assertEqual(rows[0]["valuation_rate"], "25.5")


class ImportValidationTests(TestCase):
    def setUp(self):
        self.company, _ = make_company()

    # ٤) ٣٠٠ عميل تُستورد كاملة — معيار الإنجاز
    def test_three_hundred_customers_import_fully(self):
        rows = [{"name": f"عميل رقم {i}", "kind": "customer", "phone": f"0100000{i:04d}",
                 "credit_limit": "1000"} for i in range(1, 301)]
        valid, errors = validate(self.company, "parties", rows)
        self.assertEqual(errors, [])
        self.assertEqual(len(valid), 300)
        self.assertEqual(commit(self.company, "parties", valid), 300)
        self.assertEqual(Party.objects.filter(company=self.company).count(), 300)

    # ٥) السطور الخاطئة تُشرح بالسبب ورقم السطر، والصالحة تمر
    def test_bad_rows_are_explained(self):
        rows = [
            {"name": "سليم", "kind": "عميل", "credit_limit": "100"},
            {"name": "", "kind": "عميل"},
            {"name": "نوع غلط", "kind": "شريك"},
            {"name": "رقم غلط", "kind": "عميل", "credit_limit": "ألف"},
            {"name": "سليم", "kind": "عميل", "credit_limit": "100"},
        ]
        valid, errors = validate(self.company, "parties", rows)
        self.assertEqual(len(valid), 1)
        messages = {error["row"]: error["message"] for error in errors}
        self.assertIn("مطلوب", messages[3])
        self.assertIn("نوع غير معروف", messages[4])
        self.assertIn("ليس رقمًا", messages[5])
        self.assertIn("مكرر داخل الملف", messages[6])

    # ٦) صنف موجود بالفعل يُرفض بدل تكراره
    def test_existing_item_is_rejected(self):
        Item.objects.create(company=self.company, code="A-1", name="قديم")
        valid, errors = validate(self.company, "items", [{"code": "A-1", "name": "جديد"}])
        self.assertEqual(valid, [])
        self.assertIn("يوجد صنف", errors[0]["message"])

    # ٧) الترميز العربي القديم (Windows-1256) يُقرأ
    def test_cp1256_encoding(self):
        text = "الاسم,النوع\nعميل قديم,عميل\n"
        rows, _ = read_table("old.csv", text.encode("cp1256"))
        self.assertEqual(rows[0]["name"], "عميل قديم")


class ImportFlowTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        from apps.core.models import Membership
        from tests.factories import make_user

        self.company, _ = make_company()
        self.user = make_user("import-owner@example.com", "TestPass123!")
        Membership.objects.create(user=self.user, company=self.company, role="owner")
        self.client.force_login(self.user)
        self.client.post(f"/company/switch/{self.company.id}/")

    def _upload(self, kind, header, rows):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile("customers.csv", csv_bytes(header, rows), content_type="text/csv")
        return self.client.post("/import/", {"action": "preview", "kind": kind, "file": upload})

    # ٨) الرفع يعرض معاينة بأعداد صحيحة، والتنفيذ يكتب الصالح فقط
    def test_upload_preview_then_commit(self):
        from apps.core.models import ImportBatch

        response = self._upload("parties", ["الاسم", "النوع", "حد الائتمان"], [
            ["أحمد", "عميل", "1000"],
            ["منى", "مورد", "2000"],
            ["", "عميل", "0"],
            ["خالد", "عميل", "abc"],
        ])
        self.assertEqual(response.status_code, 200)
        batch = ImportBatch.objects.get(company=self.company)
        self.assertEqual((batch.total_rows, batch.valid_rows, batch.error_rows), (4, 2, 2))
        self.assertEqual(batch.status, "preview")
        self.assertFalse(Party.objects.filter(company=self.company).exists())

        done = self.client.post("/import/", {"action": "commit", "batch": batch.id})
        self.assertEqual(done.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.status, "done")
        self.assertEqual(batch.created_rows, 2)
        self.assertEqual(Party.objects.filter(company=self.company).count(), 2)

    # ٩) الدفعة المنفَّذة لا تُنفَّذ مرتين
    def test_commit_twice_does_not_duplicate(self):
        from apps.core.models import ImportBatch

        self._upload("items", ["الكود", "الاسم"], [["A-1", "صنف"], ["A-2", "صنف تاني"]])
        batch = ImportBatch.objects.get(company=self.company)
        self.client.post("/import/", {"action": "commit", "batch": batch.id})
        self.client.post("/import/", {"action": "commit", "batch": batch.id})
        self.assertEqual(Item.objects.filter(company=self.company).count(), 2)
