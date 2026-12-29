"""سجل التطبيقات — المصدر الوحيد لشجرة تطبيقات بوصلة.

الشجرة من مستويين: تطبيق رئيسي، وجوّه تطبيقات فرعية (خصائص) قابلة للتفعيل
لوحدها. كل حاجة في الواجهة بتتقرأ من هنا: المشغّل، صفحة التطبيق، القائمة
الجانبية، حماية المسارات، وشاشة إدارة التطبيقات. مفيش شروط تطبيقات مبعثرة
في الشاشات.

قواعد ثابتة:
- التطبيقات دي تنظيم واجهة، مش فصل بيانات. إيقاف تطبيق أو تطبيق فرعي بيخفي
  شاشاته ولا يمسح أي صف، ولا بيغيّر أي ترحيل أو رصيد.
- التطبيقات الأساسية (`required=True`) مينفعش تتوقف: النواة والحسابات
  والتقارير والإدارة وإدارة التطبيقات نفسها.
- التطبيق الفرعي بيمشي مع أبوه: لو الأب مقفول، الفرعي مقفول مهما كانت
  حالته، ولما الأب يرجع الفرعي بيرجع لحالته اللي كانت محفوظة.
- كل شاشة في المنتج ليها مكان واحد بس في الشجرة (`ROUTE_APP`)، واختبار
  `tests/test_app_tree.py` بيتأكد إن مفيش شاشة برّه الشجرة.
"""

