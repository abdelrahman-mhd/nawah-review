#!/usr/bin/env python3
"""يولّد docs/apps.md من سجل التطبيقات، فالخريطة والدوك مش بيتفرقوا أبدًا.

    python3 scripts/gen_apps_doc.py

السجل (`backend/apps/core/app_registry.py`) مالوش أي اعتماد على Django،
فالسكربت بيشتغل بـpython خالص من غير إعدادات.
"""
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "backend" / "apps" / "core" / "app_registry.py"


def load_registry():
    spec = importlib.util.spec_from_file_location("app_registry", REGISTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def screens(node):
    return [screen for screen in node["screens"] if not screen.get("hidden")]


def render(reg):
    lines = []
    add = lines.append
    add("# تطبيقات بوصلة")
    add("")
    add("المنتج مقسّم لتطبيقات: **تطبيق رئيسي**، وجوّه **تطبيقات فرعية** (خصائص) "
        "بتتفعّل لوحدها. المستخدم بيشوف المفعّل بس، والتفعيل بيتم من تطبيق "
        "«إدارة التطبيقات».")
    add("")
    add("التقسيم **تنظيم واجهة مش فصل بيانات**: كل البيانات معزولة بالشركة أصلًا، "
        "وإيقاف تطبيق أو تطبيق فرعي بيخفي شاشاته وقوائمه ولا يمسح صفًا واحدًا "
        "ولا بيغيّر أي ترحيل أو رصيد.")
    add("")
    add("## القواعد")
    add("")
    add("- **المفعّل بس هو اللي يظهر**: في المشغّل، وفي القائمة الجانبية، وفي المسارات.")
    add("- **الأب بيحكم الفرعي**: لو التطبيق الرئيسي مقفول، كل تطبيقاته الفرعية مقفولة، "
        "وحالتها المحفوظة بترجع زي ما كانت أول ما الأب يتفعّل.")
    add("- **الأساسي مينفعش يتوقف**: " + "، ".join(
        f"`{key}` ({reg.APP_BY_KEY[key]['name']})" for key in reg.REQUIRED_KEYS) + ".")
    add("- **كل شاشة ليها مكان واحد**: `ROUTE_APP` بيغطي كل مسارات المنتج، "
        "واختبار `tests/test_app_tree.py` بيفشل لو ظهرت شاشة برّه الشجرة.")
    add("")
    add("## الشجرة")
    add("")
    add("| التطبيق الرئيسي | الحالة | تطبيقات فرعية | شاشات |")
    add("| --- | --- | --- | --- |")
    for key in reg.APP_KEYS:
        app = reg.APP_BY_KEY[key]
        if app["required"]:
            state = "أساسي"
        elif app["default"]:
            state = "افتراضي"
        else:
            state = "اختياري"
        children = reg.children_of(key)
        add(f"| **{app['name']}** `{key}` | {state} | {len(children)} | "
            f"{len(app['routes'])} |")
    add("")
    add("## أول ما تفتح كل تطبيق")
    add("")
    add("كل تطبيق بيحدد: الشاشات اللي بتظهر، الأزرار اللي في أول الصفحة، "
        "والافتراضيات اللي بيمشي عليها.")
    add("")
    for key in reg.APP_KEYS:
        app = reg.APP_BY_KEY[key]
        add(f"### {app['name']} — `{key}`")
        add("")
        add(f"*{app['tagline']}*. {app['home']['intro']}")
        add("")
        children = reg.children_of(key)
        if children:
            add("**تطبيقات فرعية:**")
            add("")
            add("| التطبيق الفرعي | إيه اللي جواه | شاشاته |")
            add("| --- | --- | --- |")
            for child in children:
                names = "، ".join(screen["label"] for screen in screens(child))
                add(f"| **{child['name']}** `{child['key']}` | {child['tagline']} | {names} |")
            add("")
        if screens(app):
            add("**شاشات التطبيق نفسه:** " + "، ".join(s["label"] for s in screens(app)))
            add("")
        if app["home"]["actions"]:
            add("**الأزرار:** " + "، ".join(a["label"] for a in app["home"]["actions"]))
            add("")
        add("**الافتراضيات:**")
        add("")
        for line in app["home"]["defaults"]:
            add(f"- {line}")
        add("")
        for child in children:
            if not child["home"]["defaults"]:
                continue
            add(f"**{child['name']}:**")
            add("")
            for line in child["home"]["defaults"]:
                add(f"- {line}")
            add("")
    add("## إدارة التطبيقات")
    add("")
    add("تطبيق `catalog` — «إدارة التطبيقات» — هو المكان الوحيد اللي بيتغيّر منه "
        "شكل المنتج لشركة:")
    add("")
    add("- **شجرة التطبيقات**: كل تطبيق رئيسي وتحته تطبيقاته الفرعية، وكل عقدة "
        "ليها زر تفعيل/إيقاف وحالتها (مفعّل / موقوف / أساسي / مع الأب).")
    add("- **متاح لتركيبه**: التطبيقات الرئيسية المقفولة، بزر تفعيل واحد.")
    add("- **الأثر فوري**: المشغّل والقائمة والمسارات بتتغيّر من نفس المكان، "
        "وكل تغيير بيتسجل في سلسلة التدقيق (`app.enabled` / `app.disabled`).")
    add("")
    add("## التخزين")
    add("")
    add("- `CompanyApp`: صف لكل عقدة لكل شركة عند أول تغيير عن الافتراضي. "
        "غياب الصف = الافتراضي، فالشركات الموجودة بتاخد الافتراضي من غير ترحيل. "
        "الشركة الجديدة بتتزرع لها كل الصفوف (`seed_defaults`).")
    add("- `apps/core/app_registry.py`: المصدر الوحيد للشجرة (الأسماء، الأيقونات، "
        "الشاشات، الأزرار، الافتراضيات، والمسارات).")
    add("- `apps/core/app_access.py`: قراءة وكتابة التفعيل، ووراثة الأب للفرعي.")
    add("- `AppAccessMiddleware`: بيحوّل المسار لعقدته، ولو مقفولة بيرجّع صفحة "
        "`403` باسم التطبيق وأبوه — مش `404`.")
    add("")
    add("## التغطية")
    add("")
    add("`tests/test_app_tree.py` بيتأكد من: تغطية كل مسارات المنتج، عدم تكرار "
        "شاشة بين تطبيقين، وراثة الأب للفرعي، حجب المسارات، صفحات التطبيقات، "
        "وشاشة إدارة التطبيقات. `tests/test_apps_split.py` فيه اختبارات التقسيم "
        "الأصلي (٢٢ اختبارًا).")
    add("")
    return "\n".join(lines)


def main():
    reg = load_registry()
    target = ROOT / "docs" / "apps.md"
    target.write_text(render(reg), encoding="utf-8")
    nodes = len(reg.NODE_BY_KEY)
    routes = len(reg.ROUTE_APP)
    print(f"كتبت {target} — {len(reg.APP_KEYS)} تطبيق رئيسي، {nodes - len(reg.APP_KEYS)} فرعي، "
          f"{routes} مسار.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
