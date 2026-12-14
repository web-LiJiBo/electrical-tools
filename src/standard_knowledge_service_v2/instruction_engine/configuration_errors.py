"""Location metadata for existing configuration failures; no validation decisions."""
from contextlib import contextmanager


_UNSET = object()
_ROOTS = {'devices', 'instructions', 'bindings', 'definitions'}


class ConfigurationError(ValueError):
    def __init__(self, message, *, path=(), code='configuration_invalid', current=_UNSET,
                 expected=_UNSET, field_label=None, **context):
        super().__init__(message)
        self.details = dict(message=message, code=code, path=list(path), **context)
        for key, value in (('current', current), ('expected', expected)):
            if value is not _UNSET:
                self.details[key] = value
        if field_label:
            self.details['field_label'] = field_label


@contextmanager
def configuration_context(*, path=(), **context):
    try:
        yield
    except ValueError as exc:
        # Preserve exception subclasses: callers distinguish repairable historical
        # name collisions from errors that prevent loading configuration.
        if not hasattr(exc, 'details'):
            exc.details = dict(message=str(exc), code='configuration_invalid', path=[])
        location = exc.details.get('path', [])
        if not location or location[0] not in _ROOTS:
            exc.details['path'] = [*path, *location]
        for key, value in context.items():
            if value is not None:
                exc.details.setdefault(key, value)
        raise


def error_details(exc):
    return dict(getattr(exc, 'details', {'message': str(exc)}))