ICON_HOME = '<path d="M3 9.5 10 3l7 6.5V16a1 1 0 0 1-1 1h-4v-5H8v5H4a1 1 0 0 1-1-1z"/>'
ICON_GRID = '<rect x="3" y="3" width="6" height="6" rx="1.4"/><rect x="11" y="3" width="6" height="6" rx="1.4"/><rect x="3" y="11" width="6" height="6" rx="1.4"/><rect x="11" y="11" width="6" height="6" rx="1.4"/>'
ICON_GAUGE = '<path d="M3 15h14"/><rect x="4" y="9" width="3" height="6" rx="1"/><rect x="9" y="5" width="3" height="10" rx="1"/><rect x="14" y="11" width="3" height="4" rx="1"/>'
ICON_CASH = '<rect x="2.5" y="5" width="15" height="10" rx="2"/><path d="M2.5 8.5h15"/>'
ICON_BANK = '<path d="M3 8l7-4 7 4M5 8v6M9 8v6M13 8v6M3 17h14"/>'
ICON_INVOICE = '<path d="M6 3h8a1 1 0 0 1 1 1v13l-2.5-1.6L10 17l-2.5-1.6L5 17V4a1 1 0 0 1 1-1z"/><path d="M8 7h4M8 10h4"/>'
ICON_QUOTE = '<path d="M5 3h10v14H5z"/><path d="M8 7h4M8 10h4M8 13h2"/>'
ICON_CART = '<path d="M3 5h2l1.5 8h9L17 7H6"/><circle cx="8" cy="16" r="1"/><circle cx="14" cy="16" r="1"/>'
ICON_BOX_IN = '<path d="M3 6l7-3 7 3v9l-7 3-7-3z"/><path d="M7 10.5l2 2 4-4"/>'
ICON_PEOPLE = '<circle cx="7.5" cy="7" r="2.6"/><path d="M2.5 16c0-2.7 2.2-4.2 5-4.2s5 1.5 5 4.2"/><circle cx="14" cy="7.5" r="2.1"/><path d="M13 11.6c2.4.2 4 1.6 4 4"/>'
ICON_LEAD = '<circle cx="8" cy="8" r="3"/><path d="M3 16a5 5 0 0 1 10 0"/><path d="M15 6v4M13 8h4"/>'
ICON_STOCK = '<path d="M3 7l7-4 7 4v6l-7 4-7-4z"/><path d="M3 7l7 4 7-4M10 11v6"/>'
ICON_LAYERS = '<path d="M3 5h5v4H3zM12 5h5v4h-5zM7 12h6v4H7z"/><path d="M5.5 9v1.5h9V9"/>'
ICON_VARIANTS = '<path d="M4 4h5v5H4zM11 11h5v5h-5z"/><path d="M9 6.5h4.5V11"/>'
ICON_RULER = '<path d="M4 15L15 4"/><path d="M3 9h6M3 13h4M11 7h6M13 11h4"/>'
ICON_JOURNAL = '<path d="M5 3.5h8a3 3 0 0 1 3 3V16H8a3 3 0 0 0-3 3z"/><path d="M8 7h5M8 10h5"/>'
ICON_TREE = '<path d="M10 3v4M6 17v-3h8v3M4 7h12"/><circle cx="10" cy="10" r="1.6"/>'
ICON_BUDGET = '<path d="M3 16V4M3 16h14"/><path d="M6 13v-4M10 13V6M14 13v-6"/>'
ICON_CENTER = '<path d="M10 3v4M5 17v-3h10v3M3 7h14"/><circle cx="10" cy="7" r="1.4"/>'
ICON_ASSET = '<path d="M3 16h14M5 16V9l5-5 5 5v7"/><path d="M9 16v-3h2v3"/>'
ICON_REPORT = '<path d="M4 16V9M9 16V5M14 16v-5"/><path d="M2.5 17h15"/>'
ICON_AGING = '<path d="M10 4a6 6 0 1 0 6 6"/><path d="M10 7v3l2.5 1.5"/><path d="M16 4v4h-4"/>'
ICON_CASHFLOW = '<path d="M3 7h11l-2.5-2.5M17 13H6l2.5 2.5"/>'
ICON_PAYROLL = '<circle cx="8" cy="7" r="3"/><path d="M2.5 16c0-3 2.5-4.5 5.5-4.5S13.5 13 13.5 16"/><path d="M14 5.5a2.5 2.5 0 0 1 0 5"/>'
ICON_EMPLOYEE = '<circle cx="10" cy="7" r="3"/><path d="M4 17c0-3.3 2.7-5 6-5s6 1.7 6 5"/>'
ICON_SETTINGS = '<circle cx="10" cy="10" r="2.6"/><path d="M10 3v2M10 15v2M3 10h2M15 10h2M5 5l1.5 1.5M13.5 13.5L15 15M15 5l-1.5 1.5M6.5 13.5L5 15"/>'
ICON_TEAM = '<circle cx="7" cy="7" r="2.4"/><circle cx="13.5" cy="7.6" r="2"/><path d="M2.5 16c0-2.6 2-4 4.5-4s4.5 1.4 4.5 4M12 12.2c2.4.2 4 1.5 4 3.8"/>'
ICON_LOCK = '<rect x="4" y="8" width="12" height="8" rx="2"/><path d="M7 8V6a3 3 0 0 1 6 0v2"/><path d="M10 11v2"/>'
ICON_FIELD = '<path d="M4 5h12M4 10h12M4 15h7"/><circle cx="15" cy="15" r="2"/>'
ICON_PRINT = '<path d="M6 3h8v4H6z"/><rect x="4" y="7" width="12" height="7" rx="1.5"/><path d="M7 14h6v3H7z"/>'
ICON_TAX = '<path d="M5 3h10v14H5z"/><path d="M8 7h4M8 11h4M8 15h2"/>'
ICON_IMPORT = '<path d="M10 14V4M6 8l4-4 4 4"/><path d="M3 14v3h14v-3"/>'
ICON_AUDIT = '<path d="M5 3h7l3 3v11H5z"/><path d="M8 10l1.6 1.7L13 8"/>'
ICON_APPROVAL = '<path d="M4 10l4 4 8-8"/>'
ICON_TICKET = '<path d="M4 7h12v6H9l-4 3v-3H4z"/><path d="M7 9.5h6M7 11.5h4"/>'
ICON_BULK = '<path d="M4 6h12"/><path d="M6 6V4h8v2"/><rect x="5" y="6" width="10" height="10" rx="2"/><path d="M9 9v4M11 9v4"/>'
ICON_POS = '<rect x="3" y="4" width="14" height="9" rx="1.6"/><path d="M7 17h6M10 13v4"/><path d="M6 7h5M6 10h8"/>'
ICON_RECURRING = '<path d="M15 7a6 6 0 1 0 1 4"/><path d="M15 3v4h-4"/>'
ICON_INSTALLMENT = '<rect x="3" y="4" width="14" height="12" rx="1.6"/><path d="M3 8h14M7 12h3"/>'
ICON_ETA = '<path d="M5 3h7l3 3v11H5z"/><path d="M8 11l1.6 1.7L13 9"/>'
ICON_BELL = '<path d="M6 14V9a4 4 0 0 1 8 0v5l1.5 2H4.5z"/><path d="M8.5 17h3"/>'
ICON_PERIOD = '<rect x="3" y="4.5" width="14" height="12" rx="2"/><path d="M3 8.5h14M7 3v3M13 3v3"/>'
ICON_STORE = '<path d="M3 8l1.5-4h11L17 8"/><path d="M3 8h14v8H3z"/><path d="M8 16v-4h4v4"/>'


def _s(label, url, extra=(), icon=None, hidden=False):
    """شاشة جوه تطبيق: بند في القائمة + كل أسماء المسارات اللي بتغطيها.

    `hidden=True` لشاشة مالهاش رابط مباشر (زي كشف حساب طرف اللي بيتفتح
    باسم الطرف): بتفضل ملك التطبيق وبتتحمي بيه، بس مش بتتعرض كبند.
    """
    return {"label": label, "url": url, "match": [url, *extra],
            "icon": icon or ICON_REPORT, "hidden": hidden}


def _a(label, url, kind="ghost"):
    """زر في صفحة التطبيق."""
    return {"label": label, "url": url, "kind": kind}


def _node(key, name, tagline, desc, icon, screens, *, children=(), required=False, default=True,
          intro=None, actions=(), defaults=()):
    """تطبيق أو تطبيق فرعي: شاشاته، وأول ما يتفتح بيظهر إيه."""
    return {
        "key": key,
        "name": name,
        "tagline": tagline,
        "desc": desc,
        "icon": icon,
        "screens": list(screens),
        "children": list(children),
        "required": required,
        "default": default,
        "home": {
            "intro": intro or desc,
            "actions": list(actions),
            "defaults": list(defaults),
        },
    }


