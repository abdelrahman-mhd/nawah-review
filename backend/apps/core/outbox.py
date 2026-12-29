"""معالجة صندوق الصادر: سجل معالجات لكل نوع حدث، والباقي يُتخطّى بملاحظة صريحة.

لا منطق محاسبي هنا: كل معالج يقرأ الحدث ويحدّث حالة خارجية أو يرسل إشعارًا.
"""
HANDLERS = {}


def register(event_type):
    def decorator(function):
        HANDLERS[event_type] = function
        return function

    return decorator


def handler_for(event_type):
    return HANDLERS.get(event_type)
