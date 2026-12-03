"""Provision cashier and registrar accounts from environment variables."""

from api.main import provision_staff_accounts


if __name__ == "__main__":
    try:
        provision_staff_accounts()
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print("Staff accounts are ready. Existing passwords were preserved.")
