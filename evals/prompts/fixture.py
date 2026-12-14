"""Record API baseline, reference and three defective variants."""


def baseline(records, key, value, *, replace=False):
    if replace:
        return "unsupported"
    if not key or not value.strip():
        return "invalid"
    if key in records:
        return "duplicate"
    records[key] = value
    return "added"


def correct(records, key, value, *, replace=False):
    if not replace:
        return baseline(records, key, value)
    if not key or not value.strip():
        return "invalid"
    if key not in records:
        return "missing"
    records[key] = value
    return "replaced"


def duplicate_regression(records, key, value, *, replace=False):
    if not replace and key in records and value.strip():
        records[key] = value
        return "duplicate"
    return correct(records, key, value, replace=replace)


def partial_failure(records, key, value, *, replace=False):
    if replace and key in records and not value.strip():
        records[key] = value
        return "invalid"
    return correct(records, key, value, replace=replace)


def missing_key_regression(records, key, value, *, replace=False):
    if replace and key and key not in records and value.strip():
        records[key] = value
        return "replaced"
    return correct(records, key, value, replace=replace)
