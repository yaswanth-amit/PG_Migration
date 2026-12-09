"""Rules for the starter YAML draft, learned from the REVIEWED mappings.

The reviewed YAML files show how this project decides things: which lookup resolves which natural key, how a float becomes a
numeric, how a NULL is treated in a NOT NULL column, how flags and audit columns are filled. `learn()` reads them once and
`draft_column()` applies the same habits to a new pair of columns, so the draft looks like a file written by the team.
Everything stays a DRAFT: each line carries a short reason, and a human reviews before it becomes a mapping.
"""
import json
import re
from collections import Counter

from pipeline import mapping_overrides as mo


_YAML_WORDS = {"true", "false", "null", "yes", "no", "on", "off", "y", "n", "~"}


def _norm(name : str) -> str:
    from ui.schema_view import normalize
    return normalize(name)


# Direct copies the team always writes, whatever else the table has: source column -> target column (plain copy, no lookup).
# Add a line here to teach the draft a new one; it shows on the Help tab under "Learned lookups".
FIXED_COPIES : dict[str, str] = {
    "mc": "machine_interface_id",
    "comp": "component_interface_id",
    "opn": "operation_interface_id",
    "opr": "operator_interface_id",
}


class Playbook:
    """What the reviewed mappings teach: lookups per source column name, name aliases, how often each habit is used."""

    def __init__(self) -> None:
        self.lookups : dict[str, Counter] = {}          # normalised source column -> Counter of (table, match_col, return, on_miss)
        self.aliases : dict[str, Counter] = {}          # normalised source column -> Counter of target column names (names differ)
        self.audit : dict[str, dict] = {}               # target column -> the reviewed rule used for it most often
        self.exact : dict[str, Counter] = {}            # normalised source column -> Counter of (dst, params json, src): the lookups as written
        self.by_stem : dict[str, Counter] = {}          # 'employee' -> Counter of (table, match_col, return, on_miss)
        self.tables = 0

    def lookup_for(self, src_name : str) -> tuple | None:
        found = self.lookups.get(_norm(src_name))
        return found.most_common(1)[0][0] if found else None

    def lookups_for(self, src_name : str) -> list[tuple[str, dict]]:
        """Every lookup the reviewed mappings write for a source column of this name: [(target column, params)], most used first.
        Source column names inside the params (match values) are replaced by `src_name` as it is spelt in the new table."""
        out, seen = [], set()
        for (dst, params_json, learned_src), _ in self.exact.get(_norm(src_name), Counter()).most_common():
            if dst in seen:
                continue
            seen.add(dst)
            params = json.loads(params_json)
            for key in ("match", "predefined_match"):
                if key in params:
                    params[key] = {k: (src_name if isinstance(v, str) and v.lower() == learned_src.lower() else v)
                                   for k, v in params[key].items()}
            out.append((dst, params))
        return out

    def learned_lookups(self) -> list[dict]:
        """For the help page: every lookup the reviewed mappings teach, one row per (source column, target column)."""
        rows = []
        for counter in self.exact.values():
            for (dst, params_json, src), uses in counter.most_common():
                params = json.loads(params_json)
                rows.append({"source column": src, "target column": dst, "table": params.get("table", ""),
                             "matched on": ", ".join(f"{k} = {v}" for k, v in (params.get("match") or {}).items()),
                             "returns": params.get("return", ""), "if no match": params.get("on_miss") or "NULL, row kept",
                             "used in": uses})
        rows += [{"source column": s, "target column": d, "table": "", "matched on": "", "returns": "direct copy",
                  "if no match": "", "used in": "always"} for s, d in FIXED_COPIES.items()]
        return sorted(rows, key=lambda r: (r["table"], r["source column"].lower(), r["target column"]))

    def copy_for(self, src_name : str) -> str | None:
        """The target column the team always copies this source column into (FIXED_COPIES), or None."""
        return {_norm(k): v for k, v in FIXED_COPIES.items()}.get(_norm(src_name))

    def alias_for(self, src_name : str, min_uses : int = 2) -> str | None:
        found = self.aliases.get(_norm(src_name))
        if not found:
            return None
        name, uses = found.most_common(1)[0]
        return name if uses >= min_uses else None


