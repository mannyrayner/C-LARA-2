"""Versioned monthly estimates in private persistent storage, outside releases.

This is an accounting input, not a credit balance or a provider billing claim.
Only the staff view writes it. Reads never create or repair a missing schedule.
"""
import json
import os
import re
import tempfile
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from .storage import root


class Unavailable(ValueError):
    pass


class Conflict(ValueError):
    pass


def amount(value, *, positive=False):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise Unavailable('Invalid accounting amount.')
    if not result.is_finite() or result < 0 or result > 1000000 or (positive and not result):
        raise Unavailable('Invalid accounting amount.')
    return result


def validate_month(value):
    if not isinstance(value, str) or not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', value):
        raise Unavailable('Use a month in YYYY-MM format.')
    return value


def validate_row(row):
    if not isinstance(row, dict):
        raise Unavailable('Invalid monthly estimate.')
    result = {key: str(amount(row.get(key), positive=key == 'usd_per_aud'))
              for key in ('pro_usd', 'aws_aud', 'usd_per_aud')}
    for key in ('rate_date', 'rate_source'):
        value = row.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 300:
            raise Unavailable('An exchange-rate date and source are required.')
        result[key] = value.strip()
    try:
        from datetime import date
        date.fromisoformat(result['rate_date'])
    except ValueError:
        raise Unavailable('Use an exchange-rate date in YYYY-MM-DD format.')
    return result


def path():
    directory = root() / '_statistics'
    if directory.is_symlink():
        raise Unavailable('The accounting directory is unavailable.')
    return directory / 'overheads.json'


def load():
    target = path()
    if target.is_symlink():
        raise Unavailable('The accounting schedule is unavailable.')
    try:
        if target.stat().st_size > 1024 * 1024:
            raise Unavailable('The accounting schedule is too large.')
        data = json.loads(target.read_text(encoding='utf-8'))
        if data.get('schema') != 1 or type(data.get('revision')) is not int or data['revision'] < 0:
            raise ValueError()
        if not isinstance(data.get('months'), dict) or not isinstance(data.get('history'), list):
            raise ValueError()
        data['months'] = {validate_month(k): validate_row(v) for k, v in data['months'].items()}
        return data
    except FileNotFoundError:
        return {'schema': 1, 'revision': 0, 'months': {}, 'history': []}
    except (OSError, ValueError, TypeError, AttributeError):
        raise Unavailable('The accounting schedule could not be read. It has not been changed.')


@contextmanager
def locked(target):
    """Unix advisory lock across Gunicorn processes; local tests use the same path."""
    import fcntl
    directory = target.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = directory / 'overheads.lock'
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def save_month(month, row, *, revision, actor):
    month, row = validate_month(month), validate_row(row)
    target = path()
    with locked(target):
        data = load()
        if data['revision'] != revision:
            raise Conflict('The schedule changed. Reload before saving.')
        data['history'].append({'month': month, 'previous': data['months'].get(month),
            'replacement': row, 'actor': actor, 'at': timezone.now().isoformat()})
        data['months'][month] = row
        data['revision'] += 1
        fd, temporary = tempfile.mkstemp(prefix='overheads-', dir=target.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, ensure_ascii=False, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return data


def pool(row):
    return amount(row['pro_usd']) + amount(row['aws_aud']) * amount(row['usd_per_aud'], positive=True)
