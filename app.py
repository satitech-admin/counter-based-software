import argparse
import finance
import purchasing
import exchange
import shop_assistant
import csv
import getpass
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import socket
import time
import zipfile
from contextlib import closing as close_connection
from datetime import date, datetime, timedelta
from html import escape
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlencode
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server
from socketserver import ThreadingMixIn
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get('SAI_DB', ROOT / 'sai-mart.sqlite'))
ZONE = ZoneInfo('Asia/Kolkata')
MANAGERS = {'owner', 'manager'}
FINANCE = MANAGERS | {'accountant'}
STOCK = MANAGERS | {'inventory'}
PAYMENTS = ('cash', 'upi', 'card', 'other', 'credit')
BRAND = os.environ.get('SAI_BRAND', 'Sai Mart')
FORMAT = {'pdf': 'application/pdf', 'csv': 'text/csv; charset=utf-8', 'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}


def connection(path=DB):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def now():
    return datetime.now(ZONE).isoformat(timespec='seconds')


def today():
    return now()[:10]


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000)
    return salt + ':' + digest.hex()


def money(value):
    if not re.fullmatch(r'\d{1,8}(?:\.\d{1,2})?', value or '0'):
        raise ValueError('Enter a non-negative rupee amount with up to two decimal places.')
    rupees, _, paise = (value or '0').partition('.')
    return int(rupees) * 100 + int(paise.ljust(2, '0'))


def rupees(value):
    integer, fraction = divmod(abs(value), 100)
    digits = str(integer)
    if len(digits) > 3:
        digits = re.sub(r'(?<=\d)(?=(\d{2})+$)', ',', digits[:-3]) + ',' + digits[-3:]
    return f'{"−" if value < 0 else ""}₹{digits}.{fraction:02}'


def day(value):
    return date.fromisoformat(value).isoformat()


def e(value):
    return escape(str(value if value is not None else ''), quote=True)


def rows(db, sql, *args):
    return db.execute(sql, args).fetchall()


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()


def need(condition, message='Access denied.'):
    if not condition:
        raise ValueError(message)


def field(name, label, kind='text', value='', required=True):
    return f'<label>{e(label)}<input name="{e(name)}" type="{kind}" value="{e(value)}" {"required" if required else ""}></label>'


def select(name, label, options, optional=False):
    items = '<option value="">—</option>' if optional else ''
    items += ''.join(f'<option value="{e(key)}">{e(text)}</option>' for key, text in options)
    return f'<label>{e(label)}<select name="{e(name)}" {"" if optional else "required"}>{items}</select></label>'


def table(headers, records, receipts=None):
    if not records:
        return '<div class="empty">No records for this view.</div>'
    head = ''.join(f'<th>{e(h)}</th>' for h in headers)
    if receipts is not None:
        head += '<th scope="col">Receipt</th>'
    body = []
    for index, record in enumerate(records):
        cells = ''.join(f'<td>{e(v)}</td>' for v in record)
        if receipts is not None:
            sale = receipts[index]
            cells += (f'<td><a href="/receipt?sale={int(sale)}">PDF receipt</a></td>'
                      if sale is not None else '<td>Shift summary</td>')
        body.append('<tr>'+cells+'</tr>')
    return '<div class="table"><table><thead><tr>'+head+'</tr></thead><tbody>'+''.join(body)+'</tbody></table></div>'


def form(action, content, button, token, attrs=''):
    return f'<form method="post" action="/{action}" {attrs}><input type="hidden" name="csrf" value="{e(token)}"><div class="fields">{content}</div><button type="submit">{e(button)}</button></form>'


def scope(user, branch):
    need(user['role'] == 'owner' or user['branch'] == branch, 'This record belongs to another branch.')


def shift_for(db, user, shift_id):
    shift = one(db, 'SELECT s.*,c.branch FROM shifts s JOIN counters c ON c.id=s.counter WHERE s.id=?', shift_id)
    need(shift, 'Shift not found.')
    scope(user, shift['branch'])
    need(user['role'] in FINANCE or shift['employee'] == user['id'])
    return shift


def stock_quantity(db, product):
    return one(db, 'SELECT COALESCE(SUM(quantity),0) n FROM movements WHERE product=?', product)['n']


def log(db, user, action, detail, branch=None):
    db.execute('INSERT INTO audit(actor,branch,time,action,detail) VALUES(?,?,?,?,?)',
               (user['id'], branch if branch is not None else user['branch'], now(), action, detail))


def sales_row(db, user, sale_id):
    sale = one(db, 'SELECT * FROM sales WHERE id=?', sale_id)
    need(sale, 'Sale not found.')
    return sale, shift_for(db, user, sale['shift'])


