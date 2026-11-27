"""CSV normalization and matching rules, independent of HTTP and storage."""
import csv
import hashlib
import io
import re
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

MAX_ROWS = 5000
MAX_AMOUNT = 10_000_000_000  # integer paise
DATE_FORMATS = {'DMY': '%d/%m/%Y', 'MDY': '%m/%d/%Y', 'ISO': '%Y-%m-%d'}


def parse_csv(text):
    if len(text.encode('utf-8')) > 5 * 1024 * 1024:
        raise ValueError('CSV must be at most 5 MB.')
    text = text.lstrip('\ufeff')
    if '\x00' in text:
        raise ValueError('Choose a UTF-8 CSV file, not an Excel workbook.')
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel
    try:
        rows = list(csv.reader(io.StringIO(text, newline=''), dialect, strict=True))
    except csv.Error as exc:
        raise ValueError('The CSV contains malformed quoting.') from exc
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ValueError('Include a header and at least one data row.')
    headers = [h.strip() for h in rows[0]]
    if not all(headers) or len(set(headers)) != len(headers):
        raise ValueError('Column headings must be nonempty and unique.')
    if len(headers) > 50 or len(rows) - 1 > MAX_ROWS:
        raise ValueError('Limit each import to 50 columns and 5,000 data rows.')
    return headers, rows[1:]


def amount_paise(raw, blank_zero=False):
    raw = str(raw).strip().replace('₹', '').strip()
    if blank_zero and raw in ('', '-'):
        return 0
    # Accept ungrouped, western grouping and Indian grouping, never decimal commas.
    if not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d{1,2})?', raw):
        raise ValueError('Use a nonnegative amount with at most two decimals (e.g. 1,250.50).')
    try:
        value = Decimal(raw.replace(',', '')) * 100
    except InvalidOperation as exc:
        raise ValueError('Invalid amount.') from exc
    if value > MAX_AMOUNT:
        raise ValueError('Amount exceeds ₹10 crore.')
    return int(value)


def fingerprint(account, day, description, amount, kind):
    parts = [account.strip().casefold(), day, ' '.join(description.split()).casefold(), str(amount), kind]
    return hashlib.sha256('\x1f'.join(parts).encode()).hexdigest()


def normalize(text, mapping, date_format, account, existing=()):
    headers, rows = parse_csv(text)
    if date_format not in DATE_FORMATS:
        raise ValueError('Choose DMY, MDY or ISO date format.')
    if not account.strip() or len(account.strip()) > 80:
        raise ValueError('Give this statement an account label of 1–80 characters.')
    if not mapping.get('date') or not mapping.get('description') or not (mapping.get('debit') or mapping.get('credit')):
        raise ValueError('Map date, description, and at least one of debit or credit.')
    selected = [mapping.get(k) for k in ('date', 'description', 'debit', 'credit') if mapping.get(k)]
    if len(set(selected)) != len(selected) or any(x not in headers for x in selected):
        raise ValueError('Each mapped column must exist and be used only once.')
    seen = set(existing)
    result = []
    for number, cells in enumerate(rows, 2):
        item = {'row': number, 'valid': False, 'duplicate': False, 'error': ''}
        try:
            if len(cells) != len(headers):
                raise ValueError('Row has a different number of columns than the header.')
            values = dict(zip(headers, cells))
            value = lambda key: values[mapping[key]].strip() if mapping.get(key) else ''
            raw_date = value('date')
            pattern = r'\d{4}-\d{2}-\d{2}' if date_format == 'ISO' else r'\d{1,2}/\d{1,2}/\d{4}'
            if not re.fullmatch(pattern, raw_date):
                raise ValueError('Date does not match the selected format.')
            try:
                day = datetime.strptime(raw_date, DATE_FORMATS[date_format]).date()
            except ValueError as exc:
                raise ValueError('Invalid calendar date.') from exc
            if day > date.today():
                raise ValueError('Future dates are not supported.')
            description = value('description')
            if not description or len(description) > 240:
                raise ValueError('Description must contain 1–240 characters.')
            debit = amount_paise(value('debit'), True)
            credit = amount_paise(value('credit'), True)
            if bool(debit) == bool(credit):
                raise ValueError('Exactly one of debit or credit must be greater than zero.')
            amount, kind = (debit, 'debit') if debit else (credit, 'credit')
            fp = fingerprint(account, day.isoformat(), description, amount, kind)
            item.update(valid=True, date=day.isoformat(), description=description, amount=amount,
                        kind=kind, account=account.strip(), fingerprint=fp, duplicate=fp in seen)
            seen.add(fp)
        except ValueError as exc:
            item['error'] = str(exc)
        result.append(item)
    return result


def candidates(statement, ledger):
    result = []
    for entry in ledger:
        if entry.get('statement_id') is not None or entry['account'].casefold() != statement['account'].casefold():
            continue
        days = abs((date.fromisoformat(entry['date']) - date.fromisoformat(statement['date'])).days)
        if days > 3 or entry['kind'] != statement['kind'] or entry['amount'] != statement['amount']:
            continue
        similarity = SequenceMatcher(None, entry['description'].casefold(), statement['description'].casefold()).ratio()
        result.append({**entry, 'days_apart': days, 'score': round(70 + 20 * similarity + 10 * (3-days)/3),
                       'reason': f'Exact amount and direction; dates {days} day(s) apart.'})
    return sorted(result, key=lambda r: (-r['score'], r['id']))[:5]


def recurring(rows):
    groups = {}
    for r in rows:
        if r['kind'] != 'debit':
            continue
        key = (r['account'].casefold(), ' '.join(r['description'].casefold().split()), r['amount'])
        groups.setdefault(key, []).append(r)
    output = []
    for entries in groups.values():
        entries.sort(key=lambda r: r['date'])
        dates = sorted(set(r['date'] for r in entries))
        gaps = [(date.fromisoformat(b)-date.fromisoformat(a)).days for a,b in zip(dates,dates[1:])]
        if any(20 <= gap <= 40 for gap in gaps):
            output.append({'description': entries[0]['description'], 'account': entries[0]['account'],
                           'amount': entries[0]['amount'], 'occurrences': len(dates), 'last_date': dates[-1]})
    return output


def safe_csv(value):
    text = str(value)
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')) else text
