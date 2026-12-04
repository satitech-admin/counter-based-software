# Sai Mart | Live-store Windows x64 handover

| Phase | Pilot implementation | Remaining for the full brief |
| --- | --- | --- |
| 1. Foundation | Database, empty owner setup, individual logins, role and branch checks, English responsive workspace | MFA, password recovery, custom permissions, Hindi UI, logo upload and platform super admin |
| 2. Sales | Counter and employee status, historical shift assignment, bill and summary entry, split payments, CSV/XLSX validation, custom column mapping, credit collection receipts, autosaved server drafts and sales history | Billing-provider integration, settlement automation and offline persistence |
| 3. Cash and reports | Cash reconciliation, supervisor approval, shift submission/reopening history, approved daily totals, refund approvals, date and branch filters, CSV/Excel and downloadable paginated PDF | Scheduled daily closing snapshots, replacement bill and void workflows, and detailed tax reports |
| 4. ERP | Stock ledger, supplier orders and partial receipts, supplier payment balances, expiry-aware batch allocation, branch transfers, bill-linked sellable returns, bounded refunds, expenses, attendance and cost-aware profit view | Leave, payroll, tax fields, expense approvals and detailed return-period cost reporting |
| 5. Intelligence | Multi-branch oversight for one organization, period sales, cashier and counter rankings, targets and in-dashboard alerts | Incentives, scheduled summaries, official WhatsApp/email, advanced forecasting, AI assistant and multiple isolated organizations |
| 6. Reliability and delivery | Database write locking, unique keys, audit events, draft conflict detection, single-tab reconnect retry, PWA metadata, backup/check commands and local source handover | Persistent offline queue, device authorization, production hosting, automated backup monitoring, independent security review and browser/PWA acceptance |

## Audit updates

- Sale confirmation captures the cashier’s current entries, locks editing until the result comes back and preserves split payments.
- Excel sales amounts are numbers that can be summed in Excel; bill numbers remain text so leading zeroes are preserved.
- A second launcher reports an occupied port without starting setup against a different folder. The installation check validates basic reporting and database integrity without modifying existing records.

## Local launch and backup

- The Windows x64 client ZIP has an offline runtime; the source-only distribution needs Python 3.11+ and dependencies. Double-click `Start-Sai-Mart.cmd` and create an owner account. The real shop has no default credentials.
- This distributor ZIP opens the real store only. First-time browser setup requires a private local link and creates exactly one owner and one branch. Sample records and demo login are not shipped. Existing store databases are not reinitialized.
- The recovery launcher opens a verified copy on its own port and cannot replace the live database. Sale confirmation keeps the selected open counter.
- Cashiers can find items by name/SKU, merge quantities, suggest an unused-style bill reference derived from the request, and fill the full cash or UPI amount without overwriting an existing split.
- Store Assistant provides read-only local shortcuts and Hinglish keyword queries for limited daily reports.
- The sales register now includes a downloadable PDF receipt for individual bills. It is not a GST tax invoice.
- Use `Backup-Sai-Mart.cmd` for a timestamped, integrity-checked copy. It does not overwrite an earlier snapshot. Retain a separate, encrypted copy.
- Hosting remains separate. The Render blueprint uses a persistent disk and checks database connectivity without exposing store records.

## Verification

Twelve automated integration tests exercise the WSGI app and isolated SQLite databases. They cover login, denied access, cross-branch restrictions, overlapping counter entry, duplicate retry, draft recovery and conflict, split payments, inventory deduction, refund limits, expense-aware till reconciliation, closing approval, date filters, CSV and XLSX contents, CSV import rollback, mapped XLSX import, a generated PDF, refund request approval across tills, credit balance and closing revision preservation, backup restoration, partial supplier receipts, duplicate and excess-quantity checks, supplier liabilities, transfer permissions, batch and cost preservation, expired-stock exclusion and bill-linked restocking. JavaScript syntax is checked with Node.

An additional end-to-end test starts the actual HTTP server, creates and signs in the owner, records a cashier sale, prevents a duplicate retry, downloads PDF and Excel, verifies a snapshot and confirms that the sale survives a restart. The Render tests check boot-time migration and configuration. Receipt authorization, private browser setup, an empty initial store, and protection of the existing store database are also tested. The supplied Windows binaries and launchers still need acceptance on the target Windows PC. Live hosting, visual/browser acceptance, and PWA installation are not covered by the HTTP test.