def learn(ms) -> Playbook:
    book = Playbook()
    audit_seen : dict[str, Counter] = {}
    for m in ms.tables.values():
        book.tables += 1
        for c in m.columns:
            if c.rule == "lookup" and c.src and "." not in c.src and "table" in c.params:
                spec = (c.dst, json.dumps(c.params, default=str), c.src)
                book.exact.setdefault(_norm(c.src), Counter())[spec] += 1
            if c.rule == "lookup" and c.src and "table" in c.params and len(c.params.get("match", {})) == 1:
                (match_col, _), = c.params["match"].items()
                key = (c.params["table"], match_col, c.params["return"], c.params.get("on_miss") or "")
                book.lookups.setdefault(_norm(c.src), Counter())[key] += 1
                if c.params["return"] == "iot_id":
                    book.by_stem.setdefault(c.params["table"].split("_")[0], Counter())[key] += 1
            elif c.src and c.rule in ("copy", "cast", "coalesce", "bool", "trim") and _norm(c.src) != _norm(c.dst):
                book.aliases.setdefault(_norm(c.src), Counter())[c.dst] += 1
            if c.dst in ("updated_by", "created_by", "created_at", "valid_from", "updated_at", "is_active"):
                audit_seen.setdefault(c.dst, Counter())[(c.rule, tuple(sorted((k, str(v)) for k, v in c.params.items())))] += 1
    for dst, counter in audit_seen.items():
        (rule, params), _ = counter.most_common(1)[0]
        book.audit[dst] = {"rule": rule, **dict(params)}
    return book


# ----------------------------------------------------------------------------- one column

