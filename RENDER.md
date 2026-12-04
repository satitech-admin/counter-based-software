# Sai Mart on Render

The Blueprint configures one Python web service and a persistent SQLite disk. Render bills the configured instance and disk. Review the selected workspace and estimated cost before applying the Blueprint. Use a private Git repository and include application code only. Keep databases, backups and credentials outside the repository.

1. Import the application repository as a Render Blueprint. If the repository contains a parent folder, place the Sai Mart source files at the configured service root.
2. Keep the disk mounted at `/var/data`, the instance count at one, `SAI_DB=/var/data/sai-mart.sqlite`, and secure cookies enabled. Startup fails if Render has not mounted the required disk. The /healthz route then checks read-only database connectivity.
3. For a new workspace, open the Render service Shell and run `python app.py init`. Enter the owner login and password interactively. For an existing store, use the intended verified SQLite backup and restore it to the disk before opening access to staff.
4. Open the service HTTPS URL and verify owner sign-in. Verify stock and approved transaction totals with a test database before onboarding staff. Confirm persistence after restarting or redeploying the test service.
5. Schedule encrypted off-service backups and test restoring them on a separate instance. Follow the recovery instructions in README.md.

The sign-in page can serve before an owner has been created. There is no default owner credential. Deployment-time database setup preserves existing tables and applies additive finance and inventory migrations.
