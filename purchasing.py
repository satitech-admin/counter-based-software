from datetime import date, timedelta
from pathlib import Path


def migrate(db):
    db.executescript(Path(__file__).with_name('inventory.sql').read_text())


def batches(db, product):
    return db.execute("""SELECT b.*, COALESCE(SUM(m.quantity),0) balance FROM stock_batches b
                         LEFT JOIN batch_movements m ON m.batch=b.id WHERE b.product=?
                         GROUP BY b.id HAVING balance>0 ORDER BY b.expiry='',b.expiry,b.id""",(product,)).fetchall()


def batch(db, product, lot, expiry, cost):
    db.execute('INSERT INTO stock_batches(product,lot,expiry,unit_cost) VALUES(?,?,?,?) ON CONFLICT DO NOTHING',
               (product,lot,expiry,cost))
    return db.execute('SELECT id FROM stock_batches WHERE product=? AND lot=? AND expiry=? AND unit_cost=?',
                      (product,lot,expiry,cost)).fetchone()[0]


def move(db, product, quantity, reason, day, allocations=()):
    movement = db.execute('INSERT INTO movements(product,quantity,reason,day) VALUES(?,?,?,?)',
                          (product,quantity,reason,day)).lastrowid
    db.executemany('INSERT INTO batch_movements VALUES(?,?,?)',
                   [(movement,batch_id,quantity) for batch_id,quantity in allocations])
    return movement


def issue(db, product, quantity, business_day, sellable):
    from app import need, stock_quantity

    stock = batches(db,product)
    untracked = stock_quantity(db,product)-sum(record['balance'] for record in stock)
    remaining = quantity
    allocations = []
    for record in stock:
        if sellable and record['expiry'] and record['expiry'] < business_day:
            continue
        amount = min(remaining,record['balance'])
        if amount:
            allocations.append((record,-amount))
            remaining -= amount
    need(0 <= remaining <= untracked, 'Insufficient eligible stock for this quantity.')
    return allocations


def received_quantity(db,line):
    return db.execute('SELECT COALESCE(SUM(quantity),0) FROM purchase_receipts WHERE line=?',(line,)).fetchone()[0]


def payable(db,order):
    return db.execute("""SELECT COALESCE((SELECT SUM(r.quantity*l.unit_cost) FROM purchase_receipts r
                         JOIN purchase_lines l ON l.id=r.line WHERE l.purchase_order=?),0)
                         - COALESCE((SELECT SUM(amount) FROM supplier_payments WHERE purchase_order=?),0)""",
                      (order,order)).fetchone()[0]


