CREATE TABLE IF NOT EXISTS suppliers(
    id INTEGER PRIMARY KEY, branch INTEGER NOT NULL REFERENCES branches,
    name TEXT NOT NULL, contact TEXT NOT NULL, UNIQUE(branch,name)
);
CREATE TABLE IF NOT EXISTS purchase_orders(
    id INTEGER PRIMARY KEY, supplier INTEGER NOT NULL REFERENCES suppliers,
    reference TEXT NOT NULL, ordered TEXT NOT NULL, actor INTEGER NOT NULL REFERENCES users,
    UNIQUE(supplier,reference)
);
CREATE TABLE IF NOT EXISTS purchase_lines(
    id INTEGER PRIMARY KEY, purchase_order INTEGER NOT NULL REFERENCES purchase_orders,
    product INTEGER NOT NULL REFERENCES products, quantity INTEGER NOT NULL CHECK(quantity>0),
    unit_cost INTEGER NOT NULL CHECK(unit_cost>=0), UNIQUE(purchase_order,product)
);
CREATE TABLE IF NOT EXISTS stock_batches(
    id INTEGER PRIMARY KEY, product INTEGER NOT NULL REFERENCES products,
    lot TEXT NOT NULL, expiry TEXT NOT NULL, unit_cost INTEGER NOT NULL CHECK(unit_cost>=0),
    UNIQUE(product,lot,expiry,unit_cost)
);
CREATE TABLE IF NOT EXISTS batch_movements(
    movement INTEGER NOT NULL REFERENCES movements, batch INTEGER NOT NULL REFERENCES stock_batches,
    quantity INTEGER NOT NULL CHECK(quantity!=0), PRIMARY KEY(movement,batch)
);
CREATE TABLE IF NOT EXISTS purchase_receipts(
    id INTEGER PRIMARY KEY, line INTEGER NOT NULL REFERENCES purchase_lines, reference TEXT NOT NULL,
    movement INTEGER NOT NULL UNIQUE REFERENCES movements, quantity INTEGER NOT NULL CHECK(quantity>0),
    actor INTEGER NOT NULL REFERENCES users, UNIQUE(line,reference)
);
CREATE TABLE IF NOT EXISTS supplier_payments(
    id INTEGER PRIMARY KEY, purchase_order INTEGER NOT NULL REFERENCES purchase_orders,
    reference TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0), method TEXT NOT NULL,
    recorded TEXT NOT NULL, actor INTEGER NOT NULL REFERENCES users, UNIQUE(purchase_order,reference)
);
CREATE TABLE IF NOT EXISTS stock_transfers(
    id INTEGER PRIMARY KEY, reference TEXT NOT NULL UNIQUE, source INTEGER NOT NULL REFERENCES products,
    destination INTEGER NOT NULL REFERENCES products, quantity INTEGER NOT NULL CHECK(quantity>0),
    outbound INTEGER NOT NULL UNIQUE REFERENCES movements, inbound INTEGER NOT NULL UNIQUE REFERENCES movements,
    actor INTEGER NOT NULL REFERENCES users
);
CREATE TABLE IF NOT EXISTS sale_stock_movements(
    sale INTEGER NOT NULL REFERENCES sales, product INTEGER NOT NULL REFERENCES products,
    movement INTEGER NOT NULL UNIQUE REFERENCES movements, PRIMARY KEY(sale,product)
);
CREATE TABLE IF NOT EXISTS stock_returns(
    id INTEGER PRIMARY KEY, sale INTEGER NOT NULL, product INTEGER NOT NULL,
    movement INTEGER NOT NULL UNIQUE REFERENCES movements, quantity INTEGER NOT NULL CHECK(quantity>0),
    reference TEXT NOT NULL, actor INTEGER NOT NULL REFERENCES users,
    FOREIGN KEY(sale,product) REFERENCES items(sale,product), UNIQUE(sale,reference)
);
CREATE INDEX IF NOT EXISTS batch_movements_batch ON batch_movements(batch);
CREATE INDEX IF NOT EXISTS stock_batches_product ON stock_batches(product);
CREATE INDEX IF NOT EXISTS stock_returns_item ON stock_returns(sale,product);
