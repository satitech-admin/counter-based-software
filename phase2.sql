CREATE TABLE IF NOT EXISTS refund_postings(
    refund INTEGER PRIMARY KEY REFERENCES refunds,
    shift INTEGER NOT NULL REFERENCES shifts
);
CREATE TABLE IF NOT EXISTS refund_requests(
    id INTEGER PRIMARY KEY,
    sale INTEGER NOT NULL REFERENCES sales,
    requested_by INTEGER NOT NULL REFERENCES users,
    method TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount>0),
    reason TEXT NOT NULL,
    created TEXT NOT NULL,
    reviewer INTEGER REFERENCES users,
    reviewed TEXT,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','approved','rejected')),
    review_note TEXT,
    refund INTEGER UNIQUE REFERENCES refunds
);
CREATE TABLE IF NOT EXISTS credit_receipts(
    id INTEGER PRIMARY KEY,
    sale INTEGER NOT NULL REFERENCES sales,
    shift INTEGER REFERENCES shifts,
    method TEXT NOT NULL CHECK(method IN ('cash','upi','card','other')),
    amount INTEGER NOT NULL CHECK(amount>0),
    reference TEXT NOT NULL,
    received TEXT NOT NULL,
    actor INTEGER NOT NULL REFERENCES users,
    UNIQUE(sale,reference)
);
CREATE TABLE IF NOT EXISTS closing_reviews(
    id INTEGER PRIMARY KEY,
    shift INTEGER NOT NULL REFERENCES shifts,
    actor INTEGER NOT NULL REFERENCES users,
    action TEXT NOT NULL CHECK(action IN ('close','approve','reopen')),
    time TEXT NOT NULL,
    expected INTEGER,
    actual INTEGER,
    note TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS credit_receipts_shift ON credit_receipts(shift);
CREATE INDEX IF NOT EXISTS refund_postings_shift ON refund_postings(shift);
CREATE INDEX IF NOT EXISTS refund_requests_sale ON refund_requests(sale);
