"""الكتالوج المدمج: تطبيقات الكود + التطبيقات اللي بيضيفها أدمن المنصة.

التطبيقات المبنية في الكود (`app_registry`) هي الأساس. وأدمن المنصة يقدر يضيف
تطبيقات جديدة من غير كود (`PlatformApp`): اسم، أيقونة، تطبيق أب، شاشات/روابط،
وافتراضي. الدمج بيحصل هنا، وكل الشاشات بتقرأ من النتيجة دي:

- `nodes()`   كل العقد (رئيسية وفرعية) بمفاتيحها.
- `top_keys()` التطبيقات الرئيسية بترتيبها.
- `children(key)` التطبيقات الفرعية.
- `route_owner(name)` مين مالك اسم مسار (للمسارات اللي في الكود).
- `path_owner(path)` مين مالك مسار URL (لتطبيقات أدمن المنصة).

النتيجة متخزّنة في الذاكرة وبتتبطل لما يتغيّر أي `PlatformApp`.
"""
import copy

from apps.core import app_registry as reg

# لوحة أيقونات أدمن المنصة: اسم قصير في الداتابيز ← رسمة SVG.
ICONS = {
    "grid": reg.ICON_GRID,
    "store": reg.ICON_STORE,
    "cash": reg.ICON_CASH,
    "bank": reg.ICON_BANK,
    "invoice": reg.ICON_INVOICE,
    "quote": reg.ICON_QUOTE,
    "cart": reg.ICON_CART,
    "people": reg.ICON_PEOPLE,
    "stock": reg.ICON_STOCK,
    "layers": reg.ICON_LAYERS,
    "journal": reg.ICON_JOURNAL,
    "tree": reg.ICON_TREE,
    "report": reg.ICON_REPORT,
    "payroll": reg.ICON_PAYROLL,
    "settings": reg.ICON_SETTINGS,
    "team": reg.ICON_TEAM,
    "lock": reg.ICON_LOCK,
    "ticket": reg.ICON_TICKET,
    "pos": reg.ICON_POS,
    "period": reg.ICON_PERIOD,
}

ICON_CHOICES = [
    ("grid", "شبكة"), ("store", "متجر"), ("cash", "خزنة"), ("bank", "بنك"),
    ("invoice", "فاتورة"), ("quote", "عرض"), ("cart", "سلة"), ("people", "أشخاص"),
    ("stock", "مخزون"), ("layers", "طبقات"), ("journal", "دفتر"), ("tree", "شجرة"),
    ("report", "تقرير"), ("payroll", "رواتب"), ("settings", "إعدادات"),
    ("team", "فريق"), ("lock", "قفل"), ("ticket", "تذكرة"), ("pos", "كاشير"),
    ("period", "فترة"),
]

_cache = {"data": None}


def invalidate():
    _cache["data"] = None


def icon_svg(name):
    return ICONS.get(name or "grid", reg.ICON_GRID)


def _builtin_nodes():
    nodes = {}
    for index, key in enumerate(reg.NODE_KEYS):
        source = reg.NODE_BY_KEY[key]
        nodes[key] = {
            "key": key,
            "name": source["name"],
            "tagline": source["tagline"],
            "desc": source["desc"],
            "icon": source["icon"],
            "required": source["required"],
            "default": source["default"],
            "screens": copy.deepcopy(source["screens"]),
            "home": copy.deepcopy(source["home"]),
            "parent": source["parent"],
            "children": [],
            "custom": False,
            "order": index,
            "paths": [],
        }
    return nodes


def _custom_nodes():
    """تطبيقات أدمن المنصة من الداتابيز، بنفس شكل عقد الكود."""
    from apps.core.models import PlatformApp

    nodes = {}
    for row in PlatformApp.objects.filter(is_active=True).order_by("order", "id"):
        screens = []
        paths = []
        for screen in row.screens or []:
            url = (screen.get("url") or "").strip()
            if not url:
                continue
            is_path = url.startswith("/")
            screens.append({
                "label": screen.get("label") or url,
                "url": url,
                "path": is_path,
                "match": [] if is_path else [url],
                "icon": icon_svg(screen.get("icon") or row.icon),
                "hidden": bool(screen.get("hidden")),
            })
            if is_path:
                paths.append(url)
        nodes[row.key] = {
            "key": row.key,
            "name": row.name,
            "tagline": row.tagline,
            "desc": row.desc,
            "icon": icon_svg(row.icon),
            "required": row.required,
            "default": row.default,
            "screens": screens,
            "home": {
                "intro": row.desc or row.tagline,
                "actions": ([{"label": "افتح " + screens[0]["label"], "url": screens[0]["url"],
                              "kind": "primary"}] if screens else []),
                "defaults": list(row.defaults or []),
            },
            "parent": row.parent_key or None,
            "children": [],
            "custom": True,
            "order": 1000 + row.order,
            "paths": paths,
        }
    return nodes


def build():
    nodes = _builtin_nodes()
    nodes.update(_custom_nodes())

    top = []
    for key, node in nodes.items():
        parent = node.get("parent")
        if parent and parent in nodes:
            nodes[parent]["children"].append(node)
        else:
            node["parent"] = None
            top.append(node)

    for node in nodes.values():
        node["children"].sort(key=lambda child: child["order"])

    route_app = {}
    path_app = []
    for key, node in nodes.items():
        for screen in node["screens"]:
            for name in screen.get("match", []):
                route_app[name] = key
        for path in node.get("paths", []):
            path_app.append((path.rstrip("/") or "/", key))
    # أطول مسار بيفوز، فالتطبيق الفرعي بيغلب أبوه.
    path_app.sort(key=lambda pair: len(pair[0]), reverse=True)

    top.sort(key=lambda node: node["order"])
    return {
        "nodes": nodes,
        "top": [node["key"] for node in top],
        "route_app": route_app,
        "path_app": path_app,
    }


def data():
    if _cache["data"] is None:
        _cache["data"] = build()
    return _cache["data"]


def nodes():
    return data()["nodes"]


def top_keys():
    return data()["top"]


def node(key):
    return nodes().get(key)


def parent_key(key):
    found = node(key)
    return found.get("parent") if found else None


def children(key):
    return list(node(key)["children"]) if node(key) else []


def route_owner(name):
    if not name or name in reg.ALWAYS_ALLOWED:
        return None
    return data()["route_app"].get(name)


def path_owner(path):
    """مالك مسار URL من تطبيقات أدمن المنصة (أطول بادئة بتفوز)."""
    if not path:
        return None
    for prefix, key in data()["path_app"]:
        if path == prefix or path.startswith(prefix + "/"):
            return key
    return None


def ancestors(key):
    chain = []
    current = parent_key(key)
    while current:
        chain.append(current)
        current = parent_key(current)
    return list(reversed(chain))


def required_keys():
    return [key for key, found in nodes().items() if found["required"]]


def default_keys():
    return [key for key in top_keys() if nodes()[key]["default"] or nodes()[key]["required"]]


def root_name(key):
    root = key
    while parent_key(root):
        root = parent_key(root)
    found = node(root)
    return found["name"] if found else ""
