"""The AI models the commands can use, and what each one costs.

Each version of the bot is built with a few. The bot finds the ones released later by itself (newmodels.py), and they join the built-in
ones here, each for the commands whose request it took. What the bot found is kept in its database, so a restart still has it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

EFFORTS = ("low", "medium", "high", "xhigh", "max")

Rates = tuple[float, float, float, float]  # dollars per million tokens: input, output, cache write, cache read


@dataclass(frozen=True)
class Price:
    """A model's list price. Where long prompts cost more, a round whose prompt passes long_after tokens bills at long_rates."""
    rates: Rates
    long_after: int = 0
    long_rates: Rates | None = None

    def cost(self, used: Any) -> float:
        """Dollars for one round's tokens. The prompt is every input token, cached or not."""
        prompt = used["input_tokens"] + used["cache_creation_input_tokens"] + used["cache_read_input_tokens"]
        price_in, price_out, price_write, price_read = self.long_rates if self.long_rates and prompt > self.long_after else self.rates
        return (used["input_tokens"] * price_in + used["output_tokens"] * price_out + used["cache_creation_input_tokens"] * price_write
                + used["cache_read_input_tokens"] * price_read) / 1_000_000


# The models this version was built with, in the order the settings page lists them. Every command runs on each of them.
BUILT_IN = {
    "claude-haiku-5-5": Price((0.10, 0.50, 0.125, 0.01), 100_000, (0.50, 2.50, 0.625, 0.05)),
    "claude-sonnet-5-6": Price((2.00, 10.00, 2.50, 0.10)),
    "claude-opus-5-6": Price((4.00, 20.00, 5.00, 0.20)),
    "claude-sonnet-5-5": Price((2.00, 10.00, 2.50, 0.10)),
    "claude-opus-5-5": Price((4.00, 20.00, 5.00, 0.20)),
    "claude-opus-5": Price((5.00, 25.00, 6.25, 0.50)),
}


@dataclass
class Found:
    """A model released after the ones this version was built with."""
    name: str  # as the service and its price page write it
    found_at: float
    price: Price | None = None
    priced_at: float = 0.0
    accepted: list[str] = field(default_factory=list)  # the commands whose request it took
    refused: dict[str, float] = field(default_factory=dict)  # the commands whose request it turned down, and when
    waiting: str = ""  # what it still needs: "limits", "price", "trial" or "refused", or nothing


class Catalog:
    def __init__(self) -> None:
        self.load(None)

    def load(self, saved: dict | None) -> None:
        """Start from what `saved` returned earlier, or from the built-in models alone. A model found earlier that this version has built in
        needs no entry of its own."""
        saved = saved or {}
        self.looked_at: float | None = saved.get("looked_at")
        self.since: float = saved.get("since", 0.0)  # when the newest built-in model came out
        self.listed: list[str] = list(saved.get("listed", []))  # every model the service runs, as of the last look
        self.undated: list[str] = list(saved.get("undated", []))  # models on the first list whose release date the service doesn't give
        self.found: dict[str, Found] = {}
        for model, row in saved.get("found", {}).items():
            if model not in BUILT_IN:
                price = row.get("price")
                self.found[model] = Found(**{**row, "price": price and Price(tuple(price["rates"]), price["long_after"], price["long_rates"] and tuple(price["long_rates"]))})

    def saved(self) -> dict:
        """What the bot has found so far, in a form that goes into the database as JSON."""
        return {"looked_at": self.looked_at, "since": self.since, "listed": self.listed, "undated": self.undated,
                "found": {model: asdict(found) for model, found in self.found.items()}}

    def known(self, command: str) -> list[str]:
        """Every model a command can be set to: the newest found first, then the built-in ones."""
        return [*(model for model, found in reversed(self.found.items()) if command in found.accepted), *BUILT_IN]

    def choices(self, command: str, current: str = "") -> list[str]:
        """The models to offer for a command: the ones the service still runs, and the one in use now even when it's retired."""
        return [model for model in self.known(command) if not self.listed or model in self.listed or model == current]

    def price(self, model: str) -> Price | None:
        found = self.found.get(model)
        return BUILT_IN.get(model) or (found.price if found is not None else None)

    def news(self) -> dict:
        """For the settings page: when the bot last looked for new models, and the ones it has found."""
        return {"looked_at": self.looked_at, "found": [{"model": model, "found_at": found.found_at, "commands": list(found.accepted), "waiting": found.waiting}
                                                       for model, found in reversed(self.found.items()) if model in self.listed]}


catalog = Catalog()


def token_cost(model: str, used: Any) -> float:
    """Dollars for one round's tokens at list prices. A model whose price the bot doesn't know counts as the dearest built-in one."""
    return (catalog.price(model) or max(BUILT_IN.values(), key=lambda price: price.rates)).cost(used)