def write(db,user,action,data):
    from app import FINANCE, MANAGERS, PAYMENTS, STOCK, day, log, money, need, now, one, rows, scope, today

    role = user['role']
    branch = None
    reference = data.get('reference','').strip()
    if action=='supplier':
        branch = int(data['branch'])
        scope(user,branch)
        name = data['name'].strip()
        need(role in STOCK and name,'Enter a supplier name.')
        db.execute('INSERT INTO suppliers(branch,name,contact) VALUES(?,?,?)',(branch,name,data.get('contact','').strip()))
    elif action=='purchase':
        supplier = one(db,'SELECT * FROM suppliers WHERE id=?',int(data['supplier']))
        need(role in STOCK and supplier and reference,'Choose a supplier and enter a purchase order reference.')
        branch = supplier['branch']
        scope(user,branch)
        entries = []
        for line in data['lines'].splitlines():
            if not line.strip():
                continue
            parts = [part.strip() for part in line.split(',')]
            need(len(parts)==3,'Use SKU, quantity, unit cost on each line.')
            sku, quantity, cost = parts
            product = one(db,'SELECT id FROM products WHERE branch=? AND sku=?',branch,sku)
            need(product and 0<int(quantity)<=100000 and cost,'Enter a valid branch SKU, quantity and unit cost.')
            entries.append((product['id'],int(quantity),money(cost)))
        need(0<len(entries)<=100,'Enter between 1 and 100 purchase lines.')
        order = db.execute('INSERT INTO purchase_orders(supplier,reference,ordered,actor) VALUES(?,?,?,?)',
                           (supplier['id'],reference,today(),user['id'])).lastrowid
        db.executemany('INSERT INTO purchase_lines(purchase_order,product,quantity,unit_cost) VALUES(?,?,?,?)',
                       [(order,*entry) for entry in entries])
    elif action=='receive':
        line = one(db,'''SELECT l.*,p.branch FROM purchase_lines l JOIN products p ON p.id=l.product
                         WHERE l.id=?''',int(data['line']))
        need(role in STOCK and line and reference,'Choose a purchase line and enter a delivery reference.')
        branch = line['branch']
        scope(user,branch)
        quantity = int(data['quantity'])
        need(0<quantity<=line['quantity']-received_quantity(db,line['id']),'Quantity exceeds the unreceived order balance.')
        expiry = day(data['expiry']) if data.get('expiry') else ''
        need(not expiry or expiry>=today(),'Expired stock cannot be received.')
        lot = data.get('lot','').strip()
        need(not expiry or lot,'Enter a lot code for an expiry-tracked item.')
        batch_id = batch(db,line['product'],lot,expiry,line['unit_cost'])
        movement = move(db,line['product'],quantity,f'Purchase receipt {reference}',today(),[(batch_id,quantity)])
        db.execute('INSERT INTO purchase_receipts(line,reference,movement,quantity,actor) VALUES(?,?,?,?,?)',
                   (line['id'],reference,movement,quantity,user['id']))
    elif action=='supplier-payment':
        order = one(db,'''SELECT o.*,s.branch FROM purchase_orders o JOIN suppliers s ON s.id=o.supplier
                          WHERE o.id=?''',int(data['order']))
        need(role in FINANCE and order and reference,'Choose a purchase order and enter a payment reference.')
        branch = order['branch']
        scope(user,branch)
        amount,method = money(data['amount']),data['method']
        need(method in PAYMENTS[:-1] and 0<amount<=payable(db,order['id']),'Payment must be within the received stock balance.')
        db.execute('INSERT INTO supplier_payments(purchase_order,reference,amount,method,recorded,actor) VALUES(?,?,?,?,?,?)',
                   (order['id'],reference,amount,method,now(),user['id']))
    elif action=='transfer':
        need(role=='owner' and reference)
        source = one(db,'SELECT * FROM products WHERE id=?',int(data['source']))
        destination = one(db,'SELECT * FROM products WHERE id=?',int(data['destination']))
        need(source and destination and source['branch']!=destination['branch'] and source['sku']==destination['sku'],
             'Choose the same SKU in two different branches.')
        branch = source['branch']
        quantity = int(data['quantity'])
        need(quantity>0,'Enter a positive transfer quantity.')
        allocations = issue(db,source['id'],quantity,today(),True)
        outgoing = [(r['id'],n) for r,n in allocations]
        incoming = [(batch(db,destination['id'],r['lot'],r['expiry'],r['unit_cost']),-n) for r,n in allocations]
        untracked = quantity-sum(n for _,n in incoming)
        if untracked:
            batch_id = batch(db,destination['id'],'','',source['cost'])
            match = next((i for i,(key,_) in enumerate(incoming) if key==batch_id),None)
            if match is None:
                incoming.append((batch_id,untracked))
            else:
                incoming[match] = (batch_id,incoming[match][1]+untracked)
        outbound = move(db,source['id'],-quantity,f'Transfer {reference} out',today(),outgoing)
        inbound = move(db,destination['id'],quantity,f'Transfer {reference} in',today(),incoming)
        db.execute('INSERT INTO stock_transfers(reference,source,destination,quantity,outbound,inbound,actor) VALUES(?,?,?,?,?,?,?)',
                   (reference,source['id'],destination['id'],quantity,outbound,inbound,user['id']))
    elif action=='stock-return':
        need(role in MANAGERS | {'inventory'} and reference)
        item = one(db,'''SELECT i.*,p.branch FROM items i JOIN products p ON p.id=i.product
                         WHERE i.sale=? AND p.sku=?''',int(data['sale']),data['sku'].strip())
        need(item,'Enter an existing sale and a SKU on that bill.')
        branch = item['branch']
        scope(user,branch)
        quantity = int(data['quantity'])
        returned = one(db,'SELECT COALESCE(SUM(quantity),0) n FROM stock_returns WHERE sale=? AND product=?',
                       item['sale'],item['product'])['n']
        need(data['reason'].strip() and 0<quantity<=item['quantity']-returned,'Enter a reason and a quantity within the remaining returnable stock.')
        original_batches = rows(db,'''SELECT b.batch,-b.quantity sold FROM sale_stock_movements m
                                      JOIN batch_movements b ON b.movement=m.movement WHERE m.sale=? AND m.product=?
                                      ORDER BY b.batch''',item['sale'],item['product'])
        balance, allocations = quantity, []
        for record in original_batches:
            previous = one(db,'''SELECT COALESCE(SUM(b.quantity),0) n FROM stock_returns r JOIN batch_movements b
                                 ON b.movement=r.movement WHERE r.sale=? AND r.product=? AND b.batch=?''',
                           item['sale'],item['product'],record['batch'])['n']
            restored = min(balance,record['sold']-previous)
            if restored:
                allocations.append((record['batch'],restored))
                balance -= restored
        movement = move(db,item['product'],quantity,f"Sale #{item['sale']} return {reference}: {data['reason'].strip()}",today(),allocations)
        db.execute('INSERT INTO stock_returns(sale,product,movement,quantity,reference,actor) VALUES(?,?,?,?,?,?)',
                   (item['sale'],item['product'],movement,quantity,reference,user['id']))
    else:
        raise ValueError('Unknown inventory action.')
    log(db,user,action,reference or data.get('name',''),branch)
    return 'Inventory record saved.'


