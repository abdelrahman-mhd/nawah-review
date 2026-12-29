"""Egyptian chart of accounts starter template (needs accountant sign-off).

Provenance: original structure built for NAWAH; generic Arabic accounting
terms, not copied from any licensed source.
"""
EGYPT_COA = [
    ("1", "الأصول", "asset", True, None, "other"),
    ("11", "الأصول المتداولة", "asset", True, "1", "other"),
    ("1101", "النقدية", "asset", True, "11", "cash"),
    ("110101", "الصندوق الرئيسي", "asset", False, "1101", "cash"),
    ("1102", "البنوك", "asset", True, "11", "bank"),
    ("110201", "البنك التجاري - جاري", "asset", False, "1102", "bank"),
    ("1103", "العملاء", "asset", True, "11", "receivable"),
    ("110301", "عملاء محليون", "asset", False, "1103", "receivable"),
    ("1104", "المخزون", "asset", True, "11", "stock"),
    ("110401", "مخزون بضاعة", "asset", False, "1104", "stock"),
    ("1105", "مصروفات مدفوعة مقدمًا", "asset", False, "11", "other"),
    ("12", "الأصول غير المتداولة", "asset", True, "1", "other"),
    ("1201", "أصول ثابتة", "asset", True, "12", "other"),
    ("120101", "أثاث ومعدات", "asset", False, "1201", "other"),
    ("120102", "مجمع إهلاك الأثاث والمعدات", "asset", False, "1201", "other"),
    ("2", "الالتزامات", "liability", True, None, "other"),
    ("21", "الالتزامات المتداولة", "liability", True, "2", "other"),
    ("2101", "الموردون", "liability", True, "21", "payable"),
    ("210101", "موردون محليون", "liability", False, "2101", "payable"),
    ("2102", "مصروفات مستحقة", "liability", False, "21", "other"),
    ("2106", "بضاعة مستلمة لم تُفوتر", "liability", False, "21", "other"),
    ("2103", "ضرائب مستحقة", "liability", True, "21", "tax"),
    ("210301", "ضريبة القيمة المضافة - مستحقة", "liability", False, "2103", "tax"),
    ("210302", "ضريبة كسب العمل - مستحقة", "liability", False, "2103", "tax"),
    ("2104", "تأمينات اجتماعية مستحقة", "liability", False, "21", "other"),
    ("2105", "رواتب مستحقة", "liability", False, "21", "other"),
    ("3", "حقوق الملكية", "equity", True, None, "other"),
    ("3101", "رأس المال", "equity", False, "3", "other"),
    ("3102", "أرباح محتجزة", "equity", False, "3", "other"),
    ("3103", "جاري المالك", "equity", False, "3", "other"),
    ("4", "الإيرادات", "income", True, None, "other"),
    ("4101", "إيرادات المبيعات", "income", False, "4", "other"),
    ("4102", "مردودات المبيعات", "income", False, "4", "other"),
    ("4103", "خصم مسموح به", "income", False, "4", "other"),
    ("4104", "إيرادات أخرى", "income", False, "4", "other"),
    ("5", "المصروفات", "expense", True, None, "other"),
    ("5101", "تكلفة المبيعات", "expense", False, "5", "other"),
    ("5102", "مصروف الرواتب والأجور", "expense", False, "5", "other"),
    ("5103", "مصروف الإيجار", "expense", False, "5", "other"),
    ("5104", "مصروف الكهرباء والمياه", "expense", False, "5", "other"),
    ("5105", "مصروفات بنكية", "expense", False, "5", "other"),
    ("5106", "فروق تقييم المخزون", "expense", False, "5", "other"),
    ("5107", "فروق عملة", "expense", False, "5", "other"),
    ("5108", "مصروفات إدارية وعمومية", "expense", False, "5", "other"),
    ("5199", "حساب فروق التقريب", "expense", False, "5", "other"),
]


def seed_chart(company, Account):
    created = {}
    for code, name, root, is_group, parent_code, acc_type in EGYPT_COA:
        account = Account.objects.create(
            company=company,
            code=code,
            name_ar=name,
            parent=created.get(parent_code),
            root_type=root,
            account_type=acc_type,
            is_group=is_group,
        )
        created[code] = account
    return created