APPS = [
    _node(
        "core", "النواة", "الرئيسية والدخول",
        "المشغّل، لوحة الأرقام، والإشعارات. مفيش منتج من غيرها.",
        ICON_HOME,
        [
            _s("التطبيقات", "app_launcher", ["app_home"], icon=ICON_GRID),
            _s("لوحة الأرقام", "dashboard", icon=ICON_GAUGE),
            _s("الإشعارات", "notification_list", icon=ICON_BELL),
        ],
        required=True,
        intro="أول شاشة بعد الدخول هي المشغّل: كل تطبيق مفعّل بيظهر كارت، "
              "ومن الكارت بتفتح التطبيق أو أي تطبيق فرعي جوّاه.",
        defaults=[
            "الدخول بيودّي على المشغّل، مش على لوحة الأرقام.",
            "المشغّل بيعرض التطبيقات المفعّلة بس، وكل كارت بيبيّن التطبيقات الفرعية المفعّلة جوّاه.",
        ],
    ),
    _node(
        "catalog", "إدارة التطبيقات", "تركيب وتفعيل التطبيقات",
        "المكان اللي منه بتختار التطبيقات اللي شركتك محتاجها: تفعّل، توقف، "
        "وتشوف اللي لسه متاح. التطبيقات الفرعية بتتفعّل من هنا كمان.",
        ICON_STORE,
        [_s("التطبيقات", "app_settings", ["platform_apps"], icon=ICON_STORE)],
        required=True,
        intro="شجرة كل التطبيقات: كل تطبيق رئيسي وتحته تطبيقاته الفرعية، "
              "وأي تطبيق مقفول بيختفي من المشغّل ومن القائمة.",
        actions=[_a("افتح إدارة التطبيقات", "app_settings", "primary")],
        defaults=[
            "المفعّل بيظهر للمستخدم في المشغّل والقائمة، والمقفول بيختفي.",
            "التطبيقات الأساسية مينفعش تتوقف، وباقي التطبيقات حرة.",
            "إيقاف تطبيق مش بيمسح أي بيانات: بترجع زي ما كانت أول ما يتفعّل.",
        ],
    ),
    _node(
        "sales", "المبيعات", "دورة البيع كاملة",
        "فواتير البيع، عروض الأسعار، أوامر البيع، الكاشير، الفواتير المتكررة، "
        "التقسيط، والفاتورة الإلكترونية.",
        ICON_INVOICE,
        [],
        children=[
            _node(
                "sales.invoices", "الفواتير", "فاتورة بيع ومرتجعة",
                "إنشاء فاتورة بيع، ترحيلها، طباعتها، وإرجاعها.",
                ICON_INVOICE,
                [_s("الفواتير", "invoice_list",
                    ["invoice_detail", "invoice_create", "invoice_edit", "invoice_delete",
                     "invoice_duplicate", "invoice_print", "invoice_return",
                     "invoice_post", "invoice_schedule", "sales_invoice_list"], icon=ICON_INVOICE)],
                actions=[_a("فاتورة بيع جديدة", "invoice_create", "primary"),
                         _a("تعديل/طباعة فاتورة", "invoice_list")],
                defaults=[
                    "قائمة الفواتير بتفتح على فواتير البيع بس، الأحدث الأول.",
                    "المشتريات ليها مدخلها المستقل جوه تطبيق المشتريات.",
                    "الترحيل بيتحسب على تاريخ الفاتورة، مش تاريخ النهارده.",
                ],
            ),
            _node(
                "sales.quotes", "عروض الأسعار", "عرض سعر قبل البيع",
                "عروض الأسعار وتحويل العرض المقبول لفاتورة.",
                ICON_QUOTE,
                [_s("عروض الأسعار", "quote_list", ["quote_detail", "quote_convert"], icon=ICON_QUOTE)],
                actions=[_a("عرض أسعار جديد", "quote_list", "primary")],
                defaults=["العرض بيتحوّل لفاتورة من نفس الشاشة بعد ما العميل يوافق."],
            ),
            _node(
                "sales.orders", "أوامر البيع", "أمر بيع قبل الفاتورة",
                "أوامر البيع وتأكيدها وتحويلها لفاتورة.",
                ICON_CART,
                [_s("أوامر البيع", "sales_order_list",
                    ["sales_order_detail", "sales_order_confirm", "sales_order_convert"], icon=ICON_CART)],
                actions=[_a("أوامر البيع", "sales_order_list", "primary")],
                defaults=["الأمر بيتأكد الأول، وبعدها بيتحوّل لفاتورة بضغطة."],
            ),
            _node(
                "sales.pos", "نقطة البيع", "كاشير سريع",
                "شاشة كاشير للبيع السريع في الفرع.",
                ICON_POS,
                [_s("نقطة البيع", "pos_screen", icon=ICON_POS)],
                actions=[_a("افتح الكاشير", "pos_screen", "primary")],
                defaults=["الكاشير بيعمل فاتورة بيع زي أي فاتورة، بنفس الترحيل."],
            ),
            _node(
                "sales.recurring", "فواتير متكررة", "فاتورة كل شهر",
                "فواتير بتتكرر على عميل بجدول.",
                ICON_RECURRING,
                [_s("فواتير متكررة", "recurring_invoice_list", icon=ICON_RECURRING)],
                defaults=["التكرار بيعمل فاتورة جديدة، مش بيعدّل القديمة."],
            ),
            _node(
                "sales.installments", "جدول السداد", "تقسيط الفواتير",
                "جدول أقساط الفواتير ومتابعة المسدّد والمتأخر.",
                ICON_INSTALLMENT,
                [_s("جدول السداد", "installment_list", icon=ICON_INSTALLMENT)],
                defaults=["القسط بيتسدد بسند قبض، والجدول بيعرض الباقي على طول."],
            ),
            _node(
                "sales.eta", "الفاتورة الإلكترونية", "مصلحة الضرائب",
                "تجهيز وإرسال الفواتير لمنظومة الفاتورة الإلكترونية.",
                ICON_ETA,
                [_s("الفاتورة الإلكترونية", "eta_home",
                    ["eta_prepare", "eta_submit", "eta_submit_all"], icon=ICON_ETA)],
                defaults=["الفواتير اللي جاهزة للإرسال بس هي اللي بتظهر في القايمة."],
            ),
        ],
        intro="كل اللي بيدخل فلوس للشركة: من عرض السعر لحد التحصيل، "
              "وكل جزء جوّاه تطبيق فرعي بيتفعّل لوحده.",
        defaults=["المبيعات مفعّلة افتراضيًا لأي شركة جديدة."],
    ),
    _node(
        "cash", "الخزنة", "الفلوس داخلة وخارجة",
        "سندات القبض والدفع، تخصيص الدفعات على الفواتير، كشوف البنك وتسويتها، "
        "وطرق الدفع.",
        ICON_CASH,
        [],
        children=[
            _node(
                "cash.vouchers", "السندات", "قبض ودفع",
                "سند قبض وسند دفع، وتخصيص الدفعة على فواتير العميل أو المورد.",
                ICON_CASH,
                [_s("السندات", "payment_list",
                    ["payment_create", "payment_alloc", "payment_cancel"], icon=ICON_CASH)],
                actions=[_a("سند جديد", "payment_create", "primary"),
                         _a("السندات", "payment_list")],
                defaults=[
                    "السند بيتخصّص على الفواتير من نفس الشاشة.",
                    "التخصيص بيمسك الفاتورة ويقلّل الباقي عليها فورًا.",
                ],
            ),
            _node(
                "cash.bank", "التسوية البنكية", "كشف البنك",
                "استيراد كشف البنك، مطابقة الحركات بالسندات، والتسوية.",
                ICON_BANK,
                [_s("التسوية البنكية", "bank_statement_list",
                    ["bank_statement_detail", "bank_statement_create", "bank_statement_match",
                     "bank_statement_edit", "bank_statement_delete", "bank_import_csv", "bank_line_match", "bank_line_unmatch", "bank_line_include",
                     "bank_line_exclude", "bank_line_reconcile"], icon=ICON_BANK)],
                actions=[_a("كشف جديد", "bank_statement_create", "primary"),
                         _a("الكشوف", "bank_statement_list")],
                defaults=["الكشف بيتستورد CSV، والمطابقة بتتم حركة حركة."],
            ),
            _node(
                "cash.methods", "طرق الدفع", "نقدي/بنك/محفظة",
                "طرق الدفع المتاحة للسندات والفواتير.",
                ICON_TAX,
                [_s("طرق الدفع", "payment_method_list", icon=ICON_TAX)],
                defaults=["الطريقة الافتراضية بتتحدد هنا وبتظهر في السند."],
            ),
        ],
        intro="الخزنة هي الطرف التاني لكل فلوس: كل سند قبض أو دفع بيتخصّص على "
              "فاتورة، وكل حركة بنك بتتطابق مع سند.",
        defaults=["الخزنة مفعّلة افتراضيًا لأي شركة جديدة."],
    ),
    _node(
        "customers", "العملاء", "العملاء وملفاتهم",
        "قائمة العملاء وملفاتهم وكشوف حساباتهم، والعملاء المحتملون.",
        ICON_PEOPLE,
        [],
        children=[
            _node(
                "customers.parties", "العملاء", "ملفات العملاء",
                "كل عميل وملفه: حد الائتمان، الرصيد، وكشف حسابه.",
                ICON_PEOPLE,
                [_s("العملاء", "party_list", ["party_profile"], icon=ICON_PEOPLE)],
                actions=[_a("قائمة العملاء", "party_list", "primary")],
                defaults=["ملف العميل بيعرض رصيده وكشف حسابه من نفس المكان."],
            ),
            _node(
                "customers.leads", "عملاء محتملون", "قبل ما يبقى عميل",
                "متابعة العملاء المحتملين وتحويلهم لعملاء.",
                ICON_LEAD,
                [_s("عملاء محتملون", "lead_list", icon=ICON_LEAD)],
                defaults=["التحويل لعميل بيعمل ملف عميل جديد من غير ما تفقد بيانات الليد."],
            ),
        ],
        intro="العملاء هنا، والموردون في تطبيق المشتريات، والاتنين نفس شاشة الأطراف.",
        defaults=["العملاء مفعّلين افتراضيًا لأي شركة جديدة."],
    ),
    _node(
        "purchasing", "المشتريات والموردون", "الشراء من الموردين",
        "أوامر الشراء، استلام المخزون قبل الفاتورة (GRNI)، فواتير الشراء، "
        "وملفات الموردين.",
        ICON_CART,
        [],
        default=False,
        children=[
            _node(
                "purchasing.orders", "أوامر الشراء", "طلب من المورد",
                "أمر شراء وإرساله للمورد.",
                ICON_CART,
                [_s("أوامر الشراء", "purchase_order_list",
                    ["purchase_order_detail", "purchase_order_send"], icon=ICON_CART)],
                actions=[_a("أوامر الشراء", "purchase_order_list", "primary")],
                defaults=["الأمر بيتبعت للمورد من نفس الشاشة."],
            ),
            _node(
                "purchasing.receipts", "استلام بضاعة", "بضاعة وصلت قبل الفاتورة",
                "استلام مخزون قبل وصول فاتورة المورد (GRNI).",
                ICON_BOX_IN,
                [_s("استلام بضاعة", "stock_receipt_list",
                    ["stock_receipt_detail", "stock_receipt_post", "stock_receipt_invoice"],
                    icon=ICON_BOX_IN)],
                defaults=["الاستلام بيرحّل مخزون، والفاتورة بتيجي بعدين وتسوّي الحساب."],
            ),
            _node(
                "purchasing.bills", "فواتير الشراء", "فاتورة المورد",
                "فواتير الشراء: نفس شاشة الفواتير بافتراضي «شراء».",
                ICON_INVOICE,
                [_s("فواتير الشراء", "purchase_bill_list", icon=ICON_INVOICE)],
                defaults=["الشاشة بتفتح على فواتير الشراء بس، الأحدث الأول."],
            ),
            _node(
                "purchasing.suppliers", "الموردون", "ملفات الموردين",
                "نفس شاشة الأطراف بفلتر الموردين.",
                ICON_PEOPLE,
                [_s("الموردون", "supplier_list", icon=ICON_PEOPLE)],
                defaults=["بتعرض الموردين بس، من غير ما تخلطهم بالعملاء."],
            ),
        ],
        intro="الشراء من أول الأمر لحد الفاتورة، والموردين جزء من نفس التطبيق.",
        defaults=["المشتريات مقفولة افتراضيًا — بتتفعّل لما تحتاجها."],
    ),
    _node(
        "inventory", "المخزون", "الأصناف والمخازن",
        "المخزون والأصناف والتقييم والجرد، وإعداداته: مجموعات الأصناف، "
        "وحدات القياس، والمتغيرات.",
        ICON_STOCK,
        [],
        default=False,
        children=[
            _node(
                "inventory.stock", "المخزون", "أرصدة الأصناف",
                "أرصدة المخزون، التسوية، وجرد الأصناف.",
                ICON_STOCK,
                [_s("المخزون", "stock_list", ["stock_adjust", "stock_item_group"], icon=ICON_STOCK)],
                actions=[_a("المخزون", "stock_list", "primary")],
                defaults=["التقييم بيتحسب بالمتوسط المرجّح، والتسوية بترحيل قيد."],
            ),
            _node(
                "inventory.groups", "تصنيفات الأصناف", "شجرة الأصناف",
                "مجموعات الأصناف اللي بتتحسب عليها التقارير.",
                ICON_LAYERS,
                [_s("تصنيفات الأصناف", "item_group_list", icon=ICON_LAYERS)],
                defaults=["الصنف بيتنسب لمجموعة واحدة."],
            ),
            _node(
                "inventory.variants", "متغيرات الأصناف", "مقاس/لون",
                "متغيرات الصنف (مقاس، لون) بمخزون وسعر لكل متغير.",
                ICON_VARIANTS,
                [_s("متغيرات الأصناف", "variant_list", icon=ICON_VARIANTS)],
                defaults=["المتغير بياخد سعر ومخزون لوحده."],
            ),
            _node(
                "inventory.uom", "وحدات القياس", "كيلو/قطعة/علبة",
                "وحدات القياس ومعامل التحويل بينها.",
                ICON_RULER,
                [_s("وحدات القياس", "uom_list", icon=ICON_RULER)],
                defaults=["التحويل بيتم بالمعامل، مش بالتقريب."],
            ),
        ],
        intro="الأصناف وأرصدتها وإعداداتها. كل صنف له مكان واحد في الشجرة.",
        defaults=["المخزون مقفول افتراضيًا — بيتفعّل لما تحتاجه."],
    ),
    _node(
        "books", "الحسابات", "الدفتر العام",
        "شجرة الحسابات، القيود اليومية، الفترات المالية والقفل، الموازنات، "
        "الأصول والإهلاك، ومراكز التكلفة.",
        ICON_TREE,
        [],
        required=True,
        children=[
            _node(
                "books.journal", "قيود اليومية", "قيد يدوي",
                "قيد يومية يدوي، ترحيله، وعكسه.",
                ICON_JOURNAL,
                [_s("قيود اليومية", "journal_list",
                    ["journal_create", "journal_edit", "journal_delete",
                     "journal_post", "journal_reverse"], icon=ICON_JOURNAL)],
                actions=[_a("قيد جديد", "journal_create", "primary")],
                defaults=["القيد لازم يتوازن قبل الترحيل، والعكس بيعمل قيد عكسي مش حذف."],
            ),
            _node(
                "books.coa", "دليل الحسابات", "شجرة الحسابات",
                "شجرة الحسابات وأرصدتها وطبيعة كل حساب.",
                ICON_TREE,
                [_s("دليل الحسابات", "accounts_tree",
                    ["account_create", "account_edit", "account_archive"],
                    icon=ICON_TREE)],
                defaults=["الحساب اللي عليه حركة مينفعش يتحذف."],
            ),
            _node(
                "books.budgets", "الموازنات", "خطة السنة",
                "موازنة تقديرية لكل حساب ومقارنتها بالفعلي.",
                ICON_BUDGET,
                [_s("الموازنات", "budget_list", icon=ICON_BUDGET)],
                defaults=["المقارنة بالفعلي في تطبيق التقارير."],
            ),
            _node(
                "books.centers", "مراكز التكلفة", "توزيع التكلفة",
                "مراكز التكلفة اللي بتتحمّل عليها القيود.",
                ICON_CENTER,
                [_s("مراكز التكلفة", "cost_center_list", icon=ICON_CENTER)],
                defaults=["مركز التكلفة الافتراضي بيتحدد من إعدادات الشركة."],
            ),
            _node(
                "books.assets", "الأصول الثابتة", "إهلاك",
                "الأصول وإهلاكها الدوري.",
                ICON_ASSET,
                [_s("الأصول الثابتة", "asset_list", ["asset_depreciate"], icon=ICON_ASSET)],
                defaults=["الإهلاك بيتعمل بأمر من الشاشة، مش تلقائي."],
            ),
            _node(
                "books.periods", "الفترات المالية", "قفل الشهر",
                "الفترات المالية وقفلها.",
                ICON_PERIOD,
                [_s("الفترات المالية", "periods", ["period_close", "fiscal_year_create", "fiscal_year_close"], icon=ICON_PERIOD)],
                defaults=["بعد قفل الفترة مينفعش يترحّل عليها قيد جديد."],
            ),
        ],
        intro="الدفتر العام: من شجرة الحسابات لحد القفل. ده أساس كل رقم في التقارير.",
        defaults=["الحسابات أساسية ومينفعش تتوقف."],
    ),
    _node(
        "reports", "التقارير", "أرقام الشركة",
        "ميزان المراجعة، الميزانية، الدخل، التدفق النقدي، الأعمار، المبيعات، "
        "الانحراف، الموازنة مقابل الفعلي، وكشوف الحسابات.",
        ICON_REPORT,
        [],
        required=True,
        children=[
            _node(
                "reports.financial", "التقارير المالية", "القوائم الأربعة",
                "ميزان المراجعة، الميزانية العمومية، قائمة الدخل، والتدفق النقدي.",
                ICON_REPORT,
                [
                    _s("ميزان المراجعة", "trial_balance", ["export_trial_balance"], icon=ICON_REPORT),
                    _s("الميزانية العمومية", "balance_sheet", ["export_balance_sheet"], icon=ICON_REPORT),
                    _s("قائمة الدخل", "income_statement", ["export_income_statement"], icon=ICON_REPORT),
                    _s("التدفق النقدي", "cash_flow", ["export_cash_flow"], icon=ICON_CASHFLOW),
                ],
                defaults=["التقارير بتفتح على كل الفترات لحد النهارده، والفترة بتتحدد من الشاشة."],
            ),
            _node(
                "reports.aging", "الأعمار والكشوف", "مين عليه فلوس",
                "أعمار الديون، كشف حساب الطرف، وكشف الحساب.",
                ICON_AGING,
                [
                    _s("أعمار الديون", "aging_report", ["export_aging"], icon=ICON_AGING),
                    _s("كشف حساب طرف", "party_statement", ["export_party_statement"], icon=ICON_AGING, hidden=True),
                    _s("كشف حساب", "account_statement", icon=ICON_AGING, hidden=True),
                ],
                defaults=["كشف الحساب بيتفتح بلينك مباشر من العميل أو الحساب."],
            ),
            _node(
                "reports.sales", "تقارير المبيعات", "البيع بالتفصيل",
                "تقرير المبيعات بالفترة والعميل.",
                ICON_REPORT,
                [_s("تقرير المبيعات", "sales_report", ["export_sales"], icon=ICON_REPORT)],
                defaults=["التقرير بيقرأ من الفواتير المرحّلة."],
            ),
            _node(
                "reports.budget", "تقارير الموازنة", "خطة مقابل فعلي",
                "انحراف الموازنة، موازنة مقابل فعلي، والقيود بدون مركز تكلفة.",
                ICON_BUDGET,
                [
                    _s("انحراف الموازنة", "variance_report", ["export_variance"], icon=ICON_BUDGET),
                    _s("موازنة مقابل فعلي", "budget_vs_actual", icon=ICON_BUDGET),
                    _s("بدون مركز تكلفة", "no_cost_center", icon=ICON_CENTER),
                ],
                defaults=["الانحراف بيتحسب على نفس فترة الموازنة."],
            ),
            _node(
                "reports.stock", "تقارير المخزون", "إيه اللي هينقص",
                "أصناف قربت تخلص حسب حد الطلب.",
                ICON_STOCK,
                [_s("أصناف هتنقص", "reorder_report", icon=ICON_STOCK)],
                defaults=["بيظهر الأصناف اللي رصيدها تحت حد الطلب."],
            ),
            _node(
                "reports.payroll", "تقارير الرواتب", "تكلفة الرواتب",
                "تقرير مسيرات الرواتب.",
                ICON_PAYROLL,
                [_s("تقرير الرواتب", "payroll_report", icon=ICON_PAYROLL)],
                defaults=["التقرير بيقرأ من المسيرات المرحّلة."],
            ),
        ],
        intro="التقارير متجمّعة بحسب السؤال: القوائم، الأعمار، المبيعات، الموازنة، "
              "المخزون، والرواتب.",
        defaults=["التقارير أساسية ومينفعش تتوقف."],
    ),
    _node(
        "hr", "الموارد البشرية", "الموظفون والرواتب",
        "الموظفون ومسيرات الرواتب بضريبة وتأمينات ٢٠٢٤/٢٠٢٥.",
        ICON_PAYROLL,
        [],
        default=False,
        children=[
            _node(
                "hr.payroll", "الرواتب", "مسير كل شهر",
                "مسير رواتب شهري، حسابه، وترحيله.",
                ICON_PAYROLL,
                [_s("الرواتب", "run_list",
                    ["run_detail", "run_create", "run_post"], icon=ICON_PAYROLL)],
                actions=[_a("مسير جديد", "run_create", "primary")],
                defaults=["المسير بيتحسب بضريبة وتأمينات ٢٠٢٤/٢٠٢٥، والترحيل بعده."],
            ),
            _node(
                "hr.employees", "الموظفون", "ملفات الموظفين",
                "بيانات الموظف والراتب والتأمينات.",
                ICON_EMPLOYEE,
                [_s("الموظفون", "employee_list", icon=ICON_EMPLOYEE)],
                defaults=["الموظف لازم يكون له راتب أساسي قبل ما يدخل مسير."],
            ),
        ],
        intro="الموظفين ورواتبهم. تقرير الرواتب في تطبيق التقارير.",
        defaults=["الموارد البشرية مقفولة افتراضيًا."],
    ),
    _node(
        "admin", "الإدارة", "إعدادات الشركة",
        "الفريق، الصلاحيات، الأمان، الطباعة، الضرائب، الحقول المخصصة، "
        "حالة النظام، الاستيراد، التدقيق، والموافقات.",
        ICON_SETTINGS,
        [],
        required=True,
        children=[
            _node(
                "admin.team", "الفريق والصلاحيات", "مين يعمل إيه",
                "أعضاء الفريق وأدوارهم وصلاحيات المستندات.",
                ICON_TEAM,
                [_s("الفريق", "team", icon=ICON_TEAM),
                 _s("صلاحيات المستندات", "document_permissions", icon=ICON_LOCK)],
                defaults=["الدور بيحدد الصلاحيات، وصلاحيات المستندات بتزيد عليها."],
            ),
            _node(
                "admin.security", "الأمان", "دخول بخطوتين",
                "التحقق بخطوتين وأكواد الاسترجاع.",
                ICON_LOCK,
                [_s("التحقق بخطوتين", "mfa_setup", ["mfa_confirm", "mfa_disable"], icon=ICON_LOCK)],
                defaults=["التحقق بخطوتين اختياري لكل مستخدم."],
            ),
            _node(
                "admin.taxes", "الضرائب", "قوالب الضريبة",
                "قوالب الضريبة اللي بتتطبق على بنود الفواتير.",
                ICON_TAX,
                [_s("قوالب الضريبة", "tax_template_list", icon=ICON_TAX)],
                defaults=["القالب بيتحدد على بند الفاتورة."],
            ),
            _node(
                "admin.custom", "التخصيص", "حقول وهوية الطباعة",
                "حقول مخصصة على المستندات، وهوية الطباعة.",
                ICON_FIELD,
                [_s("حقول مخصصة", "custom_field_list", icon=ICON_FIELD),
                 _s("هوية الطباعة", "print_settings", icon=ICON_PRINT)],
                defaults=["الحقل المخصص بيتعرّف مرة لكل شركة، والقيمة بتتخزن على المستند."],
            ),
            _node(
                "admin.system", "النظام والبيانات", "حالة، تدقيق، استيراد",
                "حالة النظام، سلسلة التدقيق، استيراد البيانات، وحذف/عكس مجموعة.",
                ICON_GAUGE,
                [_s("حالة النظام", "system_status", icon=ICON_GAUGE),
                 _s("سلسلة التدقيق", "audit", icon=ICON_AUDIT),
                 _s("استيراد بيانات", "import_start", icon=ICON_IMPORT),
                 _s("حذف/عكس مجموعة", "bulk_tools", icon=ICON_BULK)],
                defaults=["أدوات الحذف بتشتغل بمعاينة وحدود صريحة، مش حذف مباشر."],
            ),
            _node(
                "admin.approvals", "الموافقات", "موافقة قبل التنفيذ",
                "طلبات الموافقة وقراراتها.",
                ICON_APPROVAL,
                [_s("الموافقات", "approvals", ["approval_decide"], icon=ICON_APPROVAL)],
                defaults=["الطلب المستني بيفضل ظاهر لحد ما يتقرر."],
            ),
        ],
        intro="إعدادات الشركة اللي بتتحكم في كل التطبيقات التانية.",
        defaults=["الإدارة أساسية ومينفعش تتوقف."],
    ),
    _node(
        "support", "الدعم", "تذاكر المساعدة",
        "تذاكر الدعم بمسار حالات وسجل.",
        ICON_TICKET,
        [],
        default=False,
        children=[
            _node(
                "support.tickets", "تذاكر الدعم", "مشكلة ومتابعتها",
                "تذكرة بمسار حالات وسجل ردود.",
                ICON_TICKET,
                [_s("تذاكر الدعم", "ticket_list", ["ticket_detail"], icon=ICON_TICKET)],
                defaults=["التذكرة بتتحرك على مسار الحالات، وكل تغيير بيتسجل."],
            ),
        ],
        intro="أول تطبيق نقدر نشيله من غير أي أثر على المحاسبة.",
        defaults=["الدعم مقفول افتراضيًا."],
    ),
]

