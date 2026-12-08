# VKI Timesheet

Unofficial tool for VKI Odoo. Confirm institutional authorization before distribution.

Download the matching build from the Actions tab. Windows: extract and double-click VKI_Timesheet.exe. macOS: extract both ZIP layers and open Launch.command or run ./VKI_Timesheet in Terminal. Choose ARM64 for Apple Silicon and x64 for Intel. Binaries are unsigned; follow institutional security policy.

First run asks for username, exact project and task names, and description. Settings are saved locally; the Odoo password is requested every time and is not saved.

Normal execution proposes missing hours and submission of complete past weeks, each with explicit confirmation. Confirm only hours actually worked on the selected project. --dry-run is read-only for Odoo; --setup changes local settings. --self-test checks dependencies without connecting to Odoo.

Requires access to VKI Odoo and a trusted server certificate. Live behavior must be validated before distribution.

Build locally with Python 3.12: pip install -r requirements.txt; python -m PyInstaller --onefile --console --collect-all truststore --collect-all tzdata --name VKI_Timesheet timesheet.py.
