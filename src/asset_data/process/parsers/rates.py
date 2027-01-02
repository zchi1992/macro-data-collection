"""Resolve provider columns and convert raw rates before quality checks."""

from dataclasses import dataclass
from decimal import Decimal

from asset_data.metadata.references import ProviderSymbolConfig


@dataclass(frozen=True)
class RateFields:
    date: str
    value: str
    unit: str

    @classmethod
    def resolve(cls, mapping: ProviderSymbolConfig, *, date: str, value: str) -> "RateFields":
        transform = mapping.transform_json
        if "fields" not in transform:
            # Old pinned captures and SQL adapters use the original parser defaults.
            return cls(date, value, "percent")
        fields = transform["fields"]
        (measure,) = transform["units"]
        column = mapping.provider_symbol if "value_field" in transform else fields[measure]
        return cls(fields["observation_date"], column, transform["units"][measure])

    def parse(self, raw: object) -> Decimal:
        value = Decimal(str(raw))
        if self.unit == "percent":
            return value
        # Shift the decimal point exactly, without rounding to the active context.
        shift = {"basis_points": -2, "fraction": 2}[self.unit]
        sign, digits, exponent = value.as_tuple()
        if not isinstance(exponent, int):
            raise ValueError("Non-finite rate")
        return Decimal((sign, digits, exponent + shift))
