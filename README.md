# Sai Mart Smart Retail Management System

This release is a local retail pilot with a persistent database, individual logins, counter sales, stock and shift controls. It starts with an empty database. The archive contains application source, an initial schema and automated tests.

## Start the pilot

1. Extract the full archive into a writable folder. The **Windows x64 delivery bundle** includes Python and dependencies; it does not need a separate installation or internet to start. The source-only package requires Python 3.11 or newer.
2. **Windows shortcut:** double-click `Start-Sai-Mart.cmd`. The first run prompts you to create the owner login (the source-only package also installs dependencies). It opens the local website in your default browser. The terminal must stay open. After setup, keep running the launcher from the same extracted folder so you continue using the same database.
3. **Manual setup (alternative):** open a terminal in the extracted `Sai-Mart` folder. On Windows, use `py` in place of `python`.
4. Run `python -m pip install -r requirements.txt`, then run `python app.py init`. Enter your owner login, name, first branch and a unique password of at least 12 characters. The password prompt hides keystrokes.
5. Run `python app.py serve`. Open [the local workspace](http://127.0.0.1:8765/) and sign in.
6. Leave the terminal running while using the app. Restart the same command to reopen the same database. Keep the generated database file in place.

Python's IANA timezone database is required. On Windows installations where `Asia/Kolkata` is unavailable, install it with `py -m pip install tzdata`.

## Try the demo without creating shop records

Launch `Start-Sai-Mart-Demo.cmd`. Choose **Open Owner Demo** or **Open Cashier Demo** in the browser. The demo does not need a password. The demo uses port 8766 and a disposable database. It starts with one sample sale and sample stock. Use the regular launcher on port 8765 for the real shop; it starts empty. Never enter live shop details in the demo.

## Owner and manager workflow

- In **Counters & branches**, add counters to the desired branch. The owner can create additional branches. A branch manager operates within their assigned branch.
- In **Employees**, create individual staff logins. Give each employee their initial password directly and have them change it in **Account**. Cashiers need a cashier account assigned to the branch whose counter they operate.
- In **Shifts & closing**, open a shift against a cashier, counter and business date. Pick **Shift summary** for one end-of-shift total, or **Individual bills** to enter each bill and optionally deduct items from stock. Use one mode for the whole shift.
- Review individual and combined results in **Overview** and **Sales & reports**. The date filter defaults to today in Asia/Kolkata. The application stores amounts as paise and treats credit as a sale rather than a cash receipt.
- Record safe deposits or withdrawals and account for branch expenses. For a cash expense paid from the till, link it to the relevant open shift.
- Review the closing register and approve submitted closings. Expected cash is opening cash plus cash sales and deposits less withdrawals, linked cash refunds and linked cash expenses, plus cash collected against earlier credit sales. Approval preserves the recorded amounts and variance. Managers can reopen a pending close with a recorded reason. The daily cash closing view aggregates approved snapshots by branch and business date.
- For a refund, copy the Sale ID from **Sales & reports**, choose its original payment method, enter an amount and explain the reason. Refunds cannot exceed that method's original payment balance. Cashiers can request refunds for their own sales. Managers can approve or reject requests with a reason. If the original shift is closed, post a cash refund to an open till in the same branch. Refunds affect the displayed net value of the original sale and remain visible by refund date in the refund register.
- Use **Inventory** to add products and record stock receipts or adjustments. Bill items deduct stock when the sale is confirmed. Shift summaries leave stock alone.
- For cashiers, the dashboard's cashier totals show the sale under the user who operated the till. Monthly target progress attributes each sale to its selected sales associate when present and otherwise to the cashier. Store totals count each sale once.

## Quick billing and Store Assistant

- In **Sales entry**, look up an item by name or SKU and add quantity. The app combines repeated items. Press **Set full cash** or **Set full UPI** to fill the bill amount only; verify payment before saving. Split payments can still be entered manually. A suggested bill number never replaces a manually entered one.
- In **Store Assistant**, use shortcuts or ask “Aaj ki sale”, “Kal ki sale”, “Low stock”, or “Cash closing”. The assistant reads only accessible store records. Its question matching uses local rules; it does not use a chatbot model, transmit data, verify UPI payments or alter the database records it reports on.

## Cashier workflow

1. Sign in using your own login. Select your open shift.
2. Enter each payment amount in rupees. In bill mode, give every bill a unique reference within the branch. When adding products, use one `SKU,quantity` pair per line and ensure item value less discount equals the total across payment methods.
3. A server draft saves as you type. Look for **Draft saved to server** before refreshing. During a connection interruption, keep the tab open. A pending draft retries when the connection comes back. If final confirmation is interrupted, retry the same form. The application uses a save reference to prevent duplicate confirmations.
4. Use **Confirm sale** to add the sale to the register. A saved draft alone does not count toward sales. In summary mode, confirm once after tallying the shift's sales.
5. In **Shifts & closing**, enter your actual count and submit it to the manager for approval. Use **Attendance** to check in and out.

## Imports and exports

Manager CSV and XLSX import is available within open bill-level shifts. Paste CSV or select an XLSX file (first sheet, up to 200 bills). Use a `bill` column and applicable payment columns, or expand **Map custom column names** and enter the existing headings. Use values instead of formulas for payment amounts. Example:

```csv
bill,cash,upi,card,other,credit,discount
MAIN-1001,250,0,0,0,0,0
MAIN-1002,150,199,0,0,0,0
```

Choose **Validate only** to check the batch without committing it, then **Validate and save**. The entire save is atomic. Repeat uploads with the same values for the same shift are idempotent. For exported files use **CSV**, **Excel**, or **Download PDF** for a paginated report with totals and timestamps. Historical records stay available in the database independently of exports. For an individual bill, use **PDF receipt** in the sales register. This is a transaction record, not a GST tax invoice. Shift summaries do not have individual receipts.

## Data dictionary

| Tables | Responsibility |
| --- | --- |
| branches, users, counters | Branch boundaries, individual roles, account status, targets, counter status |
| shifts | Historical cashier assignment, sales mode, business date and closing snapshot |
| sales, items | Recorded payment breakdown, bill identity, idempotency key, item quantity and cost snapshots |
| refunds, cash_moves, expenses | Linked financial adjustments and branch operating expenses |
| products, movements | Branch product catalogue and signed inventory changes |
| drafts, sessions, attempts | Per-user shift drafts, expiring session tokens and login throttling |
| attendance | Daily employee check-in and check-out |
| audit | Append-only application event history |

`schema.sql` initializes SQLite with foreign keys, database constraints, WAL and uniqueness indexes. The application uses write transactions for final confirmation and inventory deduction. Set `SAI_DB` to choose a durable database path, `SAI_BRAND` for the workspace name and `SAI_IDLE_SECONDS` for inactivity expiry.

## Backup and recovery

Stop writes or use the native SQLite backup command below for a consistent snapshot while the app is running. The destination must be a new path.

```text
python app.py backup --file backup-2026-11-27.sqlite
python app.py check-backup --file backup-2026-11-27.sqlite
```

On Windows, run `Backup-Sai-Mart.cmd` to create and verify a new timestamped snapshot in the database folder’s `backups` directory. Keep a separate encrypted copy away from the counter PC. Double-click `Verify-Sai-Mart-Recovery.cmd` and enter a backup path to open a verified copy on port 8767. Use the credentials from the backup date and compare sales, stock and shift totals. The tool saves the copy under `recovery-copies`; it never replaces the live store. Treat recovery copies as sensitive and remove them when no longer needed.

Snapshots contain business data and account password hashes. Store them in an encrypted restricted location. If hosted, configure your host to run and monitor the commands on a schedule. To test a restore, copy the checked snapshot to a new database path, set `SAI_DB` to that copy, launch on a separate port and verify sales and login there. Preserve the existing database and its associated WAL files during any incident.

## Deployment status

The built-in server is for the local pilot. A shared production installation requires an authorized host and domain, a production WSGI server, TLS, `SAI_SECURE_COOKIE=1`, a persistent volume, off-host backup scheduling, and acceptance testing with the store’s approved configuration. Keep this version on one server instance serving one organization. It supports multiple branches inside that organization. No public deployment or existing POS connection is included.

Run `python -m unittest -v` from this folder to verify the automated test suite without touching real sales. The launch test uses a disposable database and tests the actual HTTP server, a duplicate sale retry, PDF/Excel downloads, a verified snapshot and a restart. See `RELEASE.md` for the six-phase status and verification scope.

## Upgrading the original pilot

1. Stop the old server and make a consistent backup using the previous build's backup command.
2. Extract this build into a new folder. Install its dependencies.
3. Set `SAI_DB` to the absolute path of the existing Sai Mart database and run `python app.py serve`. The additive migration runs on startup and keeps previous users, sales, inventory and closings. Keep the backup until you verify existing sales and user access in the updated interface.

Use **Credit collections** to see outstanding amounts and register a verified receipt with its payment method and reference. Select the current till for a cash collection after the original sale’s shift is closed. Collections affect the credit balance and till reconciliation independently of sales totals. Use a credit adjustment to reduce an unpaid balance. Refunds against money collected on credit and bank settlement disputes require a separate workflow outside this release.

## Inventory and purchasing

1. In **Inventory**, create SKU records at each participating branch. Old stock remains available as stock without a batch. Create the same SKU in both branches before transferring.
2. In **Purchasing**, add the supplier and create an order using one `SKU,quantity,unit cost` line per product. Creating an order leaves stock and payment balances unchanged until receipt.
3. Post each delivery with a reference, quantity, and lot code and expiry if applicable. A purchase line can be received in parts. Supplier balances increase on receipt. Finance users can record a verified payment against that received balance.
4. Confirmed item bills draw from eligible batches in earliest-expiry order and preserve the batch purchase cost. Expired batches remain visible for stock control and are excluded from sales and branch transfers. The stock movement screen allows a negative adjustment for disposal or shrinkage. Confirm the quantity and reason before posting.
5. Owners can post a transfer between branches using the same SKU. Source and destination update in one transaction, with lot, expiry and cost carried over.
6. Enter the Sale ID and SKU for a sellable return. The system limits the cumulative return to the quantity sold and restores an allocated lot when available. Record any customer payment refund separately in **Refunds**.

Run `python app.py serve` once against the existing database to apply the additive inventory migration. The process preserves existing sales and stock. Supplier payments are a purchasing ledger. Cash supplier payments from a counter also need a documented till withdrawal in **Shifts & closing**. Keep supplier stock purchases separate from operating expenses.
