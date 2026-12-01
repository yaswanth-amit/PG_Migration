"""Make the .env lines for the role passwords:   python -m access.make_hash

Asks for the password without showing it and prints ONE line holding its SHA-256, not the password.
Paste the line into the .env of the PC that should accept that password. Never commit .env.
"""
import getpass

from access.roles import ROLES, env_line


def main() -> None:
    print("Roles:", ", ".join(f"{i}) {r}" for i, r in enumerate(ROLES, start=1)))
    choice = input("Role number: ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(ROLES):
        raise SystemExit("Choose one of the numbers above.")
    role = ROLES[int(choice) - 1]
    password = getpass.getpass(f"Password for {role}: ")
    if getpass.getpass("Again: ") != password or not password:
        raise SystemExit("The two entries differ, or are empty. Nothing printed.")
    print("\nPut this line in .env:\n" + env_line(role, password))


if __name__ == "__main__":
    main()
