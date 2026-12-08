"""The two small objects every transform step shares: the context a batch is built in and the result it returns."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import polars as pl

from pipeline.target_schema import TargetColumn

T = "__t__"
MISS_SUFFIX = "__miss"        # temporary flag column of a lookup with on_miss: drop


@dataclass
class TransformContext:
    load_time : datetime                              # one timestamp for the whole run
    target_schema : dict[str, TargetColumn]           # from target_schema.read_target_schema
    lookups : Any = None                              # a LookupCache (anything with .get(LookupUse))
    references : dict[str, pl.DataFrame] = field(default_factory=dict)   # for example PredefinedDownCodeInfo
    lookup_misses : dict[str, int] = field(default_factory=dict)         # "table.column" -> rows with no match
    unique_keys : list[list[str]] = field(default_factory=list)          # unique keys read from the target table
    default_filled : frozenset = frozenset()          # columns left out of the mapping (the source lacks them): the target
                                                      # fills the same constant default in every row, so they cannot tell rows apart


@dataclass
class TransformResult:
    rows : pl.DataFrame            # rows that can be loaded, columns in target order
    exceptions : pl.DataFrame      # rows that cannot be loaded: reason, column, key (natural key only)
    split_extra : int = 0          # rows added by target.split_by_shift (a batch cut into several parts)

