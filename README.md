# Sai Mart Smart Retail Management System

This release is a single-PC retail application with a persistent database, individual logins, counter sales, stock and shift controls. It starts with an empty database. The archive contains application source, an initial schema and automated tests.

## Install the live store on a Windows x64 PC

1. Extract the full live-store ZIP into a writable, restricted folder on the shop PC. The Windows x64 bundle contains its own runtime and does not require a separate Python installation or an internet connection.
2. Optionally run `Check-Sai-Mart.cmd` to verify storage, report exports and an existing database without changing shop records. Then double-click `Start-Sai-Mart.cmd`. On a fresh store, the browser opens **First-time store setup**. Create an owner login, password and first branch. If the browser does not open, copy the private setup URL printed in the launcher window, including the setup key. Do not share that URL.
3. After setup, sign in with the credentials you just created. Existing stores go directly to sign-in at `http://127.0.0.1:8765/`.
4. Keep the launcher window open while working. Reopen the same folder each day to use the same database. Back up existing records before upgrading; do not start entering new records in a fresh copy by mistake.
5. Add counters and individual cashier accounts. Load opening stock, set opening cash, then open a shift. Verify the first recorded sale, the receipt and shift closing. Save a verified closing backup.

The separate source-only distribution needs Python 3.11+ and its requirements. Manual administration and hosted initialization use an interactive terminal and `python app.py init`. Do not run it against an existing shop.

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

The built-in launcher is for a single Windows PC. A shared production installation requires an authorized host and domain, a production WSGI server, TLS, `SAI_SECURE_COOKIE=1`, a persistent volume, off-host backup scheduling, and acceptance testing with the store’s approved configuration. Keep this version on one server instance serving one organization. It supports multiple branches inside that organization. No public deployment or existing POS connection is included.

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