def view(db,user,page,products,branch_picker,build):
    from app import FINANCE, STOCK, PAYMENTS, card, field, rows, rupees, select, table, today

    own, branch, role = user['role']=='owner',user['branch'],user['role']
    reference = field('reference','Unique reference')
    quantity = field('quantity','Quantity','number')
    if page=='inventory':
        tracked = [(p,r) for p in products for r in batches(db,p['id'])]
        expiry_window = (date.fromisoformat(today())+timedelta(days=30)).isoformat()
        result = card('Stock batches',table(['Branch','SKU','Lot','Expiry','On hand','Status'],
                      [(p['branch_name'],p['sku'],r['lot'],r['expiry'],r['balance'],
                        'Expired' if r['expiry'] and r['expiry']<today() else 'Expires soon' if r['expiry'] and r['expiry']<=expiry_window else 'Available') for p,r in tracked]))
        result += card('Return sellable stock from a bill',build('stock-return',field('sale','Sale ID','number')+
                       field('sku','SKU')+quantity+reference+field('reason','Reason'),'Restore stock')+
                       '<p>Record any payment refund in Refunds.</p>')
        returns = rows(db,'''SELECT r.*,p.sku,b.name branch_name,m.day,m.reason FROM stock_returns r
                              JOIN products p ON p.id=r.product JOIN branches b ON b.id=p.branch
                              JOIN movements m ON m.id=r.movement WHERE ? OR p.branch=?
                              ORDER BY r.id DESC LIMIT 100''',own,branch)
        result += card('Recent stock returns',table(['Date','Branch','Sale','SKU','Reference','Quantity','Reason'],
                       [(r['day'],r['branch_name'],r['sale'],r['sku'],r['reference'],r['quantity'],r['reason']) for r in returns]))
        if own:
            options = [(p['id'],f"{p['branch_name']} / {p['sku']} · {p['name']}") for p in products]
            result += card('Transfer stock between branches',build('transfer',select('source','Source SKU',options)+
                           select('destination','Destination SKU',options)+quantity+reference,'Post transfer'))
            transfers = rows(db,'''SELECT t.*,p.sku,a.name source_name,b.name destination_name
                                  FROM stock_transfers t JOIN products p ON p.id=t.source
                                  JOIN products q ON q.id=t.destination JOIN branches a ON a.id=p.branch
                                  JOIN branches b ON b.id=q.branch ORDER BY t.id DESC LIMIT 100''')
            result += card('Recent transfers',table(['Reference','SKU','From','To','Quantity'],
                           [(t['reference'],t['sku'],t['source_name'],t['destination_name'],t['quantity']) for t in transfers]))
        return result
    suppliers = rows(db,'''SELECT s.*,b.name branch_name FROM suppliers s JOIN branches b ON b.id=s.branch
                           WHERE ? OR s.branch=? ORDER BY s.name''',own,branch)
    orders = rows(db,'''SELECT o.*,s.name supplier_name,b.name branch_name FROM purchase_orders o
                        JOIN suppliers s ON s.id=o.supplier JOIN branches b ON b.id=s.branch
                        WHERE ? OR s.branch=? ORDER BY o.id DESC''',own,branch)
    lines = rows(db,'''SELECT l.*,o.reference,p.sku,b.name branch_name FROM purchase_lines l
                       JOIN purchase_orders o ON o.id=l.purchase_order JOIN products p ON p.id=l.product
                       JOIN branches b ON b.id=p.branch WHERE ? OR p.branch=? ORDER BY l.id DESC''',own,branch)
    balances = [(line,received_quantity(db,line['id'])) for line in lines]
    debt = [(order,payable(db,order['id'])) for order in orders]
    receipts = rows(db,'''SELECT r.reference,r.quantity,o.reference order_ref,p.sku,m.day
                          FROM purchase_receipts r JOIN purchase_lines l ON l.id=r.line
                          JOIN purchase_orders o ON o.id=l.purchase_order JOIN products p ON p.id=l.product
                          JOIN movements m ON m.id=r.movement WHERE ? OR p.branch=? ORDER BY r.id DESC LIMIT 100''',own,branch)
    payments = rows(db,'''SELECT x.*,o.reference order_ref FROM supplier_payments x JOIN purchase_orders o
                          ON o.id=x.purchase_order JOIN suppliers s ON s.id=o.supplier
                          WHERE ? OR s.branch=? ORDER BY x.id DESC LIMIT 100''',own,branch)
    result = card('Supplier directory',table(['Branch','Supplier','Contact'],
                  [(s['branch_name'],s['name'],s['contact']) for s in suppliers]))
    result += card('Purchase orders',table(['Order','Branch','SKU','Ordered','Received','Remaining','Unit cost'],
                   [(l['reference'],l['branch_name'],l['sku'],l['quantity'],n,l['quantity']-n,rupees(l['unit_cost'])) for l,n in balances]))
    result += card('Supplier balances',table(['Order','Supplier','Branch','Outstanding on received stock'],
                   [(o['reference'],o['supplier_name'],o['branch_name'],rupees(n)) for o,n in debt]))
    if role in STOCK:
        result += card('Add supplier',build('supplier',branch_picker+field('name','Supplier')+
                       field('contact','Contact',required=False),'Save supplier'))
        supplier_options = [(s['id'],f"{s['branch_name']} / {s['name']}") for s in suppliers]
        result += card('Create purchase order',build('purchase',select('supplier','Supplier',supplier_options)+reference+
                       '<label class="wide">Order lines, one SKU,quantity,unit cost per line<textarea name="lines" rows="4" required></textarea></label>',
                       'Create purchase order'))
        options = [(l['id'],f"{l['branch_name']} / {l['reference']} / {l['sku']} · {l['quantity']-n} remaining") for l,n in balances if n<l['quantity']]
        if options:
            result += card('Receive a delivery',build('receive',select('line','Open purchase line',options)+reference+quantity+
                           field('lot','Lot code',required=False)+field('expiry','Expiry','date',required=False),'Post receipt'))
    if role in FINANCE and any(n>0 for _,n in debt):
        options = [(o['id'],f"{o['reference']} / {o['supplier_name']} · {rupees(n)}") for o,n in debt if n>0]
        result += card('Record supplier payment',build('supplier-payment',select('order','Order',options)+reference+
                       field('amount','Paid amount (₹)')+select('method','Payment method',[(k,k.title()) for k in PAYMENTS[:-1]]),'Save payment'))
    return result+card('Recent deliveries',table(['Date','Order','SKU','Delivery reference','Quantity'],
                     [(r['day'],r['order_ref'],r['sku'],r['reference'],r['quantity']) for r in receipts]))+card('Recent supplier payments',
                     table(['Time','Order','Reference','Method','Amount'],[(r['recorded'],r['order_ref'],r['reference'],r['method'],rupees(r['amount'])) for r in payments]))