def _fmt(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", text) and text.lower() not in _YAML_WORDS:
        return text                                    # the team writes plain names unquoted
    return '"' + text.replace('"', '\\"') + '"'


def line(dst : str, src : str | None, rule : str, params : dict | None = None, note : str = "") -> dict:
    """A column rule as the YAML line the team writes: {dst: x, src: Y, rule: r, k: v}   # note."""
    parts = [f"dst: {dst}"] + ([f"src: {_fmt(src)}"] if src else []) + [f"rule: {rule}"]
    parts += [f"{k}: {_fmt(v) if not isinstance(v, dict) else '{' + ', '.join(f'{a}: {_fmt(b)}' for a, b in v.items()) + '}'}"
              for k, v in (params or {}).items()]
    return {"dst": dst, "src": src, "rule": rule, "params": params or {}, "note": note,
            "text": "{" + ", ".join(parts) + "}" + (f"   # {note}" if note else "")}


def _null_fallback(src : dict, tgt : dict) -> dict:
    """How the team treats a NULL source value for this target column (conventions: null_values, no_rows_dropped)."""
    if not src["nullable"] or tgt["nullable"]:
        return {}
    if tgt["default"]:
        return {"null_as": "ddl_default"}
    family = mo.pg_family(tgt["pg_type"])
    if family in ("int", "decimal"):
        return {"null_as": "zero"}
    if family == "bool":
        return {"null_as": False}
    return {}


def draft_column(book : Playbook, s : dict, t : dict) -> dict | None:
    """The best rule for source column `s` -> target column `t` (catalog entries), or None when the types cannot be loaded.
    Returns the column line plus `verdict`/`message` fields the page shows."""
    verdict, rule, message = mo.compatibility(s["type"], t["pg_type"])
    if verdict == "blocked":
        return None
    src, dst, tgt_type = s["name"], t["name"], t["pg_type"]
    s_fam, p_fam = mo.sql_family(s["type"]), mo.pg_family(tgt_type)
    nulls = _null_fallback(s, t)

    # 1. an id that the team always resolves through a lookup (MachineID -> machine_iot_id, Shift -> shift_id, ...)
    known = book.lookup_for(src)
    if known and dst.lower().endswith(("_iot_id", "shift_id")) and dst.lower() != _norm(src):
        table, match_col, ret, on_miss = known
        if ret.lower() in ("iot_id", "shift_id") and p_fam == "int":
            params = {"table": table, "match": {match_col: src}, "return": ret}
            if on_miss:
                params["on_miss"] = on_miss
            out = line(dst, src, "lookup", params, f"learned from the reviewed mappings: {src} is resolved through {table}")
            out.update(verdict="info", message=f"lookup in {table} on {match_col}", depends_on=table)
            return out

    # 2. flags: bit / int -> boolean
    if p_fam == "bool" and s_fam in ("bool", "int"):
        params = nulls or ({"null_as": False} if s["nullable"] else {})
        out = line(dst, src, "bool", params, "flag; NULL counts as false like the live procedures" if params else "")
        out.update(verdict="ok", message="0 = false, anything else = true")
        return out

    # 3. text that is a flag in disguise is a decision for a person: keep it a plain copy and say so
    # 4. a time value into a date column
    if tgt_type.lower() == "date" and s["type"].lower() not in ("date",):
        out = line(dst, src, "cast", {"to": "date", **nulls}, "time of day dropped")
        out.update(verdict="cast", message=f"{s['type_text']} to date: the time part is dropped")
        return out

    # 5. conversions: the target type is the `to` the team uses (float -> numeric(18,5), text -> integer, ...)
    if rule == "cast":
        params = {"to": tgt_type, **nulls}
        out = line(dst, src, "cast", params, message or "")
        out.update(verdict="cast", message=message or f"{s['type_text']} converted to {tgt_type}")
        return out

    # 6. plain copies; add the NULL habit where the target is NOT NULL
    if p_fam == "text" and not t["nullable"] and s["nullable"] and not t["default"]:
        out = line(dst, src, "coalesce", {"blank_as_null": True, "fallback": ""},
                   "NOT NULL target; NULL/blank becomes empty text (check the fallback the owner wants)")
        out.update(verdict="cast", message="the source can be NULL but the target is NOT NULL: fallback added")
        return out
    out = line(dst, src, rule or "copy", nulls, "NULL uses the column's default (convention)" if nulls.get("null_as") == "ddl_default"
               else ("NULL becomes 0 (NOT NULL target)" if nulls.get("null_as") == "zero" else ""))
    out.update(verdict=("cast" if (s["nullable"] and not t["nullable"] and not nulls and not t["default"]) else "ok"),
               message=message or "")
    if out["verdict"] == "cast" and not message:
        out["message"] = "the source can be NULL but the target is NOT NULL: such rows are listed as exceptions"
    return out


def draft_target_only(book : Playbook, t : dict, source_left : list[str] | None = None, paired : list[str] | None = None) -> dict | None:
    """A rule for a target column that no source column fills: from the team's habits for audit and bookkeeping columns."""
    name, low = t["name"], t["name"].lower()
    if t["generated"] or "nextval" in (t["default"] or "").lower():
        return line(name, None, "omit", None, "filled by the database (sequence / generated)")
    if low == "is_active":
        return line(name, None, "omit", None, "convention: every migrated row is active; the DDL default applies")
    if low == "updated_by":
        return line(name, None, "constant", {"value": "pct"}, "convention: updated_by is 'pct'")
    if low in ("created_at", "valid_from"):
        return line(name, None, "load_time", None, "convention: load time")
    if low.endswith("_iot_id") and low[:-7] in book.by_stem:
        for name_used in paired or []:                      # the id is already copied to its plain column (MachineID -> machine_id)
            known = book.lookup_for(name_used)
            table, match_col, ret, on_miss = book.by_stem[low[:-7]].most_common(1)[0][0]
            if known and known[0] == table:
                return line(name, name_used, "lookup", {"table": table, "match": {known[1]: name_used}, "return": ret,
                                                        **({"on_miss": known[3]} if known[3] else {})},
                            f"{name_used} is also resolved through {table}, as the reviewed mappings do")
    if t["default"]:
        return line(name, None, "omit", None, f"database default ({t['default']}) applies")
    return None                                              # no rule of the team fits: left out, the column stays unmapped


# What the starter draft does, for the help page. One row per habit: (what it does, when it applies, how the YAML line looks).
DRAFT_RULES = [
    ("Pair by name", "A source and a target column have the same name, ignoring case, spaces and underscores (MachineID = machine_id).",
     "{dst: machine_id, src: MachineID, rule: copy}"),
    ("Pair by a rename you use", "The reviewed mappings already map this source column to a differently named target column "
     "(for example UpdatedTS to updated_at) at least twice.", "{dst: updated_at, src: UpdatedTS, rule: copy}"),
    ("lookup", "The reviewed mappings resolve this source column through a master table (mc, comp, opn, opr, dcode, MachineID, Shift ...). "
     "The lookup is copied as you wrote it: table, match columns, on_miss, predefined codes. The tables go into depends_on.",
     "{dst: machine_iot_id, src: mc, rule: lookup, table: machine_information, match: {interface_id: mc}, on_miss: drop, return: iot_id}"),
    ("Code kept beside the iot id", "A lookup's target is X_iot_id and the target also has X_interface_id: the same source column is copied there as text.",
     "{dst: component_interface_id, src: comp, rule: copy}"),
    ("lookup that uses other lookups", "A lookup matches on '@column' (a column resolved earlier). It is written after the lookups it needs.",
     "{dst: operation_iot_id, src: opn, rule: lookup, ..., match: {machine_iot_id: \"@machine_iot_id\", ..., interface_id: opn}}"),
    ("copy", "The types fit as they are (text to text, int to integer, datetime to timestamp, int to bigint ...).", "{dst: id, src: id, rule: copy}"),
    ("cast", "The type has to be converted: float to numeric, int to smallint, text to number or date. `to` is the target's own type. "
     "Values that do not fit are listed in the exceptions report, never dropped.", "{dst: data_type, src: datatype, rule: cast, to: smallint}"),
    ("cast to date", "A datetime goes into a date column: the time of day is dropped.", "{dst: day, src: Dt, rule: cast, to: date}"),
    ("bool", "bit or int into boolean: 0 is false, anything else true. A NULL becomes false like the live procedures.",
     "{dst: flag, src: Flag, rule: bool, null_as: false}"),
    ("null_as", "The source can be NULL but the target is NOT NULL: zero for numbers, the column's default when it has one (ddl_default), "
     "false for flags.", "{dst: qty, src: Qty, rule: cast, to: integer, null_as: zero}"),
    ("coalesce", "Text that can be NULL goes into a NOT NULL text column: NULL or blank becomes the fallback (empty text; check what the owner wants).",
     "{dst: name, src: Name, rule: coalesce, blank_as_null: true, fallback: \"\"}"),
    ("omit", "The database fills the column: a sequence or generated column, is_active (every migrated row is active), or any column with a default.",
     "{dst: iot_id, rule: omit}"),
    ("constant", "updated_by gets the constant pct, the convention of the reviewed mappings.", "{dst: updated_by, rule: constant, value: pct}"),
    ("load_time", "created_at and valid_from get the time of the load.", "{dst: created_at, rule: load_time}"),
    ("Left unmapped", "No rule above fits. The draft does not guess: the column is listed under unmapped_source (source) or as a comment (target), "
     "and the migration skips it. Map it yourself if it matters.", "unmapped_source:\n  - SLNo"),
]


# ----------------------------------------------------------------------------- a column the developer edits on the page

UNMAPPED = "(unmapped)"
RULE_CHOICES = [UNMAPPED, "copy", "cast", "trim", "bool", "coalesce", "lookup", "constant", "load_time", "set_null", "omit"]
NEEDS_SOURCE = {"copy", "cast", "trim", "bool", "coalesce", "lookup"}
DETAILS_HELP = ("cast: the type (default: the target type) · coalesce: the fallback text · constant: the value · "
                "lookup: table.match_column, for example machine_information.interface_id")


def details_of(rule : str, params : dict) -> str:
    """The short text shown in the 'details' cell of the editor for a rule's parameters."""
    if rule == "cast":
        return str(params.get("to", ""))
    if rule == "coalesce":
        return str(params.get("fallback", ""))
    if rule == "constant":
        return str(params.get("value", ""))
    if rule == "lookup" and params.get("table"):
        match = params.get("match") or {}
        keys = [k for k, v in match.items() if not str(v).startswith("@")]
        return f"{params['table']}.{keys[-1]}" if keys else str(params["table"])
    return ""


def build_column(book : Playbook, s : dict | None, t : dict, rule : str, details : str = "") -> dict:
    """A column line from the developer's choice of source column, rule and details. Always returns
    {rule, params, text, depends_on, verdict, message}; `text` is None when nothing can be written yet."""
    dst, details = t["name"], (details or "").strip()
    src = s["name"] if s else None

    def result(rule_, params, note="", verdict="ok", message="", depends=""):
        out = line(dst, src if rule_ in NEEDS_SOURCE else None, rule_, params, note)
        out.update(verdict=verdict, message=message, depends_on=depends)
        return out

    def bad(message):
        return {"rule": rule, "params": {}, "text": None, "depends_on": "", "verdict": "bad", "message": message, "src": src, "dst": dst}

    if rule == UNMAPPED:
        return {"rule": UNMAPPED, "params": {}, "text": None, "depends_on": "", "verdict": "info",
                "message": "left unmapped: the migration skips it", "src": None, "dst": dst}
    if rule in NEEDS_SOURCE and s is None:
        return bad("pick a source column")
    family = mo.pg_family(t["pg_type"])
    if rule in ("copy", "trim"):
        verdict, suggested, msg = mo.compatibility(s["type"], t["pg_type"])
        if verdict == "blocked":
            return bad(msg or f"{s['type_text']} cannot be loaded into {t['pg_type']}")
        if verdict == "cast" and rule == "copy":
            return result("copy", {}, "", "cast", (msg or "converted on load") + "; values that do not fit are listed as exceptions")
        return result(rule, {}, "", "ok", msg or "")
    if rule == "cast":
        to = details or t["pg_type"]
        verdict, _, msg = mo.compatibility(s["type"], t["pg_type"])
        if verdict == "blocked":
            return bad(msg or f"{s['type_text']} cannot be loaded into {t['pg_type']}")
        return result("cast", {"to": to, **_null_fallback(s, t)}, "", "cast", msg or f"{s['type_text']} converted to {to}")
    if rule == "bool":
        if mo.sql_family(s["type"]) not in ("bool", "int"):
            return bad(f"{s['type_text']} is not a flag (bit or number)")
        return result("bool", {"null_as": False} if s["nullable"] else {}, "", "ok", "0 = false, anything else = true")
    if rule == "coalesce":
        return result("coalesce", {"blank_as_null": True, "fallback": details}, "", "cast", "NULL or blank becomes the fallback")
    if rule == "lookup":
        learned = dict(book.lookups_for(s["name"])).get(dst)
        if learned and not details:
            return result("lookup", learned, f"{s['name']} is resolved through {learned['table']}, written like the reviewed mappings",
                          "info", f"lookup in {learned['table']}", learned["table"])
        table, _, match_col = details.partition(".")
        if not table or not match_col:
            return bad("write the lookup as table.match_column in details, for example machine_information.interface_id")
        return result("lookup", {"table": table, "match": {match_col: s["name"]}, "return": "iot_id"}, "", "info",
                      f"lookup in {table} on {match_col}", table)
    if rule == "constant":
        value = details
        if family in ("int", "decimal"):
            try:
                value = int(details) if details.lstrip("-").isdigit() else float(details)
            except ValueError:
                return bad("this column is a number: write a number in details")
        elif family == "bool":
            value = details.lower() in ("true", "1", "yes")
        return result("constant", {"value": value}, "", "info", "the same value in every row")
    if rule in ("load_time", "set_null", "omit"):
        msg = {"load_time": "the time of the load", "set_null": "always NULL",
               "omit": "the database fills it (sequence, generated or default)"}[rule]
        if rule == "set_null" and not t["nullable"]:
            return bad("this column is NOT NULL")
        return result(rule, {}, "", "info", msg)
    return bad(f"unknown rule {rule}")


# ----------------------------------------------------------------------------- the simple column picker

RULE_WORDS = {"load_time": "the time of the load", "omit": "filled by the database", "constant": "a fixed value", "set_null": "always empty",
              "derived": "calculated from other columns", "shift_time": "calculated from the shift", "map": "translated values",
              "exists_in": "yes / no from another table", "max": "the latest value", "first_non_null": "the first value",
              "bool_from_text": "yes / no from text", "lookup": "looked up in a master table", "coalesce": "the value, or a fallback",
              "cast": "converted", "copy": "copied as it is", "trim": "copied without spaces", "bool": "yes / no"}


def auto_rule(book : Playbook, s : dict, t : dict, keep_rule : str | None = None, keep_details : str = "") -> tuple[str, str]:
    """The rule to use when a person picks source column `s` for target column `t`, without choosing a rule:
    keep the rule the row had when it still fits (a lookup stays a lookup), else the rule the team would write (copy / cast / bool / lookup)."""
    if keep_rule in ("lookup", "coalesce", "cast", "bool"):
        built = build_column(book, s, t, keep_rule, keep_details)
        if built["verdict"] != "bad":
            return keep_rule, keep_details
    out = draft_column(book, s, t)
    if out is not None:
        return out["rule"], details_of(out["rule"], out["params"])
    return (keep_rule if keep_rule in NEEDS_SOURCE else "copy"), keep_details
