"""Column rules: each one builds a Polars expression from a ColumnRule (copy, cast, coalesce, bool, constant, ...), plus the
when / null_as wrappers. RULE_BUILDERS maps a rule name to its builder. Lookups are joins, see transform_lookups / transform.py."""
import polars as pl

from pipeline.mapping_config import ColumnRule
from pipeline.target_schema import polars_dtype, DEFAULT_LITERAL, DEFAULT_NOW
from pipeline.shifts import _rule_shift_time
from pipeline.transform_types import TransformContext


# ----------------------------------------------------------------------------- rules
# Each rule builds a Polars expression from a ColumnRule. 'schema' holds the SOURCE dtypes.

def _rule_copy(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.col(col.src)


def _rule_cast(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    target = polars_dtype(col.params["to"])
    expr = pl.col(col.src)
    src_dtype = schema[col.src]

    # A float must go through its decimal text: casting the binary float directly can fail,
    # and the text ('0.1') is the value people see, not 0.1000000000000000055.
    if isinstance(target, pl.Decimal) and src_dtype in (pl.Float32, pl.Float64):
        expr = expr.cast(pl.String)

    if target == pl.Date and isinstance(src_dtype, pl.Datetime):
        return expr.dt.date()

    # strict=False turns a value that does not fit into NULL; the caller reports those rows.
    return expr.cast(target, strict=False)


def _rule_trim(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.col(col.src).str.strip_chars()


def _rule_coalesce(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    first = pl.col(col.src)
    if col.params.get("blank_as_null"):            # '' and spaces count as missing, like the live NULLIF(x, '')
        text = first.cast(pl.String).str.strip_chars()
        first = pl.when(text == "").then(None).otherwise(first)
    parts = [first]
    if "fallback_col" in col.params:
        parts.append(pl.col(col.params["fallback_col"]))
    if "fallback" in col.params:
        fallback = col.params["fallback"]
        parts.append(pl.lit(ctx.load_time) if fallback == "load_time" else pl.lit(fallback))
    return pl.coalesce(parts)


def _rule_bool(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.col(col.src).cast(pl.Boolean)        # 0 = false, non-zero = true, NULL stays NULL


def _rule_bool_from_text(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    text = pl.col(col.src).cast(pl.String).str.strip_chars()
    true_values = [str(v) for v in col.params["true_values"]]
    false_values = [str(v) for v in col.params["false_values"]]
    return (pl.when(text.is_in(true_values)).then(pl.lit(True))
              .when(text.is_in(false_values)).then(pl.lit(False))
              .otherwise(pl.lit(None, dtype=pl.Boolean)))


def _rule_constant(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.lit(col.params["value"])


def _rule_map(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    values = col.params["values"]
    text = pl.col(col.src).cast(pl.String)
    otherwise = pl.lit(col.params.get("else"))

    chain = None
    for source_value, mapped in values.items():
        condition = text == str(source_value)
        chain = pl.when(condition).then(pl.lit(mapped)) if chain is None else chain.when(condition).then(pl.lit(mapped))

    return otherwise if chain is None else chain.otherwise(otherwise)


def _rule_regex_replace(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    """Replace every match of 'pattern' with 'replace' (groups are ${1}, ${2}), then optionally lower / upper case.
    Example: pattern '([a-z])([A-Z])', replace '${1}_${2}', case lower: 'WeeklyOff' -> 'weekly_off'. A NULL stays NULL."""
    expr = pl.col(col.src).cast(pl.String).str.replace_all(col.params["pattern"], col.params["replace"])
    case = col.params.get("case")
    if case == "lower":
        return expr.str.to_lowercase()
    if case == "upper":
        return expr.str.to_uppercase()
    if case is not None:
        raise ValueError(f"Rule 'regex_replace': case must be 'lower' or 'upper', got '{case}'.")
    return expr


def _rule_load_time(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.lit(ctx.load_time)


def _rule_set_null(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    return pl.lit(None)


def _rule_exists_in(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    ref_name = col.params["table"]
    if ref_name not in ctx.references:
        raise ValueError(f"Rule 'exists_in' needs the reference table '{ref_name}' in the context.")
    names = (ctx.references[ref_name][col.params["column"]]
             .drop_nulls().cast(pl.String).str.to_lowercase().to_list())
    return pl.col(col.src).cast(pl.String).str.to_lowercase().is_in(names).fill_null(False)


def _rule_aggregated(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    # first_non_null and max are computed in _group_table; here the column is already aggregated.
    return pl.col(col.src)



def _rule_derived(col : ColumnRule, ctx : TransformContext, schema : dict) -> pl.Expr:
    name = col.params["name"]
    if name not in schema:
        raise ValueError(f"Derived rule '{name}' needs a column called '{name}' from the extract step.")
    return pl.col(name)


RULE_BUILDERS = {
    "copy": _rule_copy,
    "cast": _rule_cast,
    "trim": _rule_trim,
    "coalesce": _rule_coalesce,
    "bool": _rule_bool,
    "bool_from_text": _rule_bool_from_text,
    "constant": _rule_constant,
    "map": _rule_map,
    "regex_replace": _rule_regex_replace,
    "load_time": _rule_load_time,
    "set_null": _rule_set_null,
    "exists_in": _rule_exists_in,
    "first_non_null": _rule_aggregated,
    "max": _rule_aggregated,
    "derived": _rule_derived,
    "shift_time": _rule_shift_time,
    # "lookup" is a join (see _apply_lookup) and "omit" writes nothing
}


def _apply_when(expr : pl.Expr , col : ColumnRule) -> pl.Expr:
    """when: {column: X, in: [..]} -> the rule applies only on those rows, NULL elsewhere.
    when: {column: X, not_in: [..]} -> the rule applies on every other row, a NULL in X included."""
    when = col.params.get("when")
    if not when:
        return expr
    if "not_in" in when:
        listed = pl.col(when["column"]).is_in(when["not_in"]).fill_null(False)
        return pl.when(~listed).then(expr).otherwise(None)
    return pl.when(pl.col(when["column"]).is_in(when["in"])).then(expr).otherwise(None)


def _apply_null_as(expr : pl.Expr , col : ColumnRule , ctx : TransformContext) -> pl.Expr:
    """null_as: zero -> a NULL becomes 0 (the live aggregation fills these columns with COALESCE(..., 0)).
    null_as: ddl_default -> a NULL becomes the column's default in the target database."""
    if col.params.get("null_as") == "zero":
        return expr.fill_null(0)
    if col.params.get("null_as") is False:                  # YAML  null_as: false  -> a NULL flag is false
        return expr.fill_null(False)
    if col.params.get("null_as") != "ddl_default":
        return expr

    target_col = ctx.target_schema.get(col.dst)
    if target_col is None:
        return expr
    if target_col.default_kind == DEFAULT_LITERAL:
        return expr.fill_null(pl.lit(target_col.default_value))
    if target_col.default_kind == DEFAULT_NOW:
        return expr.fill_null(pl.lit(ctx.load_time))
    return expr            # no usable default: the NULL stays