# ---------------------------------------------------------------------------
# فهارس الشجرة — كل الشاشات بتتكلم من هنا، مش من APPS مباشرة.
# ---------------------------------------------------------------------------

APP_BY_KEY = {app["key"]: app for app in APPS}
APP_KEYS = [app["key"] for app in APPS]
REQUIRED_KEYS = [app["key"] for app in APPS if app["required"]]
DEFAULT_KEYS = [app["key"] for app in APPS if app["default"]]

NODE_BY_KEY = {}
PARENT_OF = {}
CHILDREN_OF = {}

for _app in APPS:
    _app.setdefault("parent", None)
    NODE_BY_KEY[_app["key"]] = _app
    PARENT_OF[_app["key"]] = None
    CHILDREN_OF[_app["key"]] = [child["key"] for child in _app["children"]]
    for _child in _app["children"]:
        _child["parent"] = _app["key"]
        NODE_BY_KEY[_child["key"]] = _child
        PARENT_OF[_child["key"]] = _app["key"]
        CHILDREN_OF[_child["key"]] = []

NODE_KEYS = list(NODE_BY_KEY)

for _key, _node in NODE_BY_KEY.items():
    _routes = []
    for _screen in _node["screens"]:
        _routes.extend(_screen["match"])
    _node["routes"] = _routes

