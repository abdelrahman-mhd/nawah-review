"""تعبئة الكمية المرتجعة على بنود الفواتير القديمة.

الفواتير المرتجعة **بالكامل** يمكن تعبئتها بدقة: كل بند أُرجع بكامل كميته.
الفواتير المرتجعة **جزئيًا** لا تحمل أي تفصيل بندي في القيود، فلا يجوز تخمين
توزيعها — تُترك كما هي وتُدرَج في تقرير للمراجعة اليدوية.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.ledger.models import Invoice

CENT = Decimal("0.01")


class Command(BaseCommand):
    help = "يعبّي InvoiceLine.returned_qty للفواتير المرتجعة قبل migration 0018"

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="نفّذ التغيير (بدونها = معاينة فقط)")

    def handle(self, *args, **options):
        apply = options["apply"]
        invoices = Invoice.objects.filter(returned_total__gt=0).prefetch_related("lines")
        full, partial, lines_touched = [], [], 0

        for inv in invoices:
            total = Decimal(inv.returned_total or 0)
            if total >= Decimal(inv.grand_total or 0) - CENT:
                full.append(inv)
            else:
                partial.append(inv)

        self.stdout.write(f"فواتير عليها مرتجع: {len(full) + len(partial)}")
        self.stdout.write(f"  مرتجع كامل (تعبئة دقيقة): {len(full)}")
        self.stdout.write(f"  مرتجع جزئي (يحتاج مراجعة يدوية): {len(partial)}")

        if apply:
            with transaction.atomic():
                for inv in full:
                    for line in inv.lines.all():
                        qty = Decimal(line.quantity or 0)
                        if qty and Decimal(line.returned_qty or 0) != qty:
                            line.returned_qty = qty
                            line.save(update_fields=["returned_qty"])
                            lines_touched += 1
            self.stdout.write(self.style.SUCCESS(f"تم تحديث {lines_touched} بند."))
        else:
            lines_touched = sum(
                1 for inv in full for l in inv.lines.all()
                if Decimal(l.quantity or 0) and Decimal(l.returned_qty or 0) != Decimal(l.quantity or 0)
            )
            self.stdout.write(f"معاينة: سيتم تحديث {lines_touched} بند. أعد التشغيل بـ--apply للتنفيذ.")

        if partial:
            self.stdout.write("فواتير جزئية للمراجعة:")
            for inv in partial[:20]:
                self.stdout.write(f"  {inv.doc_number or inv.pk}: مرتجع {inv.returned_total} من {inv.grand_total}")
