from pathlib import Path


def migrate(db):
    db.executescript(Path(__file__).with_name('phase2.sql').read_text())


def credit_balance(db, sale):
    return db.execute("""SELECT ? - COALESCE((SELECT SUM(amount) FROM refunds WHERE sale=? AND method='credit'),0)
                                  - COALESCE((SELECT SUM(amount) FROM credit_receipts WHERE sale=?),0)""",
                      (sale['credit'], sale['id'], sale['id'])).fetchone()[0]


def write(db, user, action, data):
    from app import FINANCE, MANAGERS, PAYMENTS, log, money, need, now, one, sales_row, shift_for, today

    role = user['role']
    request = None
    if action == 'review-refund':
        need(role in MANAGERS)
        request = one(db, 'SELECT * FROM refund_requests WHERE id=?', int(data['request_id']))
        need(request and request['state']=='pending', 'Choose a pending request.')
        sale_id, method, amount, reason = (request[key] for key in ('sale','method','amount','reason'))
        decision, note = data['decision'], data['reason'].strip()
        need(decision in {'approved','rejected'} and note, 'Select a decision and give a review note.')
    else:
        sale_id, method, amount = int(data['sale']), data['method'], money(data['amount'])
        reason = data.get('reason','').strip()
    sale, shift = sales_row(db,user,sale_id)

    def cash_shift():
        target = shift_for(db,user,int(data['till'])) if data.get('till') else shift
        need(target['branch']==shift['branch'] and target['status']=='open',
             'Select an open cash shift in the original sale’s branch.')
        return target

    if action == 'credit-receipt':
        need(role in FINANCE and method in PAYMENTS[:-1])
        reference = data['reference'].strip()
        need(reference and 0 < amount <= credit_balance(db,sale),
             'Enter a receipt reference and an amount within the outstanding credit balance.')
        target = cash_shift() if method=='cash' else None
        db.execute('INSERT INTO credit_receipts(sale,shift,method,amount,reference,received,actor) VALUES(?,?,?,?,?,?,?)',
                   (sale_id,target['id'] if target else None,method,amount,reference,now(),user['id']))
        log(db,user,action,f'Sale #{sale_id}, receipt {reference}',shift['branch'])
        return 'Credit collection recorded.'

    need(method in PAYMENTS and reason, 'Select a payment method and give a reason.')
    if action == 'request-refund':
        need(role=='cashier')
        need(0 < amount <= sale[method], 'Refund exceeds the original payment.')
        pending = one(db,"SELECT id FROM refund_requests WHERE sale=? AND method=? AND state='pending'",sale_id,method)
        need(not pending,'A request for this payment method is already pending.')
        db.execute('INSERT INTO refund_requests(sale,requested_by,method,amount,reason,created) VALUES(?,?,?,?,?,?)',
                   (sale_id,user['id'],method,amount,reason,now()))
        log(db,user,action,f'Sale #{sale_id}',shift['branch'])
        return 'Refund request sent for review.'

    need(role in MANAGERS)
    refund = None
    if not request or decision=='approved':
        prior = one(db,'SELECT COALESCE(SUM(amount),0) n FROM refunds WHERE sale=? AND method=?',sale_id,method)['n']
        available = credit_balance(db,sale) if method=='credit' else sale[method]-prior
        need(0 < amount <= available, 'Refund exceeds the remaining original payment balance.')
        target = cash_shift() if method=='cash' else None
        refund = db.execute('INSERT INTO refunds(sale,day,method,amount,reason) VALUES(?,?,?,?,?)',
                            (sale_id,target['day'] if target else today(),method,amount,reason)).lastrowid
        if target:
            db.execute('INSERT INTO refund_postings VALUES(?,?)',(refund,target['id']))
        log(db,user,'refund',f'Refund #{refund} for sale #{sale_id}',shift['branch'])
    if request:
        db.execute('UPDATE refund_requests SET reviewer=?,reviewed=?,state=?,review_note=?,refund=? WHERE id=?',
                   (user['id'],now(),decision,note,refund,request['id']))
        log(db,user,action,f"Request #{request['id']} {decision}",shift['branch'])
        return f'Refund request {decision}.'
    return 'Refund recorded.'


