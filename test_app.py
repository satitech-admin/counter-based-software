import concurrent.futures
from contextlib import closing
import csv
import io
import secrets
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults
import zipfile

import app


class RetailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.path = Path(cls.directory.name) / 'test.sqlite'
        cls.old_connection = staticmethod(app.connection)
        app.connection = staticmethod(lambda path=cls.path: cls.old_connection(path))
        cls.password = 'testing-password-unique'
        cls.pwdhash = app.password_hash(cls.password)
        with closing(app.connection()) as db, db:
            db.executescript((app.ROOT/'schema.sql').read_text())
            app.finance.migrate(db)
            app.purchasing.migrate(db)

    @classmethod
    def tearDownClass(cls):
        app.connection = cls.old_connection
        cls.directory.cleanup()

    def setUp(self):
        with closing(app.connection()) as db, db:
            for name in ('stock_returns','sale_stock_movements','stock_transfers','supplier_payments','purchase_receipts','batch_movements','stock_batches','purchase_lines','purchase_orders','suppliers','closing_reviews','credit_receipts','refund_requests','refund_postings','audit','drafts','cash_moves','refunds','expenses','attendance','movements','items','sales','shifts','products','counters','sessions','attempts','users','branches'):
                if name in {'audit','sales'}:
                    db.execute(f'DROP TRIGGER IF EXISTS {name}_delete')
                db.execute(f'DELETE FROM {name}')
            db.executescript((app.ROOT/'schema.sql').read_text())
            app.finance.migrate(db)
            app.purchasing.migrate(db)
            db.executemany('INSERT INTO branches VALUES(?,?)',[(1,'Main'),(2,'North')])
            for uid,login,role,branch in [(1,'owner','owner',None),(2,'cashier','cashier',1),(3,'north','cashier',2),(4,'manager','manager',1),(5,'second','cashier',1)]:
                db.execute('INSERT INTO users(id,login,name,password,role,branch) VALUES(?,?,?,?,?,?)',(uid,login,login,self.pwdhash,role,branch))
            db.executemany('INSERT INTO counters(id,branch,name) VALUES(?,?,?)',[(1,1,'A'),(2,2,'B'),(3,1,'C')])
            for counter,employee,mode in [(1,2,'bills'),(2,3,'summary'),(3,5,'summary')]:
                db.execute("INSERT INTO shifts(counter,employee,day,label,mode,opening) VALUES(?,?,?,'Morning',?,10000)",(counter,employee,app.today(),mode))
        self.owner = self.login('owner')
        self.cashier = self.login('cashier')

    def request(self,path='/',method='GET',data=None,cookie='',query='',json_response=False):
        env = {}
        setup_testing_defaults(env)
        payload = urlencode(data or {}).encode()
        env.update(PATH_INFO=path,REQUEST_METHOD=method,QUERY_STRING=query,HTTP_COOKIE=cookie,
                   CONTENT_LENGTH=str(len(payload)), **{'wsgi.input':io.BytesIO(payload)})
        if json_response:
            env['HTTP_X_SAI_JSON']='1'
        received = []
        body = b''.join(app.app(env,lambda status,headers:received.extend((status,headers))))
        return int(received[0].split()[0]),dict(reversed(received[1])),body

    def login(self,user):
        nonce = self.request()[1]['Set-Cookie'].split(';')[0]
        result = self.request('/login','POST',{'csrf':nonce.split('=')[1],'login':user,'password':self.password},nonce)
        self.assertEqual(result[0],303,result[2])
        return result[1]['Set-Cookie'].split(';')[0]

    def post(self,path,values,cookie=None):
        cookie = cookie or self.owner
        return self.request('/'+path,'POST',{**values,'csrf':cookie.split('=')[1]},cookie)

    def sale(self,**overrides):
        return dict(shift=1,bill='B-001',request=secrets.token_hex(16),cash='60',upi='20',card='20',**overrides)

    def test_sales_permissions_and_split_payments(self):
        sale = self.sale()
        self.assertEqual(self.post('sale',sale,self.cashier)[0],303)
        self.assertEqual(self.post('sale',sale,self.cashier)[0],303)
        self.assertEqual(self.post('sale',{**sale,'shift':2},self.cashier)[0],400)
        with closing(app.connection()) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*),SUM(cash+upi+card) FROM sales').fetchone()[:],(1,10000))
            with self.assertRaises(app.sqlite3.IntegrityError):
                db.execute('DELETE FROM sales')
        self.assertEqual(self.request('/audit',cookie=self.cashier)[0],400)

    def test_confirming_sale_preserves_active_counter(self):
        payload = dict(shift=3,request=secrets.token_hex(16),cash='10',bills=1)
        response = self.post('sale',payload)
        self.assertEqual(response[0],303)
        self.assertIn('shift=3',response[1]['Location'])
        self.assertIn(b'name="shift" value="3"', self.request('/entry',cookie=self.owner,query='shift=3')[2])
        with closing(app.connection()) as db, db:
            db.execute("UPDATE shifts SET status='closed' WHERE id=3")
        page = self.request('/entry',cookie=self.owner,query='shift=3')[2]
        self.assertIn(b'This shift is no longer open', page)
        self.assertNotIn(b'id="sale-form"', page)

    def test_concurrent_counters_and_duplicate(self):
        second,third = self.login('north'),self.login('second')
        payload = self.sale()
        jobs = [(payload,self.cashier),(payload,self.cashier),({**self.sale(),'shift':2},second),({**self.sale(),'shift':3},third)]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda pair:self.post('sale',*pair)[0],jobs))
        self.assertEqual(codes,[303]*4)
        with closing(app.connection()) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sales').fetchone()[0],3)
        self.assertEqual(self.post('sale',{**self.sale(),'shift':2},second)[0],400)

    def test_draft_refresh_conflict(self):
        draft = {**self.sale(),'revision':0,'remarks':'Persistent draft note'}
        self.assertEqual(self.post('draft',draft,self.cashier)[0],200)
        self.assertIn(b'Persistent draft note',self.request('/entry',cookie=self.cashier)[2])
        self.assertEqual(self.post('draft',draft,self.cashier)[0],400)
        self.assertEqual(self.post('sale',{**draft,'revision':1},self.cashier)[0],303)
        self.assertNotIn(b'Persistent draft note',self.request('/entry',cookie=self.cashier)[2])

    def test_stock_refund_and_close(self):
        self.assertEqual(self.post('product',dict(branch=1,sku='TEA',name='Tea',cost='30',price='50',minimum=1))[0],303)
        self.assertEqual(self.post('stock',dict(branch=1,product=1,quantity=5,reason='Delivery'))[0],303)
        self.assertEqual(self.post('sale',{**self.sale(),'items':'TEA,2'},self.cashier)[0],303)
        self.assertEqual(self.post('refund',dict(sale=1,method='cash',amount='10',reason='Price adjustment'))[0],303)
        self.assertEqual(self.post('refund',dict(sale=1,method='cash',amount='60',reason='Over limit'))[0],400)
        self.assertEqual(self.post('cashmove',dict(shift=1,direction='withdraw',amount='30',reason='Safe drop'))[0],303)
        self.assertEqual(self.post('expense',dict(branch=1,shift=1,day=app.today(),category='Packaging',amount='5',method='cash',remarks=''))[0],303)
        self.assertEqual(self.post('close',dict(shift=1,actual='115',remarks=''),self.cashier)[0],303)
        self.assertEqual(self.post('approve',dict(shift=1),self.cashier)[0],400)
        self.assertEqual(self.post('approve',dict(shift=1))[0],303)
        with closing(app.connection()) as db, db:
            self.assertEqual(app.stock_quantity(db,1),3)
            self.assertEqual(db.execute('SELECT expected,actual,status FROM shifts WHERE id=1').fetchone()[:],(11500,11500,'approved'))

    def test_reports_exports_and_dates(self):
        self.post('sale',self.sale(),self.cashier)
        response = self.request('/history',cookie=self.owner,query='format=csv')
        records = list(csv.reader(io.StringIO(response[2].decode('utf-8-sig'))))
        self.assertEqual(records[1][-1],'100.00')
        response = self.request('/history',cookie=self.owner,query='format=xlsx')
        with zipfile.ZipFile(io.BytesIO(response[2])) as book:
            self.assertIn(b'100.00',book.read('xl/worksheets/sheet1.xml'))
        response = self.request('/history',cookie=self.owner,query='from=2000-01-01&to=2000-01-01')
        self.assertNotIn(b'B-001',response[2])
        for page,_,_ in app.NAV:
            self.assertEqual(self.request('/'+page,cookie=self.owner)[0],200,page)

    def test_import_atomicity(self):
        values = {'shift':1,'csv':'bill,cash\nI-01,25\nI-02,bad','preview':'0'}
        self.assertEqual(self.post('import',values)[0],400)
        values.update(csv='bill,cash\nI-01,25\nI-02,45',preview='1')
        self.assertEqual(self.post('import',values)[0],303)
        with closing(app.connection()) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sales').fetchone()[0],0)
        values['preview']='0'
        self.assertEqual(self.post('import',values)[0],303)
        self.assertEqual(self.post('import',values)[0],303)
        with closing(app.connection()) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sales').fetchone()[0],2)

    def test_credit_and_late_refund_use_current_till_once(self):
        payload = {**self.sale(),'credit':'40'}
        self.assertEqual(self.post('sale',payload,self.cashier)[0],303)
        self.assertEqual(self.post('close',{'shift':1,'actual':'160','remarks':''},self.cashier)[0],303)
        self.assertEqual(self.post('approve',{'shift':1})[0],303)
        receipt = dict(sale=1,till=3,method='cash',amount='25',reference='CR-1')
        self.assertEqual(self.post('credit-receipt',receipt)[0],303)
        self.assertEqual(self.post('credit-receipt',receipt)[0],400)
        self.assertEqual(self.post('credit-receipt',{**receipt,'till':2,'amount':'5','reference':'wrong branch'})[0],400)
        refund = dict(sale=1,method='cash',amount='10',reason='Item price correction')
        self.assertEqual(self.post('request-refund',refund,self.cashier)[0],303)
        review = dict(request_id=1,decision='approved',reason='Verified bill',till=3)
        self.assertEqual(self.post('review-refund',review,self.cashier)[0],400)
        self.assertEqual(self.post('review-refund',review)[0],303)
        self.assertEqual(self.post('review-refund',review)[0],400)
        with closing(app.connection()) as db, db:
            owner = app.one(db,'SELECT * FROM users WHERE id=1')
            till = app.shift_for(db,owner,3)
            self.assertEqual(app.closing(db,till),11500)
            self.assertEqual(app.one(db,'SELECT expected FROM shifts WHERE id=1')['expected'],16000)
            self.assertEqual(app.finance.credit_balance(db,app.one(db,'SELECT * FROM sales WHERE id=1')),1500)

    def test_reopen_retains_original_submission(self):
        close = dict(shift=1,actual='95',remarks='First count')
        self.assertEqual(self.post('close',close,self.cashier)[0],303)
        self.assertEqual(self.post('reopen',dict(shift=1,remarks='Recount requested'))[0],303)
        self.assertEqual(self.post('close',{**close,'actual':'100'},self.cashier)[0],303)
        self.assertEqual(self.post('approve',dict(shift=1))[0],303)
        self.assertEqual(self.post('reopen',dict(shift=1,remarks='Too late'))[0],400)
        with closing(app.connection()) as db, db:
            self.assertEqual([tuple(row) for row in db.execute('SELECT action,actual FROM closing_reviews ORDER BY id')],
                             [('close',9500),('reopen',9500),('close',10000),('approve',10000)])

    def test_excel_mapped_import_and_pdf(self):
        import base64
        from openpyxl import Workbook
        book = Workbook()
        book.active.append(['Invoice ID','Tender Cash'])
        book.active.append(['XL-234',62.5])
        workbook = io.BytesIO()
        book.save(workbook)
        payload = dict(shift=1,excel=base64.b64encode(workbook.getvalue()).decode(),
                       map_bill='Invoice ID',map_cash='Tender Cash',preview='1')
        self.assertEqual(self.post('import',payload)[0],303)
        self.assertEqual(self.post('import',{**payload,'preview':'0'})[0],303)
        self.assertEqual(self.post('import',{**payload,'excel':'bad!','preview':'0'})[0],400)
        response = self.request('/history',cookie=self.owner,query='format=csv')
        self.assertIn(b'XL-234',response[2])
        self.assertIn(b'62.50',response[2])
        code, headers, pdf = self.request('/history',cookie=self.owner,query='format=pdf')
        self.assertEqual(code,200)
        self.assertEqual(headers['Content-Type'],'application/pdf')
        self.assertTrue(pdf.startswith(b'%PDF'))

    def setup_purchase(self):
        for branch in (1,2):
            status,_,body = self.post('product',dict(branch=branch,sku='TEA',name='Tea',cost='30',price='50',minimum=1))
            self.assertEqual(status,303,body)
        self.assertEqual(self.post('supplier',dict(branch=1,name='Tea Supplier',contact='Store contact'))[0],303)
        self.assertEqual(self.post('purchase',dict(supplier=1,reference='PO-1',lines='TEA,8,20.50'))[0],303)

    def test_partial_receipts_supplier_liability_and_transfer(self):
        self.setup_purchase()
        delivery = dict(line=1,reference='GR-1',quantity=5,lot='LOT-A',expiry='2099-01-01')
        self.assertEqual(self.post('receive',delivery)[0],303)
        self.assertEqual(self.post('receive',delivery)[0],400)
        self.assertEqual(self.post('receive',{**delivery,'reference':'GR-2','quantity':4})[0],400)
        self.assertEqual(self.post('receive',{**delivery,'reference':'GR-2','quantity':3})[0],303)
        payment = dict(order=1,reference='SUP-1',method='upi',amount='100')
        self.assertEqual(self.post('supplier-payment',payment)[0],303)
        self.assertEqual(self.post('supplier-payment',{**payment,'reference':'SUP-2','amount':'65'})[0],400)
        transfer = dict(reference='TR-1',source=1,destination=2,quantity=3)
        manager = self.login('manager')
        self.assertEqual(self.post('transfer',transfer,manager)[0],400)
        self.assertEqual(self.post('transfer',transfer)[0],303)
        self.assertEqual(self.post('transfer',transfer)[0],400)
        with closing(app.connection()) as db, db:
            self.assertEqual(app.stock_quantity(db,1),5)
            self.assertEqual(app.stock_quantity(db,2),3)
            batch = app.purchasing.batches(db,2)[0]
            self.assertEqual((batch['lot'],batch['expiry'],batch['unit_cost']),('LOT-A','2099-01-01',2050))
            self.assertEqual(app.purchasing.payable(db,1),6400)

    def test_expiry_sale_allocation_and_bounded_return(self):
        self.setup_purchase()
        expired = dict(line=1,reference='GR-old',quantity=3,lot='OLD',expiry='2000-01-01')
        self.assertEqual(self.post('receive',expired)[0],400)
        with closing(app.connection()) as db, db:
            batch = app.purchasing.batch(db,1,'OLD','2000-01-01',1900)
            app.purchasing.move(db,1,3,'Historic batch','2000-01-01',[(batch,3)])
        sale = {**self.sale(),'items':'TEA,2'}
        self.assertEqual(self.post('sale',sale,self.cashier)[0],400)
        self.assertEqual(self.post('receive',{**expired,'reference':'GR-new','lot':'NEW','expiry':'2099-01-01'})[0],303)
        self.assertEqual(self.post('sale',sale,self.cashier)[0],303)
        with closing(app.connection()) as db, db:
            owner = app.one(db,'SELECT * FROM users WHERE id=1')
            self.assertEqual(app.report(db,owner,{})[2][0]['cost'],4100)
        request = dict(sale=1,sku='TEA',reference='RT-1',quantity=1,reason='Sealed and sellable')
        self.assertEqual(self.post('stock-return',request,self.cashier)[0],400)
        self.assertEqual(self.post('stock-return',request)[0],303)
        self.assertEqual(self.post('stock-return',request)[0],400)
        self.assertEqual(self.post('stock-return',{**request,'reference':'RT-2','quantity':2})[0],400)
        with closing(app.connection()) as db, db:
            self.assertEqual({row['lot']:row['balance'] for row in app.purchasing.batches(db,1)},{'OLD':3,'NEW':2})
            self.assertEqual(db.execute('SELECT COUNT(*) FROM refunds').fetchone()[0],0)

    def test_xlsx_amounts_are_numeric_and_bill_ids_remain_text(self):
        from openpyxl import load_workbook
        self.assertEqual(self.post('sale',dict(shift=1,bill='00017',request=secrets.token_hex(16),
                                              cash='9.75',upi='10.50'),self.cashier)[0],303)
        response = self.request('/history',cookie=self.owner,query='format=xlsx')
        self.assertEqual(response[0],200)
        book = load_workbook(io.BytesIO(response[2]),read_only=True)
        try:
            data = list(book.active.values)
            self.assertEqual(data[1][2],'00017')
            self.assertEqual(data[1][7],9.75)
            self.assertEqual(data[1][8],10.5)
            self.assertEqual(data[1][14],20.25)
        finally:
            book.close()

    def test_real_shop_never_accepts_demo_login(self):
        code, headers, page = self.request('/')
        self.assertEqual(code, 200)
        self.assertIn(b'type="password"',page)
        self.assertNotIn(b'Open Owner Demo',page)
        nonce_cookie = headers['Set-Cookie'].split(';')[0]
        result = self.request('/demo-login','POST',{'demo_role':'owner','csrf':nonce_cookie.split('=')[1]},nonce_cookie)
        self.assertEqual(result[0],400)
        self.assertIn(b'Session expired or form invalid',result[2])

    def test_store_assistant_reads_scoped_sales_and_stock(self):
        self.assertEqual(self.post('sale',self.sale(),self.cashier)[0],303)
        north = self.login('north')
        self.assertEqual(self.post('sale',dict(shift=2,request=secrets.token_hex(16),cash='2000',bills=1),north)[0],303)
        query = urlencode({'q':'aaj ki sale kitni hai'})
        owner = self.request('/assistant',cookie=self.owner,query=query)[2]
        cashier = self.request('/assistant',cookie=self.cashier,query=query)[2]
        self.assertIn('₹2,100.00'.encode(),owner)
        self.assertIn('₹100.00'.encode(),cashier)
        self.assertNotIn('₹2,100.00'.encode(),cashier)
        query = urlencode({'q':'कल की बिक्री'})
        self.assertIn(b'0 saved records',self.request('/assistant',cookie=self.owner,query=query)[2])
        self.assertEqual(self.post('product',dict(branch=1,sku='TEA',name='Tea',cost='30',price='50',minimum=1))[0],303)
        with closing(app.connection()) as db, db:
            branch = app.purchasing.batch(db,1,'expired','2020-01-01',100)
            app.purchasing.move(db,1,5,'Old stock',app.today(),[(branch,5)])
        self.assertIn(b'TEA',self.request('/assistant',cookie=self.owner,query='topic=stock')[2])
        cashier = self.request('/assistant',cookie=self.cashier,query='topic=stock')[2]
        self.assertIn(b'not available for your login',cashier)
        self.assertNotIn(b'TEA',cashier)
        self.assertIn(b'Expected cash',self.request('/assistant',cookie=self.cashier,query='topic=closing')[2])
        self.assertIn(b'Choose a shortcut', self.request('/assistant',cookie=self.owner,query='q=sales+this+month')[2])

    def test_quick_sale_catalog_scoped_to_counter(self):
        self.post('product',dict(branch=1,sku='TEA',name='Tea & milk',cost='30',price='50',minimum=1))
        self.post('product',dict(branch=2,sku='NORTHONLY',name='North only',cost='30',price='50',minimum=1))
        page = self.request('/entry',cookie=self.cashier,query='shift=1')[2]
        self.assertIn(b'quick-catalogue',page)
        self.assertIn(b'value="TEA" label="Tea &amp; milk" data-price="5000"',page)
        self.assertNotIn(b'NORTHONLY',page)

    def test_bill_receipt_roles_and_summary(self):
        self.assertEqual(self.post('sale',self.sale(),self.cashier)[0],303)
        owner = self.request('/receipt',cookie=self.owner,query='sale=1')
        self.assertEqual(owner[0],200)
        self.assertTrue(owner[2].startswith(b'%PDF'))
        self.assertIn('receipt-1.pdf',owner[1]['Content-Disposition'])
        self.assertEqual(self.request('/receipt',cookie=self.cashier,query='sale=1')[0],200)
        self.assertEqual(self.request('/receipt',cookie=self.login('north'),query='sale=1')[0],400)
        self.assertEqual(self.request('/receipt',cookie=self.login('second'),query='sale=1')[0],400)
        self.assertEqual(self.post('sale',dict(shift=3,request=secrets.token_hex(16),cash='10',bills=1),self.login('second'))[0],303)
        self.assertEqual(self.request('/receipt',cookie=self.owner,query='sale=2')[0],400)
        self.assertIn(b'/receipt?sale=1',self.request('/history',cookie=self.owner)[2])

    def test_backup_restore(self):
        self.post('sale',self.sale(),self.cashier)
        copy = self.path.with_name('restored.sqlite')
        source = app.connection()
        dest = type(self).old_connection(copy)
        source.backup(dest)
        source.close()
        self.assertEqual(dest.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        self.assertEqual(dest.execute('SELECT COUNT(*) FROM sales').fetchone()[0],1)
        dest.close()


if __name__=='__main__':
    unittest.main()
