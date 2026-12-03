"""Provision the two staff accounts using the API's existing password hashing."""
import os

from api.main import database, now_iso, password_hash


def main() -> None:
    accounts = (
        ("cashier", "School Cashier", "CASHIER_PASSWORD"),
        ("registrar", "School Registrar", "REGISTRAR_PASSWORD"),
    )
    passwords = {key: os.environ.get(key, "") for _, _, key in accounts}
    if any(not 16 <= len(password) <= 200 for password in passwords.values()):
        raise SystemExit("Set CASHIER_PASSWORD and REGISTRAR_PASSWORD to unique passwords of 16–200 characters.")
    if len(set(passwords.values())) != len(accounts):
        raise SystemExit("Use a different password for each staff account.")

    with database() as connection:
        for role, name, key in accounts:
            salt, digest = password_hash(passwords[key])
            connection.execute(
                """INSERT INTO users (identifier, role, name, password_salt, password_digest, created_at)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (identifier) DO NOTHING""",
                (role, role, name, salt, digest, now_iso()),
            )
            account = connection.execute(
                "SELECT role FROM users WHERE identifier=?", (role,)
            ).fetchone()
            if account["role"] != role:
                raise SystemExit(f"Username {role} already belongs to another role.")
    print("Staff accounts are ready. Existing passwords were preserved.")


if __name__ == "__main__":
    main()