def view(db, user, page, open_shifts, build):
    from app import MANAGERS, PAYMENTS, card, field, rows, rupees, select, table

    role, branch = user['role'], user['branch']
    own = role=='owner'
    till_picker = select('till','Cash shift (defaults to original if open)',
                         [(s['id'],f"#{s['id']} {s['branch_name']} / {s['counter']} · {s['day']}") for s in open_shifts],True)
    if page=='credit':
        sales = rows(db, """SELECT s.*,b.name branch_name FROM sales s JOIN branches b ON b.id=s.branch_id
                            WHERE s.credit>0 AND (? OR s.branch_id=?) ORDER BY s.id DESC""",own,branch)
        balances = [(r,credit_balance(db,r)) for r in sales]
        history = rows(db, """SELECT r.*,s.bill FROM credit_receipts r JOIN sales s ON s.id=r.sale
                              WHERE ? OR s.branch_id=? ORDER BY r.id DESC LIMIT 200""",own,branch)
        fields = select('sale','Outstanding sale',[(r['id'],f"#{r['id']} {r['branch_name']} / {r['bill']} · {rupees(n)}") for r,n in balances if n>0])
        fields += select('method','Collection method',[(k,k.title()) for k in PAYMENTS[:-1]])+field('amount','Amount (₹)')+field('reference','Receipt reference')+till_picker
        return (card('Outstanding credit',table(['Sale','Bill','Branch','Original credit','Outstanding'],
                    [(r['id'],r['bill'],r['branch_name'],rupees(r['credit']),rupees(n)) for r,n in balances if n>0]))+
                card('Record a credit collection',build('credit-receipt',fields,'Save collection'))+
                card('Collection history',table(['Sale','Bill','Date/time','Method','Amount','Receipt'],
                    [(r['sale'],r['bill'],r['received'],r['method'],rupees(r['amount']),r['reference']) for r in history])))
    records = rows(db,'''SELECT r.*,s.bill,b.name,p.shift till FROM refunds r JOIN sales s ON s.id=r.sale
                         JOIN shifts h ON h.id=s.shift JOIN branches b ON b.id=s.branch_id
                         LEFT JOIN refund_postings p ON p.refund=r.id
                         WHERE (? OR s.branch_id=?) AND (? OR h.employee=?) ORDER BY r.id DESC''',own,branch,role!='cashier',user['id'])
    requests = rows(db,'''SELECT r.*,s.bill FROM refund_requests r JOIN sales s ON s.id=r.sale
                          WHERE (? OR s.branch_id=?) AND (? OR r.requested_by=?) ORDER BY r.id DESC''',own,branch,role!='cashier',user['id'])
    result = card('Refund register',table(['Date','Branch','Sale','Bill','Method','Amount','Cash shift','Reason'],
                  [(r['day'],r['name'],r['sale'],r['bill'],r['method'],rupees(r['amount']),r['till'],r['reason']) for r in records]))
    result += card('Refund requests',table(['ID','Sale','Method','Amount','State','Reason','Review note'],
                   [(r['id'],r['sale'],r['method'],rupees(r['amount']),r['state'],r['reason'],r['review_note']) for r in requests]))
    fields = field('sale','Original sale ID','number')+select('method','Payment method',[(k,k.title()) for k in PAYMENTS])+field('amount','Amount (₹)')+field('reason','Reason')
    if role=='cashier':
        result += card('Request a refund',build('request-refund',fields,'Submit request'))
    if role in MANAGERS:
        result += card('Record a refund',build('refund',fields+till_picker,'Record refund'))
        pending = [(r['id'],f"#{r['id']} · {r['bill']} · {rupees(r['amount'])}") for r in requests if r['state']=='pending']
        if pending:
            review = select('request_id','Request',pending)+select('decision','Decision',[('approved','Approve'),('rejected','Reject')])+field('reason','Review note')+till_picker
            result += card('Review a refund request',build('review-refund',review,'Save decision'))
    return result
