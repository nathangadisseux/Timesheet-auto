def main():
    import sys
    import ssl
    import truststore
    import xmlrpc.client
    from getpass import getpass
    from collections import defaultdict
    from datetime import datetime
    from zoneinfo import ZoneInfo

    APPLY = "--dry-run" not in sys.argv
    SUBMIT = "--dry-run" not in sys.argv
    URL = "https://odoo.vki.ac.be"
    DB = "vki_odoo"
    # ==========================================
    # USER CONFIGURATION
    # ==========================================

    import json
    from pathlib import Path

    CONFIG_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    CONFIG_FILE = CONFIG_DIR / "config.json"
    print(f"Configuration: {CONFIG_FILE}")
    settings = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig")) if CONFIG_FILE.exists() else {}
    if not isinstance(settings, dict):
        raise SystemExit("Invalid config.json: expected a JSON object")
    keys = ("username", "project", "task", "description")
    if "--setup" in sys.argv or not all(isinstance(settings.get(k), str) and settings[k].strip() for k in keys):
        print("=== USER CONFIGURATION ===")
        for key in keys:
            old = settings.get(key, "")
            settings[key] = input(f"{key.title()}" + (f" [{old}]" if old else "") + ": ").strip() or old
            if not settings[key]:
                raise SystemExit(f"{key} is required")
        CONFIG_FILE.write_text(json.dumps({k: settings[k] for k in keys}, indent=2), encoding="utf-8")
    USERNAME, PROJECT, TASK, DESCRIPTION = (settings[k] for k in keys)


    # ==========================================
    # END OF USER CONFIGURATION
    # ==========================================

    SHEET = "hr_timesheet_sheet.sheet"
    LINE = "account.analytic.line"
    ATTENDANCE = "vki_time_clock.daily_attendance"

    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    password = getpass("Odoo password: ")

    common = xmlrpc.client.ServerProxy(
        URL + "/xmlrpc/2/common", context=context
    )

    uid = common.authenticate(DB, USERNAME, password, {})

    if not uid:
        raise SystemExit("Authentication failed or unexpected user")

    models = xmlrpc.client.ServerProxy(
        URL + "/xmlrpc/2/object", context=context
    )

    def rpc(model, method, args=None, kwargs=None):
        return models.execute_kw(
            DB, uid, password, model, method,
            args or [], kwargs or {}
        )


    # ==========================================
    # RESOLVE ODOO IDENTIFIERS
    # ==========================================

    projects = rpc(
        "project.project", "search_read",
        [[["name", "=", PROJECT]]],
        {"fields": ["name", "analytic_account_id"]}
    )

    if len(projects) != 1:
        raise SystemExit(
            f"Project not found or ambiguous: {PROJECT}"
        )

    PROJECT_ID = projects[0]["id"]

    account = projects[0]["analytic_account_id"]

    if not account:
        raise SystemExit("No analytic account linked to project")

    ACCOUNT_ID = account[0]

    tasks = rpc(
        "project.task", "search_read",
        [[
            ["project_id", "=", PROJECT_ID],
            ["name", "=", TASK]
        ]],
        {"fields": ["name"]}
    )

    if len(tasks) != 1:
        raise SystemExit(
            f"Task not found or ambiguous: {TASK}"
        )

    TASK_ID = tasks[0]["id"]

    print("\n=== USER CONFIGURATION ===")
    print(f"Username:    {USERNAME}")
    print(f"User ID:     {uid}")
    print(f"Project:     {PROJECT} ({PROJECT_ID})")
    print(f"Account ID:  {ACCOUNT_ID}")
    print(f"Task:        {TASK} ({TASK_ID})")
    print(f"Description: {DESCRIPTION}")

    today = datetime.now(ZoneInfo("Europe/Brussels")).date().isoformat()

    sheets = rpc(
        SHEET, "search_read",
        [[["user_id", "=", uid]]],
        {
            "fields": [
                "date_from", "date_to", "state",
                "timesheet_ids", "attendances_ids",
                "total_attendance", "total_timesheet"
            ],
            "order": "date_from desc",
            "limit": 20
        }
    )

    print("\n=== TIMESHEET AUTOMATION ===" if APPLY else "\n=== TIMESHEET DRY RUN ===")

    for sheet in sheets:

        print(f"\n{sheet['date_from']} -> {sheet['date_to']}")
        print(f"Status: {sheet['state']}")

        if sheet["state"] != "draft":
            print("Already submitted - skipped")
            continue


        attendances = rpc(
            ATTENDANCE, "read",
            [sheet["attendances_ids"]],
            {"fields": [
                "date", "time_to_bill",
                "type_am", "type_pm",
                "anomaly", "pending_correction"
            ]}
        ) if sheet["attendances_ids"] else []

        lines = rpc(
            LINE, "read",
            [sheet["timesheet_ids"]],
            {"fields": ["date", "unit_amount", "leave_id"]}
        ) if sheet["timesheet_ids"] else []

        recorded = defaultdict(float)
        leave_days = set()

        for line in lines:
            recorded[line["date"]] += line["unit_amount"]
            if line["leave_id"]:
                leave_days.add(line["date"])

        if not attendances:
            print("No attendance data - manual review")
            continue

        total_expected = sum(a["time_to_bill"] for a in attendances)

        if abs(total_expected - sheet["total_attendance"]) > 0.001:
            print("Attendance mismatch - manual review")
            continue

        total_missing = 0.0
        planned = []

        for day in sorted(attendances, key=lambda a: a["date"]):

            date = day["date"]

            if date > today:
                print(f"{date} | Future day - skipped")
                continue
            expected = day["time_to_bill"]
            existing = recorded[date]
            missing = max(0, round(expected - existing, 6))

            if (
                day["anomaly"]
                or day["pending_correction"]
                or day["type_am"] != "normal"
                or day["type_pm"] != "normal"
                or date in leave_days
            ):
                status = "REVIEW" if missing > 0.001 else "OK"
                missing = 0
            elif existing > expected + 0.001:
                status = "EXCESS - REVIEW"
            else:
                status = "ADD" if missing > 0.001 else "OK"

            print(
                f"{date} | "
                f"Expected: {expected:5.2f} | "
                f"Existing: {existing:5.2f} | "
                f"Add: {missing:5.2f} | {status}"
            )

            total_missing += missing

            if status == "ADD" and missing > 0.001:
                planned.append((date, missing))

        print(f"Total proposed addition: {total_missing:.2f} h")

        if APPLY and planned:
            answer = input(
                f"Confirm these hours were worked on {PROJECT} / {TASK} "
                "and create missing lines? [y/N]: "
            )

            if answer.lower() == "y":
                for date, missing in planned:

                    current = rpc(
                        SHEET, "read", [[sheet["id"]]],
                        {"fields": ["state", "timesheet_ids"]}
                    )[0]

                    if current["state"] != "draft":
                        raise SystemExit("Sheet no longer editable")

                    current_lines = rpc(
                        LINE, "read",
                        [current["timesheet_ids"]],
                        {"fields": ["date", "unit_amount"]}
                    ) if current["timesheet_ids"] else []

                    current_hours = sum(
                        l["unit_amount"]
                        for l in current_lines
                        if l["date"] == date
                    )

                    if abs(current_hours - recorded[date]) > 0.001:
                        raise SystemExit("Hours changed - run again")

                    line_id = rpc(
                        LINE, "create",
                        [{
                            "date": date,
                            "name": DESCRIPTION,
                            "account_id": ACCOUNT_ID,
                            "project_id": PROJECT_ID,
                            "task_id": TASK_ID,
                            "user_id": uid,
                            "unit_amount": missing,
                            "percentage_mode": False,
                            "percent_amount": 100.0
                        }]
                    )

                    print(f"Created line {line_id}: {date}")

                    updated = rpc(
                        SHEET, "read", [[sheet["id"]]],
                        {"fields": ["timesheet_ids"]}
                    )[0]

                    if line_id not in updated["timesheet_ids"]:
                        raise SystemExit(
                            "Line created but not linked to sheet. "
                            "Stop and inspect Odoo."
                        )


        if SUBMIT:

            if sheet["date_to"] >= today:
                print("Week not finished - submission skipped")
                continue

            current = rpc(
                SHEET, "read", [[sheet["id"]]],
                {"fields": [
                    "state", "total_attendance",
                    "total_timesheet", "total_difference",
                    "attendances_ids", "timesheet_ids"
                ]}
            )[0]

            if current["state"] != "draft":
                continue

            if abs(current["total_difference"]) > 0.001:
                print("Incomplete sheet - submission skipped")
                continue

            if not current["attendances_ids"]:
                print("Missing attendance - submission skipped")
                continue

            attendance_check = rpc(
                ATTENDANCE, "read",
                [current["attendances_ids"]],
                {"fields": [
                    "date", "time_to_bill",
                    "anomaly", "pending_correction"
                ]}
            )

            if any(
                a["anomaly"] or a["pending_correction"]
                for a in attendance_check
            ):
                print("Attendance anomaly - submission skipped")
                continue

            current_lines = rpc(
                LINE, "read", [current["timesheet_ids"]],
                {"fields": ["date", "unit_amount"]}
            ) if current["timesheet_ids"] else []

            daily_hours = defaultdict(float)
            expected_hours = defaultdict(float)

            for line in current_lines:
                daily_hours[line["date"]] += line["unit_amount"]

            for day in attendance_check:
                expected_hours[day["date"]] += day["time_to_bill"]

            dates = set(daily_hours) | set(expected_hours)

            if any(
                abs(daily_hours[d] - expected_hours[d]) > 0.001
                for d in dates
            ):
                print("Daily mismatch - submission skipped")
                continue

            if current["total_attendance"] <= 0 or abs(
                sum(expected_hours.values())
                - current["total_attendance"]
            ) > 0.001 or abs(
                sum(daily_hours.values())
                - current["total_timesheet"]
            ) > 0.001:
                print("Invalid totals - submission skipped")
                continue

            answer = input(
                f"Submit week {sheet['date_from']} "
                "to manager? [y/N]: "
            )

            if answer.lower() == "y":

                rpc(
                    SHEET,
                    "action_timesheet_confirm",
                    [[sheet["id"]]]
                )

                result = rpc(
                    SHEET, "read", [[sheet["id"]]],
                    {"fields": ["state"]}
                )[0]

                if result["state"] == "confirm":
                    print("SUCCESS: Waiting Approval")
                else:
                    print("Unexpected status:", result["state"])


    if APPLY or SUBMIT:
        print("\\nAPPLY COMPLETE")
    else:
        print("\\nDRY RUN COMPLETE - No data modified")


if __name__ == "__main__":
    import sys
    if "--self-test" in sys.argv:
        import ssl, truststore
        from zoneinfo import ZoneInfo
        truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ZoneInfo("Europe/Brussels")
        print("Self-test OK")
        sys.exit(0)
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled. Previous changes are not undone.")
    except Exception as exc:
        print(f"Error: {exc}")
        sys.exit(1)
    finally:
        if getattr(sys, "frozen", False) and sys.stdin.isatty():
            input("\nPress Enter to exit...")