def sale_entry(db, user, data):
    shift = shift_for(db, user, int(data['shift']))
    need(user['role'] in MANAGERS | {'cashier'})
    request = data['request']
    need(bool(re.fullmatch('[a-f0-9]{32}', request)), 'Invalid save reference.')
    payload_keys = (*PAYMENTS, 'bill', 'discount', 'bills', 'remarks', 'items', 'associate')
    normalized = [str(data.get(key) or '').strip() for key in payload_keys]
    fingerprint = hashlib.sha256(json.dumps(normalized).encode()).hexdigest()
    prior = one(db, 'SELECT shift,fingerprint FROM sales WHERE request=?', request)
    if prior:
        need(prior['shift'] == shift['id'] and prior['fingerprint'] == fingerprint,
             'This save reference already belongs to a different version. Check sales history before retrying.')
        return 'Sale already saved.'
    need(shift['status'] == 'open', 'This shift is closed.')
    if data.get('revision') is not None:
        saved = one(db, 'SELECT revision FROM drafts WHERE user=? AND shift=?', user['id'], shift['id'])
        need(int(data['revision']) == (saved['revision'] if saved else 0),
             'Draft changed in another tab. Reload the sales entry before confirming.')
    amounts = [money(data.get(key, '')) for key in PAYMENTS]
    total = sum(amounts)
    need(total > 0, 'Enter a payment amount.')
    discount = money(data.get('discount', ''))
    bill = data.get('bill', '').strip() if shift['mode'] == 'bills' else 'SHIFT-SUMMARY'
    need(0 < len(bill) <= 100 and (shift['mode'] == 'summary' or bill != 'SHIFT-SUMMARY'), 'Enter a valid bill number.')
    bills = int(data.get('bills') or 0) if shift['mode'] == 'summary' else 1
    need(0 <= bills <= 100000, 'Invalid bill count.')
    associate = int(data['associate']) if data.get('associate') else None
    if associate:
        need(shift['mode'] == 'bills' and one(db, "SELECT id FROM users WHERE id=? AND branch=? AND role='sales' AND active=1", associate, shift['branch']), 'Invalid sales associate.')
    items = []
    for line in data.get('items', '').splitlines():
        if not line.strip():
            continue
        sku, quantity = (value.strip() for value in line.split(','))
        quantity = int(quantity)
        product = one(db, 'SELECT * FROM products WHERE branch=? AND sku=?', shift['branch'], sku)
        need(shift['mode'] == 'bills' and product and quantity > 0, 'Invalid SKU or quantity.')
        need(all(item[0]['id'] != product['id'] for item in items), 'Combine quantities for repeated SKUs.')
        need(stock_quantity(db, product['id']) >= quantity, f'Insufficient stock for {sku}.')
        items.append((product, quantity))
    if items:
        need(sum(p['price'] * q for p, q in items) == total + discount, 'Item total less discount must match payment total.')
    sale = db.execute('INSERT INTO sales(shift,bill,branch_id,request,fingerprint,recorded,cash,upi,card,other,credit,discount,bills,associate,remarks) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (shift['id'], bill, shift['branch'], request, fingerprint, now(), *amounts, discount, bills, associate, data.get('remarks', '')[:500])).lastrowid
    for product, quantity in items:
        db.execute('INSERT INTO items VALUES(?,?,?,?,?)', (sale, product['id'], quantity, product['price'], product['cost']))
        allocations = purchasing.issue(db,product['id'],quantity,max(today(),shift['day']),True)
        movement = purchasing.move(db,product['id'],-quantity,f'Sale #{sale}',shift['day'],
                                   [(record['id'],amount) for record,amount in allocations])
        db.execute('INSERT INTO sale_stock_movements VALUES(?,?,?)',(sale,product['id'],movement))
    db.execute('DELETE FROM drafts WHERE user=? AND shift=?', (user['id'], shift['id']))
    log(db, user, 'sale recorded', f'Sale #{sale}, bill {bill}', shift['branch'])
    return 'Sale saved to the database.'


def closing(db, shift):
    cash = one(db, 'SELECT COALESCE(SUM(cash),0) n FROM sales WHERE shift=?', shift['id'])['n']
    refunds = one(db, """SELECT COALESCE(SUM(r.amount),0) n FROM refunds r JOIN sales s ON s.id=r.sale
                         LEFT JOIN refund_postings p ON p.refund=r.id
                         WHERE COALESCE(p.shift,s.shift)=? AND r.method='cash'""", shift['id'])['n']
    expense = one(db, "SELECT COALESCE(SUM(amount),0) n FROM expenses WHERE shift=? AND method='cash'", shift['id'])['n']
    adjustments = one(db, 'SELECT COALESCE(SUM(amount),0) n FROM cash_moves WHERE shift=?', shift['id'])['n']
    received = one(db,"SELECT COALESCE(SUM(amount),0) n FROM credit_receipts WHERE shift=? AND method='cash'",shift['id'])['n']
    return shift['opening'] + cash + received + adjustments - refunds - expense


def write(db, user, action, data):
    role = user['role']
    if action in {'supplier','purchase','receive','supplier-payment','transfer','stock-return'}:
        return purchasing.write(db,user,action,data)
    if action == 'sale':
        return sale_entry(db, user, data)
    if action == 'import':
        need(role in MANAGERS)
        spreadsheet = data.get('excel','')
        pasted = data.get('csv','').strip()
        need(bool(spreadsheet)!=bool(pasted),'Choose an Excel workbook or paste CSV rows.')
        reader = exchange.workbook_records(spreadsheet) if spreadsheet else csv.DictReader(io.StringIO(pasted.lstrip('\ufeff')))
        entries = []
        shift = shift_for(db, user, int(data['shift']))
        need(shift['mode'] == 'bills', 'Imports require a bill-level shift.')
        for record in reader:
            need(len(entries) < 200, 'Import a maximum of 200 bills at a time.')
            mapping = {key:data['map_'+key].strip().lower() for key in ('bill',*PAYMENTS,'discount') if data.get('map_'+key,'').strip()}
            for source in mapping.values():
                need(source in record, f"Import column '{source}' was not found.")
            record = {**record, **{key:record[source] for key,source in mapping.items()}}
            need(record.get('bill'), 'Map a bill number column.')
            record['shift'] = data['shift']
            record['request'] = hashlib.sha256(f"{record['shift']}:{record['bill'].strip()}".encode()).hexdigest()[:32]
            entries.append(record)
        need(entries, 'Provide at least one bill.')
        preview = data.get('preview') == '1'
        if preview:
            db.execute('SAVEPOINT preview')
        result = [sale_entry(db, user, entry) for entry in entries]
        added = result.count('Sale saved to the database.')
        if preview:
            db.execute('ROLLBACK TO preview')
            db.execute('RELEASE preview')
            return f'Preview passed: {added} new bills and {len(entries) - added} already imported.'
        return f'Import complete. {added} bills saved, {len(entries) - added} already imported.'
    if action == 'draft':
        shift = shift_for(db, user, int(data['shift']))
        need(role in MANAGERS | {'cashier'} and shift['status'] == 'open')
        current = one(db, 'SELECT revision FROM drafts WHERE user=? AND shift=?', user['id'], shift['id'])
        revision = current['revision'] if current else 0
        need(revision == int(data['revision']), 'Draft changed in another tab. Reload before saving.')
        allowed = (*PAYMENTS, 'bill', 'discount', 'bills', 'remarks', 'items', 'associate', 'request')
        payload = {key: data.get(key, '') for key in allowed}
        db.execute('INSERT INTO drafts VALUES(?,?,?,?) ON CONFLICT(user,shift) DO UPDATE SET payload=excluded.payload,revision=excluded.revision',
                   (user['id'], shift['id'], json.dumps(payload), revision + 1))
        return str(revision + 1)
    if action in {'close', 'approve', 'reopen', 'cashmove'}:
        shift = shift_for(db, user, int(data['shift']))
        if action == 'reopen':
            need(role in MANAGERS and shift['status']=='pending', 'Only pending closings can be reopened.')
            need(data.get('remarks','').strip(),'Give a reason for reopening.')
            db.execute("UPDATE shifts SET status='open',actual=NULL,expected=NULL,remarks=NULL WHERE id=?",(shift['id'],))
        elif action == 'approve':
            need(role in MANAGERS and shift['status'] == 'pending', 'Only pending closings can be approved.')
            db.execute("UPDATE shifts SET status='approved' WHERE id=?", (shift['id'],))
        else:
            need(role in MANAGERS | {'cashier'} and shift['status'] == 'open', 'Only open shifts can be changed.')
            if action == 'close':
                db.execute("UPDATE shifts SET status='pending',actual=?,expected=?,remarks=? WHERE id=?",
                           (money(data['actual']), closing(db, shift), data['remarks'], shift['id']))
            else:
                need(role in MANAGERS)
                need(data['direction'] in {'add', 'withdraw'} and data['reason'].strip())
                amount = money(data['amount'])
                need(amount > 0, 'Enter a cash amount.')
                db.execute('INSERT INTO cash_moves(shift,amount,reason) VALUES(?,?,?)',
                           (shift['id'], amount if data['direction'] == 'add' else -amount, data['reason']))
        if action != 'cashmove':
            snapshot = shift_for(db,user,shift['id']) if action=='close' else shift
            db.execute('INSERT INTO closing_reviews(shift,actor,action,time,expected,actual,note) VALUES(?,?,?,?,?,?,?)',
                       (shift['id'],user['id'],action,now(),snapshot['expected'],snapshot['actual'],data.get('remarks','')))
        log(db, user, action, f"Shift #{shift['id']}", shift['branch'])
        return 'Shift updated.'
    if action in {'refund','request-refund','review-refund','credit-receipt'}:
        return finance.write(db,user,action,data)
    if action == 'attendance':
        need(role != 'owner')
        current = one(db, 'SELECT * FROM attendance WHERE employee=? AND day=?', user['id'], today())
        if current:
            need(current['departure'] is None, 'Attendance already complete for today.')
            db.execute('UPDATE attendance SET departure=? WHERE id=?', (now(), current['id']))
        else:
            db.execute('INSERT INTO attendance(employee,day,arrival) VALUES(?,?,?)', (user['id'], today(), now()))
        return 'Attendance updated.'
    if action == 'password':
        need(hmac.compare_digest(user['password'], password_hash(data['current'], user['password'].split(':')[0])), 'Current password does not match.')
        need(12 <= len(data['password']) <= 128, 'Use a password of 12 to 128 characters.')
        db.execute('UPDATE users SET password=? WHERE id=?', (password_hash(data['password']), user['id']))
        db.execute('DELETE FROM sessions WHERE user=?', (user['id'],))
        log(db, user, action, 'Password changed')
        return 'Password changed. Sign in with your new password.'
    if action == 'branch':
        need(role == 'owner')
        need(data['name'].strip(), 'Enter a branch name.')
        db.execute('INSERT INTO branches(name) VALUES(?)', (data['name'].strip(),))
        log(db, user, action, data['name'])
        return 'Branch created.'
    branch = int(data.get('branch') or user['branch'] or 0)
    scope(user, branch)
    need(one(db, 'SELECT id FROM branches WHERE id=?', branch), 'Select a branch.')
    if action == 'counter':
        need(role in MANAGERS and data['name'].strip())
        db.execute('INSERT INTO counters(branch,name) VALUES(?,?)', (branch, data['name'].strip()))
    elif action == 'counter-status':
        need(role in MANAGERS)
        counter = one(db, 'SELECT * FROM counters WHERE id=? AND branch=?', int(data['counter']), branch)
        need(counter, 'Counter not found in this branch.')
        need(not one(db, "SELECT id FROM shifts WHERE counter=? AND status='open'", counter['id']), 'Close the active shift first.')
        db.execute('UPDATE counters SET active=1-active WHERE id=?', (counter['id'],))
    elif action == 'employee':
        need(role in MANAGERS)
        allowed = {'cashier', 'sales', 'inventory', 'accountant'} | ({'manager'} if role == 'owner' else set())
        need(data['role'] in allowed and 12 <= len(data['password']) <= 128, 'Select a permitted role and a 12 to 128 character password.')
        need(re.fullmatch(r'[a-zA-Z0-9_.-]{2,40}', data['login']) and data['name'].strip(), 'Enter a valid employee login and name.')
        db.execute('INSERT INTO users(login,name,password,role,branch,target) VALUES(?,?,?,?,?,?)',
                   (data['login'].lower(), data['name'].strip(), password_hash(data['password']), data['role'], branch, money(data['target'])))
    elif action == 'employee-status':
        need(role in MANAGERS)
        staff = one(db, 'SELECT * FROM users WHERE id=? AND branch=?', int(data['employee']), branch)
        need(staff and (staff['role'] != 'manager' or role == 'owner'), 'Employee not found or access denied.')
        need(not one(db, "SELECT id FROM shifts WHERE employee=? AND status='open'", staff['id']), 'Close the employee’s active shifts first.')
        db.execute('UPDATE users SET active=1-active WHERE id=?', (staff['id'],))
        db.execute('DELETE FROM sessions WHERE user=?', (staff['id'],))
    elif action == 'shift':
        need(role in MANAGERS)
        counter = one(db, 'SELECT id FROM counters WHERE id=? AND branch=? AND active=1', int(data['counter']), branch)
        staff = one(db, "SELECT id FROM users WHERE id=? AND branch=? AND active=1 AND role='cashier'", int(data['employee']), branch)
        need(counter and staff and data['label'].strip(), 'Choose an active counter and cashier from the selected branch.')
        db.execute('INSERT INTO shifts(counter,employee,day,label,mode,opening) VALUES(?,?,?,?,?,?)',
                   (counter['id'], staff['id'], day(data['day']), data['label'].strip(), data['mode'], money(data['opening'])))
    elif action == 'product':
        need(role in STOCK and data['sku'].strip() and data['name'].strip())
        minimum = int(data['minimum'])
        need(minimum >= 0, 'Minimum stock cannot be negative.')
        db.execute('INSERT INTO products(branch,sku,name,cost,price,minimum) VALUES(?,?,?,?,?,?)',
                   (branch, data['sku'].strip(), data['name'].strip(), money(data['cost']), money(data['price']), minimum))
    elif action == 'stock':
        need(role in STOCK)
        product = one(db, 'SELECT * FROM products WHERE id=? AND branch=?', int(data['product']), branch)
        quantity = int(data['quantity'])
        need(product and data['reason'].strip() and quantity != 0 and stock_quantity(db, product['id']) + quantity >= 0, 'Invalid stock movement.')
        allocations = purchasing.issue(db,product['id'],-quantity,today(),False) if quantity<0 else []
        purchasing.move(db,product['id'],quantity,data['reason'],today(),[(record['id'],amount) for record,amount in allocations])
    elif action == 'expense':
        need(role in FINANCE and data['category'].strip() and data['method'] in {'cash','upi','card','other'})
        shift_id = int(data['shift']) if data.get('shift') else None
        business_day = day(data['day'])
        if shift_id:
            shift = shift_for(db, user, shift_id)
            need(shift['branch'] == branch and shift['day'] == business_day and shift['status'] == 'open', 'Expense must match an open shift and business date.')
        amount = money(data['amount'])
        need(amount > 0, 'Enter an expense amount.')
        db.execute('INSERT INTO expenses(branch,shift,day,category,amount,method,remarks) VALUES(?,?,?,?,?,?,?)',
                   (branch, shift_id, business_day, data['category'], amount, data['method'], data['remarks']))
    else:
        raise ValueError('Unknown action.')
    log(db, user, action, data.get('name') or data.get('reason') or 'Record created or updated', branch)
    return 'Saved to the database.'

NAV = [
    ('', 'Overview', FINANCE), ('entry', 'Sales entry', MANAGERS | {'cashier'}),
    ('history', 'Sales & reports', FINANCE | {'cashier'}), ('assistant', 'Store Assistant', FINANCE | STOCK | {'cashier'}), ('shifts', 'Shifts & closing', FINANCE | {'cashier'}),
    ('counters', 'Counters & branches', MANAGERS), ('team', 'Employees', MANAGERS),
    ('attendance', 'Attendance', FINANCE | {'cashier','sales','inventory'}),
    ('inventory', 'Inventory', STOCK), ('purchasing', 'Purchasing', STOCK | FINANCE), ('expenses', 'Expenses', FINANCE),
    ('refunds', 'Refunds', FINANCE | {'cashier'}), ('credit', 'Credit collections', FINANCE), ('audit', 'Audit log', FINANCE), ('settings', 'Account', None),
]


def layout(title, body, user=None, token='', page='', message=''):
    nav = ''.join(f'<a href="/{key}" class="{"current" if page == key else ""}">{e(label)}</a>'
                  for key, label, roles in NAV if user and (roles is None or user['role'] in roles))
    sidebar = f'<aside><a class="brand" href="/"><span>S</span><div>{e(BRAND)}<small>Retail workspace</small></div></a><nav aria-label="Workspace">{nav}</nav><div class="profile"><b>{e(user["name"])}</b><small>{e(user["role"].title())}</small>{form("logout", "", "Sign out", token)}</div></aside>' if user else ''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#075c49"><title>{e(title)} · {e(BRAND)}</title><link rel="stylesheet" href="/app.css"><link rel="manifest" href="/manifest.webmanifest"><script defer src="/app.js"></script></head><body class="{'workspace' if user else 'login'}">{sidebar}<main><header><div><small>{e(BRAND)} / Retail management</small><h1>{e(title)}</h1></div><time>{date.fromisoformat(today()).strftime('%d %b %Y')}</time></header>{f'<div role="status" class="notice">{e(message)}</div>' if message else ''}{body}</main></body></html>'''


def card(title, body):
    return f'<section><h2>{e(title)}</h2>{body}</section>'


def choices(records, key='id', label='name'):
    return [(r[key], r[label]) for r in records]


def report(db, user, filters):
    start = day(filters.get('from') or today())
    end = day(filters.get('to') or today())
    need(start <= end, 'Start date must precede the end date.')
    conditions = ['h.day BETWEEN ? AND ?']
    args = [start, end]
    if user['role'] != 'owner':
        conditions.append('c.branch=?')
        args.append(user['branch'])
    if user['role'] == 'cashier':
        conditions.append('h.employee=?')
        args.append(user['id'])
    for term, column in [('branch','c.branch'), ('counter','c.id'), ('employee','h.employee'), ('shift','h.id')]:
        if filters.get(term):
            conditions.append(f'{column}=?')
            args.append(int(filters[term]))
    sales = rows(db, f"""SELECT s.*, h.day, h.label, h.employee employee_id, u.name employee,c.name counter,b.name branch,
                      (SELECT COALESCE(SUM(amount),0) FROM refunds WHERE sale=s.id) refunded,
                      (SELECT SUM(i.quantity*i.cost + COALESCE((
                          SELECT SUM(-bm.quantity*(b.unit_cost-i.cost)) FROM sale_stock_movements sm
                          JOIN batch_movements bm ON bm.movement=sm.movement JOIN stock_batches b ON b.id=bm.batch
                          WHERE sm.sale=i.sale AND sm.product=i.product),0)) FROM items i WHERE i.sale=s.id) cost,
                      EXISTS(SELECT 1 FROM stock_returns WHERE sale=s.id) has_stock_return
                      FROM sales s JOIN shifts h ON s.shift=h.id JOIN counters c ON c.id=h.counter
                      JOIN users u ON u.id=h.employee JOIN branches b ON b.id=c.branch
                      WHERE {' AND '.join(conditions)} ORDER BY h.day DESC,s.id DESC""", *args)
    return start, end, sales


def revenue(record):
    return sum(record[key] for key in PAYMENTS)


def report_table(sales, formatted=True):
    headers = ['Sale ID','Date','Bill','Branch','Counter','Cashier','Shift','Cash','UPI','Card','Other','Credit','Discount','Refunds','Net sales']
    result = [[r['id'],r['day'],r['bill'],r['branch'],r['counter'],r['employee'],r['label'],
               *(r[key] for key in PAYMENTS),r['discount'],r['refunded'],revenue(r)-r['refunded']] for r in sales]
    for record in result:
        record[7:] = [rupees(x) if formatted else f'{"-" if x < 0 else ""}{abs(x)//100}.{abs(x)%100:02}' for x in record[7:]]
    return headers, result


def xlsx(headers, values, numeric_columns=()):
    def cell(value, numeric=False):
        text = str(value)
        if numeric and re.fullmatch(r'-?[0-9]+(?:\.[0-9]{1,2})?', text):
            return f'<c t="n"><v>{text}</v></c>'
        clean = ''.join(ch for ch in text if ch in '\t\n\r' or
                        ' ' <= ch <= '\ud7ff' or '\ue000' <= ch <= '\ufffd' or ord(ch)>0xffff)
        return f'<c t="inlineStr"><is><t xml:space="preserve">{xml_escape(clean)}</t></is></c>'
    sheet = '<row>'+''.join(cell(value) for value in headers)+'</row>'
    sheet += ''.join('<row>' + ''.join(cell(value,i in numeric_columns) for i,value in enumerate(row)) + '</row>' for row in values)
    content = {
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/_rels/workbook.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        'xl/workbook.xml': '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sales" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/worksheets/sheet1.xml': '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+sheet+'</sheetData></worksheet>'
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path, xml in content.items():
            archive.writestr(path, xml)
    return buffer.getvalue()


def dashboard(db,user):
    current = date.fromisoformat(today())
    periods = [('Today',current,current), ('Yesterday',current-timedelta(days=1),current-timedelta(days=1)),
               ('This week',current-timedelta(days=current.weekday()),current),('This month',current.replace(day=1),current),
               ('This year',current.replace(month=1,day=1),current)]
    totals = []
    for name,start,end in periods:
        _, _, sales = report(db,user,{'from':str(start),'to':str(end)})
        total = sum(revenue(r)-r['refunded'] for r in sales)
        totals.append(f'<a class="metric" href="/history?from={start}&to={end}"><small>{name} · net sales</small><strong>{rupees(total)}</strong></a>')
    _, _, daily = report(db,user,{})
    gross = sum(revenue(r)+r['discount'] for r in daily)
    settled = sum(revenue(r)-r['credit'] for r in daily)
    month = periods[3]
    _, _, monthly = report(db,user,{'from':str(month[1]),'to':str(month[2])})
    by_counter = {}
    by_employee = {}
    for r in monthly:
        amount = revenue(r)-r['refunded']
        counter = (r['branch'],r['counter'])
        by_counter[counter] = by_counter.get(counter,0)+amount
        by_employee[r['employee']] = by_employee.get(r['employee'],0)+amount
    branch_filter = 'WHERE (? OR c.branch=?)'
    status_rows = rows(db, f"""SELECT s.id,s.status,s.actual,s.expected,c.name FROM shifts s
                              JOIN counters c ON c.id=s.counter {branch_filter}
                              AND (s.status='pending' OR s.status='open' OR (s.day=? AND s.actual!=s.expected))
                              ORDER BY s.id DESC LIMIT 50""",user['role']=='owner',user['branch'],today())
    stock_rows = rows(db, """SELECT p.id,p.sku,p.name,p.minimum,COALESCE(SUM(m.quantity),0) qty
                             FROM products p LEFT JOIN movements m ON p.id=m.product
                             WHERE ? OR p.branch=? GROUP BY p.id HAVING qty<=p.minimum
                             ORDER BY p.name LIMIT 50""",user['role']=='owner',user['branch'])
    scale = max([1,*by_counter.values()])
    bars = ''.join(f'<div class="bar"><span>{e(" / ".join(key))}</span><meter min="0" max="{scale}" value="{amount}"></meter><b>{rupees(amount)}</b></div>' for key,amount in sorted(by_counter.items(),key=lambda pair:-pair[1]))
    return ('<div class="metrics">'+''.join(totals)+'</div><div class="columns">' +
            card('Counter performance this month', bars or '<div class="empty">Counter totals appear after the first sale is saved.</div>')+
            card('Today’s sales breakdown', table(['Measure','Total'], [('Gross sales',rupees(gross)),('Recorded non-credit payments',rupees(settled)),('Credit recorded',rupees(sum(r['credit'] for r in daily))),('Refunds linked to today’s sales',rupees(sum(r['refunded'] for r in daily))),('Bill count',sum(r['bills'] for r in daily))]))+
            card('Cashier performance this month', table(['Cashier','Net sales'], [(name,rupees(total)) for name,total in sorted(by_employee.items(),key=lambda pair:-pair[1])]))+
            card('Shift alerts',table(['Shift','Counter','Status','Cash difference'],[(r['id'],r['name'],r['status'],rupees(r['actual']-r['expected']) if r['actual'] is not None else '') for r in status_rows]))+
            card('Low-stock alerts',table(['SKU','Product','On hand','Threshold'],[(r['sku'],r['name'],r['qty'],r['minimum']) for r in stock_rows]))+'</div>')


def assist_view(db, user, query, shifts):
    role = user['role']
    can_report = role in FINANCE | {'cashier'}
    can_stock = role in STOCK
    shortcuts = [('Aaj ki sale','today'), ('Kal ki sale','yesterday'), ('Cash closing','closing')] if can_report else []
    if can_stock:
        shortcuts += [('Low stock','stock')]
    quick = '<div class="shift-links">'+''.join(
        f'<a class="chip" href="/assistant?topic={e(key)}">{e(label)}</a>' for label,key in shortcuts)+'</div>'
    search = ('<form method="get" action="/assistant" class="assistant-search">'
              '<label>Ask in English or Hinglish<input name="q" maxlength="120" placeholder="Aaj ki sale kitni hai?" required></label>'
              '<button>Ask</button></form>')
    intro = card('Ask about the store', '<p>Answers come from saved records. This assistant works locally and cannot change sales, stock or cash.</p>'+quick+search)
    question = (query.get('q') or '').strip()[:120]
    topic = shop_assistant.intent(question) if question else query.get('topic')
    if not question and not topic:
        return intro
    if topic in {'today','yesterday'} and can_report:
        d = (date.fromisoformat(today()) - timedelta(days=topic=='yesterday')).isoformat()
        _,_,sales = report(db,user,{'from':d,'to':d})
        total = sum(revenue(r)-r['refunded'] for r in sales)
        scope_label = 'Your assigned shifts' if role=='cashier' else ('All branches' if role=='owner' else 'Your branch')
        return intro+card('Saved sales for '+d,
            f'<p>{e(scope_label)} · {len(sales)} saved records · <strong>{rupees(total)} net sales</strong></p>'
            '<p>Net sales subtract linked refunds. Payment-method totals below are original amounts recorded on the sale, not settlements.</p>'+
            table(['Method','Recorded'],[(key.upper() if key=='upi' else key.title(),rupees(sum(r[key] for r in sales))) for key in PAYMENTS])+
            f'<p><a class="chip" href="/history?from={d}&amp;to={d}">Open sales report</a></p>')
    if topic=='closing' and can_report:
        items = [r for r in shifts if r['day']==today() or r['status'] in {'open','pending'}][:30]
        return intro+card('Cash closing',
            table(['Date','Counter','Status','Expected cash','Cash counted'],[(r['day'],r['counter'],r['status'],
                   rupees(r['expected'] if r['expected'] is not None else closing(db,r)),
                   rupees(r['actual']) if r['actual'] is not None else 'Not counted') for r in items])+
            '<p>Showing today’s and still-open/pending shifts, up to 30.</p><a class="chip" href="/shifts">Open shift closing</a>')
    if topic=='stock' and can_stock:
        low = rows(db, """SELECT p.sku,p.name,b.name branch,p.minimum,
                   COALESCE((SELECT SUM(quantity) FROM movements WHERE product=p.id),0)
                   - COALESCE((SELECT SUM(bm.quantity) FROM batch_movements bm JOIN stock_batches sb ON sb.id=bm.batch
                       WHERE sb.product=p.id AND sb.expiry IS NOT NULL AND sb.expiry!='' AND sb.expiry<?),0) available
                   FROM products p JOIN branches b ON b.id=p.branch
                   WHERE ? OR p.branch=? ORDER BY p.name,p.id""",today(),role=='owner',user['branch'])
        low = [r for r in low if r['available']<=r['minimum']]
        return intro+card('Low stock, excluding expired batches',
            f'<p>{len(low)} items at or below their reorder threshold. Showing up to 30.</p>'+
            table(['Branch','SKU','Item','Sellable stock','Threshold'],
                  [(r['branch'],r['sku'],r['name'],r['available'],r['minimum']) for r in low[:30]])+
            '<a class="chip" href="/inventory">Open inventory</a>')
    return intro+card('Choose a shortcut','<p>This question is not available for your login. Try one of the options above.</p>')


def view(db, user, token, page, query):
    role = user['role']
    branch = user['branch']
    own = role == 'owner'
    branches = rows(db,'SELECT * FROM branches WHERE ? OR id=? ORDER BY name',own,branch)
    branch_picker = select('branch','Branch',choices(branches))
    counters = rows(db,'SELECT c.*,b.name branch_name FROM counters c JOIN branches b ON b.id=c.branch WHERE ? OR c.branch=? ORDER BY b.name,c.name',own,branch)
    staff = rows(db,"SELECT u.id,u.name,u.login,u.role,u.active,u.target,b.name branch_name FROM users u JOIN branches b ON b.id=u.branch WHERE ? OR u.branch=? ORDER BY u.name",own,branch)
    shifts = rows(db, """SELECT s.*,c.name counter,u.name cashier,b.name branch_name FROM shifts s JOIN counters c ON c.id=s.counter
                           JOIN branches b ON b.id=c.branch JOIN users u ON u.id=s.employee
                           WHERE (? OR c.branch=?) AND (? OR s.employee=?) ORDER BY s.day DESC,s.id DESC""",own,branch,role!='cashier',user['id'])
    open_shifts = [s for s in shifts if s['status']=='open']
    def shift_picker(records, optional=False):
        return select('shift','Shift',[(s['id'],f"#{s['id']} · {s['branch_name']} / {s['counter']} · {s['label']} · {s['day']}") for s in records],optional)
    def build(action, fields, label):
        return form(action,fields,label,token)
    if page == '':
        return card('Start here','<div class="shift-links"><a class="chip" href="/assistant">Ask Store Assistant</a>'
                    '<a class="chip" href="/history">Sales reports</a><a class="chip" href="/shifts">Cash closing</a></div>')+dashboard(db,user)
    if page == 'assistant':
        return assist_view(db,user,query,shifts)
    if page == 'counters':
        result = card('Branch directory',table(['ID','Branch'],[(b['id'],b['name']) for b in branches]))
        if own:
            result += card('Add a branch',build('branch',field('name','Branch name'),'Create branch'))
        return result+card('Counters',table(['ID','Branch','Counter','Status'],[(r['id'],r['branch_name'],r['name'],'Active' if r['active'] else 'Inactive') for r in counters]))+card('Add a counter',build('counter',branch_picker+field('name','Counter name'),'Create counter'))+card('Activate or deactivate',build('counter-status',branch_picker+select('counter','Counter',[(c['id'],c['branch_name']+' / '+c['name']) for c in counters]),'Change counter status'))
    if page == 'team':
        _,_,monthly = report(db,user,{'from':today()[:8]+'01','to':today()})
        performance = {}
        for record in monthly:
            employee_id = record['associate'] or record['employee_id']
            performance[employee_id] = performance.get(employee_id,0) + revenue(record) - record['refunded']
        progress = []
        for employee in staff:
            if employee['target']:
                total = performance.get(employee['id'],0)
                progress.append((employee['name'],employee['branch_name'],rupees(total),rupees(employee['target']),f"{total * 100 // employee['target']}%"))
        roles = ['cashier','sales','inventory','accountant']+(['manager'] if own else [])
        fields = branch_picker+field('name','Full name')+field('login','Employee login ID')+field('password','Initial password (12+ characters)','password')+select('role','Role',[(r,r.title()) for r in roles])+field('target','Monthly sales target (₹)',value='0')
        return card('Employee directory',table(['Login','Name','Role','Branch','Monthly target','Status'],[(r['login'],r['name'],r['role'],r['branch_name'],rupees(r['target']),'Active' if r['active'] else 'Inactive') for r in staff]))+card('Monthly sales targets',table(['Employee','Branch','Attributed sales','Target','Progress'],progress))+card('Create employee login',build('employee',fields,'Create account'))+card('Activate or deactivate',build('employee-status',branch_picker+select('employee','Employee',choices(staff)),'Change employee status'))
    if page == 'shifts':
        summary = [(s['id'],s['day'],s['branch_name'],s['counter'],s['cashier'],s['label'],s['mode'],s['status'],rupees(s['opening']),rupees(s['expected']) if s['expected'] is not None else '',rupees(s['actual']) if s['actual'] is not None else '',rupees(s['actual']-s['expected']) if s['actual'] is not None else '') for s in shifts]
        result = card('Shift register',table(['ID','Date','Branch','Counter','Cashier','Shift','Mode','Status','Opening','Expected','Actual','Difference'],summary))
        if role in FINANCE:
            business_day = day(query.get('day') or today())
            daily = {}
            for shift in shifts:
                if shift['day'] != business_day:
                    continue
                totals = daily.setdefault(shift['branch_name'],[0,0,0,0])
                if shift['status']=='approved':
                    totals[0] += 1
                    totals[2] += shift['expected']
                    totals[3] += shift['actual']
                else:
                    totals[1] += 1
            filter_day = '<form method="get"><div class="fields">'+field('day','Business date','date',business_day)+'</div><button>View day</button></form>'
            daily_rows = [(name,t[0],t[1],rupees(t[2]),rupees(t[3]),rupees(t[3]-t[2])) for name,t in daily.items()]
            result += card('Daily cash closing',filter_day+table(['Branch','Approved','Unapproved','Approved expected','Approved actual','Approved difference'],daily_rows))
        if role in MANAGERS:
            fields = branch_picker+select('counter','Counter',[(c['id'],c['branch_name']+' / '+c['name']) for c in counters if c['active']])+select('employee','Cashier',[(u['id'],u['branch_name']+' / '+u['name']) for u in staff if u['role']=='cashier' and u['active']])+field('day','Business date','date',today())+field('label','Shift name',value='Morning')+select('mode','Sales mode',[('summary','Shift summary'),('bills','Individual bills')])+field('opening','Opening cash (₹)',value='0')
            result += card('Open a shift',build('shift',fields,'Open shift'))
        if open_shifts and role in MANAGERS | {'cashier'}:
            result += card('Submit closing cash',build('close',shift_picker(open_shifts)+field('actual','Actual cash counted (₹)')+field('remarks','Remarks',required=False),'Submit for approval'))
        if role in MANAGERS and open_shifts:
            result += card('Cash deposit or withdrawal',build('cashmove',shift_picker(open_shifts)+select('direction','Movement',[('add','Deposit'),('withdraw','Withdrawal')])+field('amount','Amount (₹)')+field('reason','Reason'),'Record movement'))
        pending = [s for s in shifts if s['status']=='pending']
        if role in MANAGERS and pending:
            result += card('Approve submitted closing',build('approve',shift_picker(pending),'Approve closing'))
            result += card('Reopen an unapproved closing',build('reopen',shift_picker(pending)+field('remarks','Reason'),'Reopen shift'))
        reviews = rows(db,'''SELECT r.*,u.name FROM closing_reviews r JOIN users u ON u.id=r.actor
                             JOIN shifts h ON h.id=r.shift JOIN counters c ON c.id=h.counter
                             WHERE (? OR c.branch=?) AND (? OR h.employee=?) ORDER BY r.id DESC LIMIT 100''',
                       own,branch,role!='cashier',user['id'])
        result += card('Closing history',table(['Shift','Action','By','Time','Expected','Actual','Note'],
            [(r['shift'],r['action'],r['name'],r['time'],rupees(r['expected']),rupees(r['actual']),r['note']) for r in reviews]))
        return result
    if page == 'entry':
        if not open_shifts:
            return card('Sales entry','<div class="empty">There are no open shifts assigned to this account.</div>')
        result = '<div class="shift-links">'+''.join(f'<a class="chip" href="/entry?shift={s["id"]}">#{s["id"]} {e(s["counter"])} · {e(s["label"])}</a>' for s in open_shifts)+'</div>'
        selected = int(query.get('shift') or open_shifts[0]['id'])
        shift = next((s for s in open_shifts if s['id']==selected), None)
        if shift is None:
            return result + card('Choose an open shift',
                                 '<p role="alert">This shift is no longer open. Select the correct counter above before entering another sale.</p>')
        detail = shift_for(db,user,selected)
        draft = one(db,'SELECT * FROM drafts WHERE user=? AND shift=?',user['id'],selected)
        values = json.loads(draft['payload']) if draft else {}
        rev = draft['revision'] if draft else 0
        request = values.get('request') or secrets.token_hex(16)
        fields = f'<input type="hidden" name="shift" value="{selected}"><input type="hidden" name="request" value="{e(request)}"><input type="hidden" name="revision" value="{rev}">'
        if shift['mode']=='bills':
            fields += field('bill','Bill number',value=values.get('bill',''))
            fields += '<div class="quick-bill" data-js hidden><button class="chip" type="button" data-bill-number>Suggest bill number</button></div>'
            associates = [u for u in staff if u['role']=='sales' and u['active'] and u['branch_name']==shift['branch_name']]
            fields += select('associate','Sales associate',choices(associates),True)
            catalogue = rows(db,'SELECT sku,name,price FROM products WHERE branch=? ORDER BY name,sku',detail['branch'])
            options = ''.join(f'<option value="{e(p["sku"])}" label="{e(p["name"])}" data-price="{p["price"]}"></option>'
                              for p in catalogue if ',' not in p['sku'] and not any(c in p['sku'] for c in '\r\n'))
            if options:
                fields += ('<div class="wide quick-add" data-js hidden><label>Find item by name or SKU'
                           '<input id="quick-sku" list="quick-catalogue" autocomplete="off" placeholder="Type an item name or SKU"></label>'
                           '<datalist id="quick-catalogue">'+options+'</datalist>'
                           '<label>Qty<input id="quick-qty" inputmode="numeric" maxlength="5" value="1"></label>'
                           '<button type="button" data-add-item>Add item</button><p class="wide" id="quick-status" role="status"></p></div>')
            fields += f'<label class="wide">Bill items (SKU, quantity)<textarea name="items" rows="3">{e(values.get("items",""))}</textarea></label>'
            if options:
                fields += ('<div class="wide quick-pay" data-js hidden><span id="bill-due">Add items to calculate the bill</span>'
                           '<button type="button" class="chip" data-pay="cash">Set full cash</button>'
                           '<button type="button" class="chip" data-pay="upi">Set full UPI</button></div>')
        else:
            fields += field('bills','Bill count',kind='number',value=values.get('bills',''),required=False)
        fields += ''.join(field(k,label,value=values.get(k,''),required=False) for k,label in zip((*PAYMENTS,'discount','remarks'),('Cash ₹','UPI ₹','Card ₹','Other ₹','Credit ₹','Discount ₹','Remarks')))
        result += card(f'{shift["counter"]} · {shift["mode"].title()}',f'<p>{e(shift["branch_name"])} · {e(shift["cashier"])} · {e(shift["day"])}</p><p class="sale-meta"><output id="sale-total">₹0.00</output><span id="save-status" role="status">{"Draft restored" if draft else "Draft saves after you type"}</span></p>'+form('sale',fields,'Confirm sale',token,f'id="sale-form" data-associate="{e(values.get("associate",""))}" data-business-day="{e(shift["day"])}"'))
        if role in MANAGERS and shift['mode']=='bills':
            mapping_fields = ''.join(field('map_'+key,key.title()+' column',required=False) for key in ('bill',*PAYMENTS,'discount'))
            csv_input = (f'<input type="hidden" name="shift" value="{selected}">'
                         '<label class="wide">CSV rows<textarea name="csv" rows="4" placeholder="bill,cash,upi,card,other,credit,discount"></textarea></label>'
                         '<label>Excel workbook<input type="file" accept=".xlsx" data-excel></label><input name="excel" type="hidden">'
                         + '<details class="wide"><summary>Map custom column names</summary><div class="fields">'+mapping_fields+'</div></details>'
                         + select('preview','Action',[('1','Validate only'),('0','Validate and save')]))
            result += card('Import bills',form('import',csv_input,'Process import',token,'id="bill-import"')+'<p id="import-status" role="status"></p>')
        return result
    if page == 'history':
        start,end,sales = report(db,user,query)
        params = urlencode({**query,'from':start,'to':end})
        filters = field('from','From','date',start)+field('to','To','date',end)+branch_picker.replace('required','').replace('<select name="branch" >','<select name="branch"><option value="">All accessible</option>')+select('counter','Counter',choices(counters),True)+select('employee','Cashier',choices(staff),True)+shift_picker(shifts,True)
        controls = f'<form class="print-hide" method="get" data-filters="{e(json.dumps(query))}"><div class="fields">{filters}</div><button>Apply filters</button></form>'
        totals = sum(revenue(r)-r['refunded'] for r in sales)
        actions = f'<div class="shift-links print-hide"><a class="chip" href="/history?{params}&format=csv">CSV</a><a class="chip" href="/history?{params}&format=xlsx">Excel</a><a class="chip" href="/history?{params}&format=pdf">Download PDF</a><button type="button" data-print>Print / Save PDF</button></div>'
        headers, detail = report_table(sales)
        receipts = [r['id'] if r['bill'] != 'SHIFT-SUMMARY' else None for r in sales]
        markup = card('Filter sales',controls)+card('Sales register',f'<p>{e(start)} to {e(end)} · {len(sales)} records · {rupees(totals)} net sales</p>'+actions+table(headers,detail,receipts))
        if role in FINANCE:
            payments = [(key.title(),rupees(sum(r[key] for r in sales))) for key in PAYMENTS]
            markup += card('Payment breakdown before refunds',table(['Method','Amount'],payments))
            if not any(query.get(key) for key in ('counter','employee','shift')):
                selected = int(query.get('branch') or 0)
                expense = one(db,'SELECT COALESCE(SUM(amount),0) n FROM expenses WHERE day BETWEEN ? AND ? AND (? OR branch=?) AND (?=0 OR branch=?)',start,end,own,branch,selected,selected)['n']
                cogs = sum(r['cost'] or 0 for r in sales)
                complete = bool(sales) and all(r['cost'] is not None and r['refunded']==0 and not r['has_stock_return'] for r in sales)
                markup += card('Profit and loss',table(['Measure','Amount'],[
                    ('Net sales',rupees(totals)),('Operating expenses',rupees(expense)),('Cost of goods sold',rupees(cogs) if complete else 'Incomplete'),
                    ('Gross profit',rupees(totals-cogs) if complete else 'Unavailable'),('Operating profit',rupees(totals-cogs-expense) if complete else 'Unavailable')]))
        return markup
    if page == 'purchasing':
        return purchasing.view(db,user,page,[],branch_picker,build)
    if page == 'inventory':
        products = rows(db,'SELECT p.*,b.name branch_name FROM products p JOIN branches b ON b.id=p.branch WHERE ? OR p.branch=? ORDER BY p.name',own,branch)
        quantities = [(p,stock_quantity(db,p['id'])) for p in products]
        recent = rows(db,'''SELECT m.*,p.sku,b.name branch_name FROM movements m JOIN products p ON p.id=m.product
                             JOIN branches b ON b.id=p.branch WHERE ? OR p.branch=? ORDER BY m.id DESC LIMIT 100''',own,branch)
        fields = branch_picker+field('sku','SKU / barcode')+field('name','Product name')+field('cost','Unit cost (₹)')+field('price','Selling price (₹)')+field('minimum','Low-stock threshold','number','0')
        movement = branch_picker+select('product','Product',[(p['id'],p['branch_name']+' / '+p['sku']) for p in products])+field('quantity','Quantity change (negative to remove)','number')+field('reason','Reason or purchase reference')
        return card('Stock on hand',table(['Branch','SKU','Product','Unit price','Quantity','Status'],[(p['branch_name'],p['sku'],p['name'],rupees(p['price']),qty,'Low stock' if qty<=p['minimum'] else 'In stock') for p,qty in quantities]))+card('Add a product',build('product',fields,'Create product'))+card('Receive or adjust stock',build('stock',movement,'Record stock movement'))+card('Recent stock movements',table(['Day','Branch','SKU','Quantity','Reason'],[(m['day'],m['branch_name'],m['sku'],m['quantity'],m['reason']) for m in recent]))+purchasing.view(db,user,page,products,branch_picker,build)
    if page == 'expenses':
        records = rows(db,'SELECT x.*,b.name FROM expenses x JOIN branches b ON b.id=x.branch WHERE ? OR x.branch=? ORDER BY day DESC,x.id DESC',own,branch)
        fields = branch_picker+shift_picker(open_shifts,True)+field('day','Business date','date',today())+field('category','Expense category')+field('amount','Amount (₹)')+select('method','Payment method',[(k,k.title()) for k in PAYMENTS[:-1]])+field('remarks','Remarks',required=False)
        return card('Record expense',build('expense',fields,'Save expense'))+card('Expense register',table(['Date','Branch','Shift','Category','Amount','Method','Remarks'],[(r['day'],r['name'],r['shift'],r['category'],rupees(r['amount']),r['method'],r['remarks']) for r in records]))
    if page in {'refunds','credit'}:
        return finance.view(db,user,page,open_shifts,build)
    if page == 'attendance':
        records = rows(db,'''SELECT a.*,u.name FROM attendance a JOIN users u ON u.id=a.employee
                             WHERE ? OR (u.branch=? AND (? OR u.id=?)) ORDER BY day DESC,a.id DESC''',own,branch,role in FINANCE,user['id'])
        buttons = ''
        if not own:
            record = one(db,'SELECT * FROM attendance WHERE employee=? AND day=?',user['id'],today())
            if not record or record['departure'] is None:
                buttons = build('attendance','','Check out' if record else 'Check in')
        return card('Attendance register',buttons+table(['Date','Employee','Check-in','Check-out'],[(r['day'],r['name'],r['arrival'][11:19],(r['departure'] or '')[11:19]) for r in records]))
    if page == 'audit':
        records = rows(db,'SELECT a.*,u.name FROM audit a JOIN users u ON u.id=a.actor WHERE ? OR a.branch=? ORDER BY a.id DESC LIMIT 200',own,branch)
        return card('Recent audit events',table(['Timestamp','User','Action','Details'],[(r['time'],r['name'],r['action'],r['detail']) for r in records]))
    if page == 'settings':
        return card('Change password',build('password',field('current','Current password','password')+field('password','New password (12+ characters)','password'),'Change password'))
    raise ValueError('Page unavailable.')

STATIC = {'app.css':'text/css','app.js':'text/javascript','sw.js':'text/javascript',
          'manifest.webmanifest':'application/manifest+json','icon.png':'image/png'}
RETURN = {'sale':'entry','import':'entry','close':'shifts','approve':'shifts','cashmove':'shifts',
          'shift':'shifts','counter':'counters','counter-status':'counters','branch':'counters','employee':'team',
          'employee-status':'team','supplier':'purchasing','purchase':'purchasing','receive':'purchasing','supplier-payment':'purchasing','transfer':'inventory','stock-return':'inventory','product':'inventory','stock':'inventory','expense':'expenses',
          'refund':'refunds','request-refund':'refunds','review-refund':'refunds','credit-receipt':'credit','reopen':'shifts','attendance':'attendance','password':'settings'}


def app(env, respond):
    path = env.get('PATH_INFO','/').strip('/')
    method = env['REQUEST_METHOD']
    secure = '; Secure' if os.environ.get('SAI_SECURE_COOKIE') == '1' else ''
    login_cookie = 'sai_login'
    session_cookie = 'sai_session'
    def out(body, status='200 OK', mime='text/html; charset=utf-8', headers=()):
        if isinstance(body,str):
            body = body.encode()
        respond(status,[('Content-Type',mime),('Content-Length',str(len(body))),('Cache-Control','no-store'),
                        ('X-Content-Type-Options','nosniff'),('Referrer-Policy','same-origin'),
                        ('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),*headers])
        return [body]
    def set_cookie(name,value,max_age):
        return ('Set-Cookie',f'{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}')
    def redirect(target,headers=()):
        return out('', '303 See Other', headers=[('Location',target),*headers])
    if method=='GET' and path=='healthz':
        try:
            db_uri = DB.resolve().as_uri() + '?mode=ro'
            with close_connection(sqlite3.connect(db_uri, uri=True, timeout=2)) as health_db:
                health_db.execute('SELECT 1 FROM users LIMIT 1').fetchone()
        except sqlite3.Error:
            return out('Unavailable', '503 Service Unavailable', 'text/plain; charset=utf-8')
        return out('Sai Mart ready', mime='text/plain; charset=utf-8')
    if method=='GET' and path in STATIC:
        return out((ROOT/path).read_bytes(),mime=STATIC[path])
    if method not in {'GET','POST'}:
        return out('Method unavailable','405 Method Not Allowed')
    cookies = SimpleCookie()
    cookies.load(env.get('HTTP_COOKIE',''))
    token = cookies[session_cookie].value if session_cookie in cookies else ''
    login_token = cookies[login_cookie].value if login_cookie in cookies else ''
    moment = int(time.time())
    db = connection()
    user = None
    def sign_in(account, throttle=None):
        session = secrets.token_hex(32)
        with db:
            db.execute('DELETE FROM sessions WHERE expires<=?', (moment,))
            if token:
                db.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(token.encode()).hexdigest(),))
            db.execute('INSERT INTO sessions VALUES(?,?,?)',
                       (hashlib.sha256(session.encode()).hexdigest(),account['id'],moment+int(os.environ.get('SAI_IDLE_SECONDS','1800'))))
            if throttle:
                db.execute('DELETE FROM attempts WHERE key=?',(throttle,))
        return redirect('/',[set_cookie(session_cookie,session,86400),set_cookie(login_cookie,'',0)])

    try:
        if token:
            user = one(db,'''SELECT u.* FROM users u JOIN sessions s ON s.user=u.id
                             WHERE s.token=? AND s.expires>? AND u.active=1''',hashlib.sha256(token.encode()).hexdigest(),moment)
        if method=='GET' and not user:
            nonce = login_token if re.fullmatch(r'[a-f0-9]{48}',login_token) else secrets.token_hex(24)
            fields = field('login','Employee ID or owner login')+field('password','Password','password')
            fields += '<button class="chip" type="button" data-toggle-password hidden>Show password</button>'
            body = form('login',fields,'Sign in',nonce)
            message = 'Owner account created. Sign in with the ID and password you just set.' if env.get('QUERY_STRING')=='setup=done' else ''
            return out(layout('Sign in',card('Access your workspace',body),message=message),headers=[set_cookie(login_cookie,nonce,900)])
        if method=='POST':
            size = int(env.get('CONTENT_LENGTH') or '0')
            need(0 < size <= 350000, 'Invalid request size.')
            data = {k:v[-1] for k,v in parse_qs(env['wsgi.input'].read(size).decode(),keep_blank_values=True,max_num_fields=50).items()}
            if path=='login':
                need(login_token and hmac.compare_digest(login_token,data.get('csrf','')), 'Reload the sign-in page and retry.')
                login = data['login'].strip().lower()
                throttle = 'ip:'+env.get('REMOTE_ADDR','local')
                attempt = one(db,'SELECT * FROM attempts WHERE key=?',throttle)
                need(not attempt or attempt['until']<=moment or attempt['tries']<8, 'Too many attempts. Try again in 10 minutes.')
                account = one(db,'SELECT * FROM users WHERE login=? AND active=1',login)
                reference = account['password'] if account else '0'*32+':'+'0'*64
                valid = len(data['password'])<=128 and hmac.compare_digest(reference,password_hash(data['password'],reference.split(':')[0]))
                if not account or not valid:
                    with db:
                        db.execute('''INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET
                                      tries=CASE WHEN until<=? THEN 1 ELSE tries+1 END,
                                      until=CASE WHEN until<=? THEN excluded.until ELSE until END''',(throttle,moment+600,moment,moment))
                    raise ValueError('Login ID or password is incorrect.')
                return sign_in(account, throttle)
            need(user and hmac.compare_digest(token,data.get('csrf','')),'Session expired or form invalid. Sign in again.')
            if path=='logout':
                with db:
                    db.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(token.encode()).hexdigest(),))
                return redirect('/',[set_cookie(session_cookie,'',0)])
            with db:
                db.execute('BEGIN IMMEDIATE')
                message = write(db,user,path,data)
                db.execute('UPDATE sessions SET expires=? WHERE token=?',(moment+int(os.environ.get('SAI_IDLE_SECONDS','1800')),hashlib.sha256(token.encode()).hexdigest()))
            if path=='draft' or env.get('HTTP_X_SAI_JSON')=='1':
                return out(json.dumps({'message':message}),mime='application/json')
            args = {'msg':message}
            if path in {'sale','import'}:
                args['shift'] = data['shift']
            return redirect('/'+RETURN[path]+'?'+urlencode(args))
        if path=='login' or (not path and user['role'] not in FINANCE):
            return redirect('/'+{'cashier':'entry','inventory':'inventory','sales':'attendance'}.get(user['role'],'settings'))
        if path=='receipt':
            need(user['role'] in FINANCE | {'cashier'})
            query = parse_qs(env.get('QUERY_STRING',''),max_num_fields=5)
            sale, shift = sales_row(db, user, int(query.get('sale',[''])[0]))
            need(shift['mode']=='bills', 'Only individual bills have a receipt.')
            location = one(db, '''SELECT b.name branch,c.name counter FROM counters c
                                   JOIN branches b ON b.id=c.branch WHERE c.id=?''', shift['counter'])
            details = rows(db, '''SELECT p.sku,p.name,i.quantity,i.price FROM items i
                                   JOIN products p ON p.id=i.product WHERE i.sale=? ORDER BY p.sku''', sale['id'])
            refunded = one(db,'SELECT COALESCE(SUM(amount),0) total FROM refunds WHERE sale=?', sale['id'])['total']
            fmt = lambda value: f'INR {value//100}.{value%100:02}'
            totals = [(key.upper() if key=='upi' else key.title(),fmt(sale[key])) for key in PAYMENTS if sale[key]]
            if sale['discount']:
                totals.append(('Discount already applied',fmt(sale['discount'])))
            totals.append(('Total recorded',fmt(revenue(sale))))
            if refunded:
                totals.append(('Refunds recorded',fmt(refunded)))
                totals.append(('Net after refunds',fmt(revenue(sale)-refunded)))
            body = exchange.receipt_pdf(BRAND,sale['bill'],sale['id'],shift['day'],location['branch'],location['counter'],
                                        [(d['sku'],d['name'],d['quantity'],fmt(d['price']),fmt(d['price']*d['quantity'])) for d in details],totals)
            return out(body,mime=FORMAT['pdf'],headers=[('Content-Disposition', f'attachment; filename="sai-mart-receipt-{sale["id"]}.pdf"')])
        options = {key:(label,roles) for key,label,roles in NAV}
        need(path in options,'Page unavailable.')
        title,roles = options[path]
        need(roles is None or user['role'] in roles)
        with db:
            db.execute('UPDATE sessions SET expires=? WHERE token=?',(moment+int(os.environ.get('SAI_IDLE_SECONDS','1800')),hashlib.sha256(token.encode()).hexdigest()))
        query = {k:v[-1] for k,v in parse_qs(env.get('QUERY_STRING',''),max_num_fields=25).items()}
        if path=='history' and query.get('format') in FORMAT:
            start,end,sales = report(db,user,query)
            headers,records = report_table(sales,False)
            fmt = query['format']
            if fmt=='csv':
                buffer = io.StringIO()
                writer = csv.writer(buffer)
                writer.writerow(headers)
                writer.writerows([[("'" + v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for v in row] for row in records])
                payload = '\ufeff'+buffer.getvalue()
            elif fmt=='pdf':
                net = sum(revenue(r)-r['refunded'] for r in sales)
                payload = exchange.sales_pdf(BRAND,start,end,now(),headers,records,rupees(net).replace('₹','INR '))
            else:
                payload = xlsx(headers,records,{0,*range(7,len(headers))})
            return out(payload,mime=FORMAT[fmt],headers=[('Content-Disposition',f'attachment; filename="sai-mart-sales.{fmt}"')])
        return out(layout(title,view(db,user,token,path,query),user,token,path,query.get('msg','')))
    except (ValueError,KeyError,sqlite3.IntegrityError) as error:
        if isinstance(error,sqlite3.IntegrityError):
            message = 'Conflicting or duplicate record. Check existing records and verify your selections.'
        elif isinstance(error,KeyError):
            message = 'A required field is missing.'
        else:
            message = str(error)
        if path=='draft' or env.get('HTTP_X_SAI_JSON')=='1':
            return out(json.dumps({'message':message}),'400 Bad Request',mime='application/json')
        link = '/'+RETURN.get(path,'')
        return out(layout('Check your entry',card('Action could not be completed',f'<p role="alert">{e(message)}</p><a href="{link}">Return to workspace</a>'),user,token),'400 Bad Request')
    finally:
        db.close()


class ThreadedServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = os.name != 'nt'

    def server_bind(self):
        if os.name=='nt':
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


class LocalRequestHandler(WSGIRequestHandler):
    def log_request(self, code='-', size='-'):
        # The first-run URL is private. Never repeat its query string in access logs.
        route = self.path.partition('?')[0]
        self.log_message('"%s %s" %s %s', self.command, route, str(code), str(size))


def owner_configured():
    if not DB.is_file():
        return False
    with close_connection(sqlite3.connect(DB.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        if not one(db, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"):
            return False
        return bool(one(db, "SELECT 1 FROM users WHERE role='owner'"))


def check_backup(path):
    with close_connection(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as backup:
        need(backup.execute('PRAGMA integrity_check').fetchone()[0]=='ok','Backup integrity check failed.')
        need(not backup.execute('PRAGMA foreign_key_check').fetchone(),'Broken backup foreign key.')
        need(backup.execute("SELECT COUNT(*) FROM users WHERE role='owner' AND active=1").fetchone()[0]>0,'No active owner in backup.')
        tables = {row[0] for row in backup.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {'branches','users','counters','shifts','sales','sessions','products','movements'}
        need(expected <= tables,'Backup does not contain the Sai Mart store tables.')


def make_database_copy(source_path, destination):
    source_uri = source_path.resolve().as_uri() + '?mode=ro'
    need(source_path.is_file(),'Select an existing Sai Mart database or backup.')
    need(not any(Path(str(destination)+suffix).exists() for suffix in ('-wal','-shm','-journal')),
         'Choose a new filename without existing SQLite companion files.')
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    try:
        with close_connection(sqlite3.connect(source_uri, uri=True, timeout=15)) as source, close_connection(connection(destination)) as target:
            source.backup(target, pages=256)
            target.execute('DELETE FROM sessions')
            target.commit()
            # A backup should be a standalone file with no SQLite sidecars.
            need(target.execute('PRAGMA journal_mode=DELETE').fetchone()[0]=='delete',
                 'Could not make the backup a standalone file.')
        check_backup(destination)
    except BaseException:
        # The destination was reserved by this run. Existing database files are never overwritten.
        destination.unlink(missing_ok=True)
        raise


def restore_copy(snapshot, destination):
    need(destination.resolve() != DB.resolve(),'A restore copy must not replace the live database.')
    check_backup(snapshot)
    make_database_copy(snapshot,destination)


def create_initial_owner(login,name,branch,password,repeat):
    login, name, branch = login.strip().lower(),name.strip(),branch.strip()
    need(bool(re.fullmatch(r'[a-zA-Z0-9_.-]{2,40}',login)),
         'Use 2 to 40 letters, numbers, dots, hyphens or underscores for the login ID.')
    need(0<len(name)<=100 and 0<len(branch)<=120,'Enter an owner name and first branch name.')
    need(12<=len(password)<=128,'Use a password of 12 to 128 characters.')
    need(password==repeat,'Passwords do not match.')
    with close_connection(connection()) as db, db:
        tables = {r[0] for r in rows(db,"SELECT name FROM sqlite_master WHERE type='table'")}
        if tables:
            need('users' in tables and not one(db,"SELECT 1 FROM users") and
                 'branches' in tables and not one(db,"SELECT 1 FROM branches"),
                 'This database already has shop records. Start the existing shop or restore a verified backup.')
        db.executescript((ROOT/'schema.sql').read_text())
        finance.migrate(db)
        purchasing.migrate(db)
        db.execute('BEGIN IMMEDIATE')
        need(not one(db,"SELECT 1 FROM users") and not one(db,"SELECT 1 FROM branches"),
             'An owner or branch already exists.')
        db.execute('INSERT INTO branches(name) VALUES(?)',(branch,))
        db.execute("INSERT INTO users(login,name,password,role) VALUES(?,?,?,'owner')",(login,name,password_hash(password)))


def check_installation():
    import tempfile
    from openpyxl import load_workbook
    import defusedxml  # Required for safe workbook import.
    import PIL.Image  # ReportLab image dependency bundled with the release.
    required = ('app.css','app.js','schema.sql','phase2.sql','inventory.sql','local_setup.py')
    need(all((ROOT/name).is_file() for name in required),
         'Some software files are missing. Extract the entire ZIP again into a single folder.')
    with tempfile.TemporaryFile(dir=DB.resolve().parent):
        pass
    book = load_workbook(io.BytesIO(xlsx(['Amount'],[['25.50']],{0})), read_only=True)
    try:
        need(book.active['A2'].value==25.5,'Excel export check failed.')
    finally:
        book.close()
    pdf = exchange.receipt_pdf(BRAND,'Install check',0,today(),'Check branch','Check counter',[],[('Total','INR 0.00')])
    need(pdf.startswith(b'%PDF-'),'PDF export check failed.')
    print('PASS: Required files, storage permissions, Excel and PDF.')
    if DB.is_file():
        with close_connection(sqlite3.connect(DB.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
            need(db.execute('PRAGMA quick_check').fetchone()[0]=='ok','Database check failed. Stop billing and verify your backup.')
            need(db.execute('PRAGMA foreign_key_check').fetchone() is None,'Database references failed validation. Verify your backup.')
        print('PASS: Existing database integrity checked without changing shop records.')
    else:
        print('Fresh installation: no shop database yet. Use Start-Sai-Mart.cmd to create it.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command',choices=['init','serve','backup','check-backup','local-start','local-backup','restore-copy','local-check'])
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--file',type=Path)
    parser.add_argument('--target',type=Path)
    parser.add_argument('--no-browser',action='store_true',help='Start without opening the default browser.')
    args = parser.parse_args()

    if args.command=='local-check':
        check_installation()
    elif args.command=='init':
        need(not owner_configured(),'An owner already exists.')
        login = input('Owner login: ')
        name = input('Owner name: ')
        branch = input('First branch name: ')
        password = getpass.getpass('Owner password (12+ characters): ')
        create_initial_owner(login,name,branch,password,getpass.getpass('Repeat password: '))
        print('Workspace initialized.')
    elif args.command in {'serve','local-start'}:
        local = args.command=='local-start'
        handler = app
        setup = None
        if local:
            need(args.host=='127.0.0.1','Local Start listens on this computer only.')
            if not owner_configured():
                from local_setup import LocalSetup
                setup = LocalSetup(app,create_initial_owner,layout)
                handler = setup
        if setup is None:
            need(DB.is_file(),'Initialize the database first.')
            with close_connection(connection()) as db, db:
                db.execute('PRAGMA journal_mode=WAL')
                finance.migrate(db)
                purchasing.migrate(db)
        try:
            server = make_server(args.host,args.port,handler,server_class=ThreadedServer,
                                 handler_class=LocalRequestHandler)
        except OSError as exc:
            if args.port and (exc.errno in {48,98,10048} or getattr(exc,'winerror',None) in {10048,10013}):
                raise ValueError(f'Port {args.port} is already in use. Close the older Sai Mart window before starting this folder.') from None
            raise
        with server:
            url = f'http://{args.host}:{server.server_port}'
            entry = url+(setup.launch_path() if setup else '/')
            print(f'Open {entry}',flush=True)
            if setup:
                print('First time: open this private setup link and create your owner account.',flush=True)
            print('Keep this window open while using Sai Mart.',flush=True)
            if local and not args.no_browser:
                import webbrowser
                try:
                    opened = webbrowser.open(entry)
                except (webbrowser.Error, OSError):
                    opened = False
                if not opened:
                    print('Open the address printed above in your browser.',flush=True)
            server.serve_forever()
    elif args.command in {'backup','local-backup'}:
        destination = args.file
        if not destination and args.command=='local-backup':
            directory = DB.resolve().parent / 'backups'
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            destination = directory / ('sai-mart-'+datetime.now(ZONE).strftime('%Y%m%d-%H%M%S-%f')+'.sqlite')
        need(destination,'Provide a new backup path using --file.')
        make_database_copy(DB, destination)
        print(f'Verified database snapshot: {destination.resolve()}')
    elif args.command=='restore-copy':
        need(args.file and args.file.is_file() and args.target,
             'Use --file for the verified snapshot and --target for a new database.')
        restore_copy(args.file,args.target)
        print(f'Verified recovery copy: {args.target.resolve()}')
    else:
        need(args.file and args.file.is_file(),'Provide an existing backup using --file.')
        check_backup(args.file)
        print('Backup passed integrity, reference and owner checks.')


if __name__=='__main__':
    os.umask(0o077)
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, ImportError) as error:
        raise SystemExit(str(error)) from None