# مسارات مش خاضعة لأي تطبيق: الدخول والخروج، تبديل الشركة، الصحة، والـAPI.
ALWAYS_ALLOWED = {
    "login", "logout", "register", "company_create", "company_switch", "mfa_verify",
    "login_lookup", "login_send_code", "login_verify_code", "healthz", "api_health",
    "api_trial_balance",
}

ROUTE_APP = {}
for _key, _node in NODE_BY_KEY.items():
    for _name in _node["routes"]:
        ROUTE_APP[_name] = _key


def app_for_route(url_name):
    """مفتاح التطبيق المسؤول عن مسار، أو None لو المسار عام."""
    if not url_name or url_name in ALWAYS_ALLOWED:
        return None
    return ROUTE_APP.get(url_name)


def node(key):
    return NODE_BY_KEY.get(key)


def parent_key(key):
    return PARENT_OF.get(key)


def children_of(key):
    return [NODE_BY_KEY[child] for child in CHILDREN_OF.get(key, [])]


def ancestors(key):
    """سلسلة الآباء من الأعلى للأدنى، من غير العقدة نفسها."""
    chain = []
    current = PARENT_OF.get(key)
    while current:
        chain.append(current)
        current = PARENT_OF.get(current)
    return list(reversed(chain))


def app_label(key):
    """اسم التطبيق الرئيسي اللي العقدة بتتبعه (لو العقدة رئيسية بيرجّع اسمها)."""
    if key is None:
        return ""
    root = key
    while PARENT_OF.get(root):
        root = PARENT_OF[root]
    return NODE_BY_KEY[root]["name"] if root in NODE_BY_KEY else ""


def node_label(key):
    found = NODE_BY_KEY.get(key)
    return found["name"] if found else ""


def route_names():
    """كل أسماء المسارات المربوطة بتطبيق، للاختبارات والتغطية."""
    return dict(ROUTE_APP)


__all__ = [
    "APPS", "APP_BY_KEY", "APP_KEYS", "REQUIRED_KEYS", "DEFAULT_KEYS",
    "NODE_BY_KEY", "NODE_KEYS", "PARENT_OF", "CHILDREN_OF", "ROUTE_APP", "ALWAYS_ALLOWED",
    "app_for_route", "node", "parent_key", "children_of", "ancestors",
    "app_label", "node_label", "route_names",
]
