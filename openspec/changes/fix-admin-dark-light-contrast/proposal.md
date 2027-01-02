# Proposal: Unified Light, Dark & Auto Contrast for Django Admin Tools Hub

Fix severe dark-mode readability bugs reported across the Django Admin Tools Hub (`_tools_shell.html`, `seller_wizard.html`, `service_setup.html`, `db_manager.html`, and the `/admin/` superuser banner in `index.html`): black-on-black table rows in `/admin/seller-wizard/?tab=demo`, pale-cyan Django Admin dark-mode links leaking onto white tabs/pills/buttons, and stark hardcoded white cards/badges clashing with Django's dark canvas.

This change ships on branch `fix/admin-dark-light-contrast` based on `main` (after merged `p-artman/marketbase#8`).
