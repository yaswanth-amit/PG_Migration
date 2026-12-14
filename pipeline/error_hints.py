"""Turns a database error into one readable sentence with the likely cause and what to do, for the connection screen, the
pre-flight report and the command line. The text of the error itself is kept (passwords removed); the hint is added."""

# (words that must all be in the lower-cased error text, hint). The first match wins, so the specific ones come first.
HINTS : list[tuple[tuple[str, ...], str]] = [
    (("login failed",), "Check the user name and password, and that the login may use this database."),
    (("password authentication failed",), "Check the user name and password."),
    (("no pg_hba.conf entry",), "PostgreSQL does not allow this PC or this user to connect. Ask the DBA to add it to pg_hba.conf."),
    (("data source name not found",), "The SQL Server ODBC driver was not found. Ask IT to install ODBC Driver 17 or 18."),
    (("im002",), "The SQL Server ODBC driver was not found. Ask IT to install ODBC Driver 17 or 18."),
    (("certificate",), "The server's TLS certificate is not trusted. Tick 'trust server certificate' or install the certificate."),
    (("ssl error",), "The secure connection failed. Check the server's encryption settings, or the driver version."),
    (("cannot open database",), "Check the database name, and that the login may open it."),
    (("database", "does not exist"), "Check the database name."),
    (("could not translate host",), "The host name is unknown. Check the spelling, the domain and the DNS."),
    (("name or service not known",), "The host name is unknown. Check the spelling, the domain and the DNS."),
    (("connection refused",), "Nothing answered on that host and port. Check the port, that the service runs, and the firewall."),
    (("could not connect",), "Check the server name / host and the port, and that this PC can reach the server."),
    (("network-related",), "Check the server name / instance and the port, that SQL Server accepts remote connections, "
                           "and that the SQL Server Browser service runs when an instance name is used."),
    (("08001",), "Check the server name / host and the port, and that this PC can reach the server."),
    (("timeout",), "The server did not answer in time. Check the network, and whether the server is overloaded."),
    (("insufficient memory",), "The SQL Server machine is short of memory. Free memory there, or ask the DBA to cap "
                               "'max server memory'. A run can be repeated: it continues where it stopped."),
    (("deadlock",), "The database chose this work as a deadlock victim. Repeat it; nothing was kept."),
    (("permission denied",), "The login lacks a right. Ask the DBA (see sql/create_target_role_postgres.sql)."),
    (("must be owner",), "The login lacks a right. Ask the DBA (see sql/create_target_role_postgres.sql)."),
    (("no space left",), "The disk of the database server is full. Free space there, then repeat."),
    (("could not extend file",), "The disk of the database server is full. Free space there, then repeat."),
    (("too many connections",), "The server has no free connection. Close other sessions, or raise max_connections."),
    (("remaining connection slots",), "The server has no free connection. Close other sessions, or raise max_connections."),
]


def hint_for(text : str) -> str:
    low = text.lower()
    for words, hint in HINTS:
        if all(w in low for w in words):
            return hint
    return ""


def scrub(text : str , secrets=()) -> str:
    """The text without the given secret values (passwords typed on the screen)."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def explain(exc : BaseException , secrets=()) -> str:
    """'ErrorType: message' without any password, plus a hint when the cause is a common one."""
    text = scrub(f"{type(exc).__name__}: {exc}", secrets)
    hint = hint_for(text)
    return f"{text} {hint}".strip()
