"""The bot finds AI models released after its version, prices them, tries them, and offers them on the Wiki answers page. Requests go
through the real SDK to a stand-in service, whose list of models and price page are in the shape the real ones had on Dec. 21, 2026."""
from __future__ import annotations

import asyncio
import json
import os
import time
import unittest
from unittest import mock

import httpx2

from captainguild.core.answers import engine, newmodels
from captainguild.core.answers.catalog import BUILT_IN, Catalog, Found, Price, catalog
from captainguild.core.outside import OutsideError
from captainguild.core.validate import ValidationError
from captainguild.modules import answers as pack
from tests.answer_fakes import RELEASED, ScriptedModel, listed, price_page, service_name
from tests.fake_outside import FakeOutside
from tests.test_answers import QUESTION, AnswersCase

NEW = "claude-sonnet-9-1"
OTHER = "claude-opus-9"
NEW_ROW = f"| {service_name(NEW)} | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.15 / MTok<sup>2</sup> | $12 / MTok |"
OTHER_ROW = f"| {service_name(OTHER)} | $6 / MTok | $7.50 / MTok | $12 / MTok | $0.30 / MTok | $30 / MTok |"
NEW_PRICE = Price((3.0, 12.0, 3.75, 0.15))
NAMES = {model: service_name(model) for model in BUILT_IN}
UNSUPPORTED = ScriptedModel.error(400, "invalid_request_error", "This model does not support user-configurable task budgets.")
GONE = ScriptedModel.error(404, "not_found_error", "The model has reached its end of life.")
NO_CREDIT = ScriptedModel.error(400, "invalid_request_error", "Your credit balance is too low to access the API.")
SLOW_DOWN = ScriptedModel.error(429, "rate_limit_error", "This request would exceed your rate limit.")


def command_of(request: dict) -> str:
    """The command whose request this is, by the tools it carries."""
    tools = {tool["name"] for tool in request["tools"]}
    return "ask" if "web_search" in tools else "make_model" if "render_model" in tools else "brainstorm" if "draw_sketch" in tools else "how_do_i"


class PricePageTest(unittest.IsolatedAsyncioTestCase):
    def price(self, name: str, *rows: str) -> Price | None:
        return newmodels.price_of(name, newmodels.price_rows(price_page(*rows)))

    def test_every_built_in_price_reads_as_the_bot_has_it(self):
        self.assertEqual({model: self.price(name) for model, name in NAMES.items()}, BUILT_IN)

    def test_a_price_comes_from_the_table_of_standard_prices(self):
        self.assertEqual(self.price(service_name(NEW), NEW_ROW), NEW_PRICE)
        batch_only = price_page().replace("| ----- | ----- | ----- |\n", f"| ----- | ----- | ----- |\n| {service_name(NEW)} | $1.50 / MTok | $6 / MTok |\n")
        self.assertIn(service_name(NEW), batch_only)
        self.assertIsNone(newmodels.price_of(service_name(NEW), newmodels.price_rows(batch_only)), "a batch price isn't what the bot pays")
        faster = "\n".join([price_page(NEW_ROW), "## Fast mode", "", "| Model | Input | 5m writes | 1h writes | Hits | Output |", "|---|---|---|---|---|---|",
                            NEW_ROW.replace("$3 /", "$6 /").replace("$12 /", "$24 /")])
        self.assertEqual(newmodels.price_of(service_name(NEW), newmodels.price_rows(faster)), NEW_PRICE, "nor is a dearer one from a table as wide")

    def test_the_columns_are_found_by_their_headings(self):
        page = "\n".join(["| Model | Output tokens | Base input tokens | Cache hits and refreshes | 5m cache writes |", "|---|---|---|---|---|",
                          "| Some Model 1 | $12 / MTok | $3 / MTok | $0.15 / MTok | $3.75 / MTok |"])
        self.assertEqual(newmodels.price_of("Some Model 1", newmodels.price_rows(page)), NEW_PRICE)

    def test_a_longer_version_number_is_another_model(self):
        self.assertIsNone(self.price(service_name("claude-sonnet-9"), NEW_ROW), "9.1 isn't 9")
        self.assertEqual(self.price(service_name("claude-opus-5")), BUILT_IN["claude-opus-5"], "5.5 and 5.6 are on the page too")

    def test_prices_by_prompt_size(self):
        name = service_name(NEW)
        rows = (f"| {name} (for prompts up to 200,000 tokens) | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.15 / MTok | $12 / MTok |",
                f"| {name} (for prompts over 200,000 tokens) | $6 / MTok | $7.50 / MTok | $12 / MTok | $0.30 / MTok | $24 / MTok |")
        self.assertEqual(self.price(name, *rows), Price((3.0, 12.0, 3.75, 0.15), 200_000, (6.0, 24.0, 7.5, 0.3)))

    def test_a_condition_the_bot_cant_price_by_takes_the_highest_of_each_price(self):
        name = service_name(NEW)
        for first, second in (("through August 31, 2027", "starting September 1, 2027"), ("([introductory](https://example.com/a))", "(from March)")):
            rows = (f"| {name} {first} | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.20 / MTok | $10 / MTok |",
                    f"| {name} {second} | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.15 / MTok | $15 / MTok |")
            self.assertEqual(self.price(name, *rows), Price((3.0, 15.0, 3.75, 0.2)), first)

    def test_a_price_that_isnt_a_number_is_no_price(self):
        for words in ("Contact sales", "$3", "$3 / image", ""):
            self.assertIsNone(self.price(service_name(NEW), NEW_ROW.replace("$3 / MTok", words)), words)

    async def test_a_page_that_disagrees_with_the_bots_prices_isnt_used(self):
        web = FakeOutside()
        web.answer(newmodels.PRICE_PAGE, price_page(NEW_ROW))
        self.assertEqual(newmodels.price_of(service_name(NEW), await newmodels.read_prices(web, NAMES)), NEW_PRICE)
        one_cut = price_page(NEW_ROW).replace("$25 / MTok", "$20 / MTok")
        web.answer(newmodels.PRICE_PAGE, one_cut)
        self.assertEqual(newmodels.price_of(service_name(NEW), await newmodels.read_prices(web, NAMES)), NEW_PRICE, "one model's price can change")
        swapped = price_page(NEW_ROW).replace("5m cache writes | 1h cache writes", "1h cache writes | 5m cache writes")
        for page in (swapped, "", "<html>Moved</html>", price_page(NEW_ROW).replace("Base input tokens", "Input")):
            web.answer(newmodels.PRICE_PAGE, page)
            with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
                self.assertEqual(await newmodels.read_prices(web, NAMES), [], page[:20])
        for answer, status in ((price_page(NEW_ROW), 503), (OutsideError("The service took too long to answer."), 200)):
            web.answer(newmodels.PRICE_PAGE, answer, status=status)
            with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
                self.assertEqual(await newmodels.read_prices(web, NAMES), [])

    async def test_the_page_is_asked_for_on_its_own_host_only(self):
        web = FakeOutside()
        web.answer(newmodels.PRICE_PAGE, price_page())
        await newmodels.read_prices(web, NAMES)
        self.assertEqual(web.calls[0]["hosts"], frozenset({"platform.claude.com"}))


class NewModelsTest(AnswersCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.addCleanup(catalog.load, None)
        self.turned_down: dict[tuple[str, str], object] = {}  # (model, command) -> the service's reply to its requests
        self.model.decide = lambda request: self.turned_down.get((request["model"], command_of(request))) or self.model.text("OK", stop_reason="max_tokens")
        self.web.answer(newmodels.PRICE_PAGE, price_page(NEW_ROW, OTHER_ROW))

    def release(self, *models: str, when: str = "2027-01-14T18:00:00Z", **changes) -> None:
        self.model.models = [*(listed(model, when, **changes) for model in models), *self.model.models]

    def retired(self, *models: str) -> list[dict]:
        """The service's list once these are retired. It keeps them, marked."""
        return [{**row, "lifecycle": "retired"} if row["id"] in models else row for row in self.model.models]

    async def look(self, *, hours: float = 0) -> list[tuple[str, str]]:
        """The bot's hourly look, this many hours from now. Returns the trials it sent, as (model, command)."""
        self.model.requests.clear()
        now = time.time() + hours * 3600
        with mock.patch.object(pack.time, "time", lambda: now):
            await self.answers.look_for_models()
        return [(request["model"], command_of(request)) for request in self.model.requests]

    async def restart(self) -> None:
        """What the bot knows after a start: the built-in models, and what its database has."""
        catalog.load(None)
        await self.answers._load_catalog()
        await self.drain()

    def offered(self, model: str = NEW) -> list[str]:
        return [command for command in pack.COMMANDS if model in catalog.choices(command)]

    async def test_a_new_model_joins_every_list_and_a_command_can_move_to_it(self):
        self.release(NEW)
        with self.assertRaises(ValidationError):
            await self.configure(models={"how_do_i": NEW})
        self.assertEqual(await self.look(), [(NEW, command) for command in pack.COMMANDS])
        self.assertEqual({command: catalog.choices(command) for command in pack.COMMANDS}, {command: [NEW, *BUILT_IN] for command in pack.COMMANDS})
        self.assertEqual(self.settings()["models"], pack.SCHEMA.defaults()["models"], "no command moves by itself")
        await self.configure(models={"how_do_i": NEW})
        self.model.decide = None
        self.answered("Unscrew it. [S2]")
        await self.slash("how_do_i", question=QUESTION)
        self.assertEqual(self.model.requests[-1]["model"], NEW)
        [row] = await self.costs()
        self.assertEqual((row["model"], row["status"]), (NEW, "ok"))
        self.assertAlmostEqual(row["cost"], (2000 * 3 + 200 * 12) / 1_000_000, msg="priced from the price page")
        self.assert_no_errors()

    async def test_a_trial_is_the_commands_own_request_cut_short(self):
        self.release(NEW)
        await self.look()
        trials = {command_of(request): request for request in self.model.requests}
        headers = {command_of(request): sent for request, sent in zip(self.model.requests, self.model.headers[-len(self.model.requests):])}
        self.model.decide = None
        await self.configure(models={command: NEW for command in pack.COMMANDS})
        with mock.patch.object(pack.modelmaker, "available", lambda: True):
            for command, option in (("how_do_i", "question"), ("brainstorm", "idea"), ("ask", "question"), ("make_model", "description")):
                self.answers._bursts.clear()
                self.model.reply(self.model.text("Here you go."))
                await self.slash(command, **{option: QUESTION})
                real, trial = self.model.requests[-1], trials[command]
                self.assertEqual(command_of(real), command)
                differ = {key for key in real.keys() | trial.keys() if real.get(key) != trial.get(key)}
                self.assertEqual(differ - {"tools"}, {"max_tokens", "system", "messages"}, command)
                self.assertEqual((trial["max_tokens"], real["max_tokens"]), (8, 64000), command)
                # The tools name the server's own wiki, and are the same otherwise.
                self.assertEqual([(tool["name"], tool.get("type"), tool.get("strict"), tool.get("input_schema", {}).keys(), tool.keys()) for tool in trial["tools"]],
                                 [(tool["name"], tool.get("type"), tool.get("strict"), tool.get("input_schema", {}).keys(), tool.keys()) for tool in real["tools"]], command)
                self.assertEqual(headers[command].get("anthropic-beta"), self.model.headers[-1].get("anthropic-beta"), command)
        self.assertEqual(headers["how_do_i"]["anthropic-beta"], "task-budgets-2026-03-13")

    async def test_what_the_trials_cost_is_logged_and_no_server_pays(self):
        self.release(NEW)
        await self.look()
        self.assertEqual((await self.answers.spend(self.guild_id))["month"], {"cost": 0, "requests": 0, "by_command": []})
        rows = await self.db.all("SELECT * FROM answer_costs WHERE guild_id = 0")
        self.assertEqual([(row["command"], row["model"], row["user_id"]) for row in rows], [("model_trial", NEW, None)] * 4)
        self.assertAlmostEqual(sum(row["cost"] for row in rows), 4 * (1000 * 3 + 100 * 12) / 1_000_000)

    async def test_models_that_were_out_before_this_version_stay_out(self):
        newest = max(RELEASED.values())
        self.release("claude-fable-8", when="2026-11-09T18:30:00Z")
        self.release("claude-haiku-9", when=newest.replace("T00", "T17"))
        self.release("claude-haiku-9-1", when="2027-01-14T18:00:00Z", lifecycle="deprecated")
        await self.look()
        self.assertEqual(list(catalog.found), ["claude-haiku-9"], "one released the same day as the newest built-in model is new")

    async def test_the_cutoff_goes_by_the_day(self):
        self.model.models = [listed("claude-haiku-9", "2026-12-21T00:00:00Z"), *(row | ({"created_at": "2026-12-21T18:00:00Z"} if row["created_at"] == max(RELEASED.values()) else {}) for row in self.model.models)]
        await self.look()
        self.assertEqual(list(catalog.found), ["claude-haiku-9"])

    async def test_the_cutoff_stays_when_the_newest_built_in_model_leaves_the_list(self):
        await self.look()
        self.release("claude-fable-8", when="2026-11-09T18:30:00Z")
        self.model.models = [row for row in self.model.models if row["created_at"] != max(RELEASED.values())]
        await self.restart()
        self.assertEqual((await self.look(), catalog.found), ([], {}))

    async def test_a_model_with_no_release_date_is_new_when_the_first_list_didnt_have_it(self):
        self.release("claude-fable-8", when="1970-01-01T00:00:00Z")
        self.assertEqual((await self.look(), catalog.found), ([], {}))
        self.release(OTHER, when="1970-01-01T00:00:00Z")
        await self.restart()
        self.assertEqual(await self.look(), [(OTHER, command) for command in pack.COMMANDS])
        self.assertEqual(self.offered(OTHER), list(pack.COMMANDS))
        self.assertEqual(self.offered("claude-fable-8"), [])

    async def test_a_model_waits_for_its_price(self):
        self.web.answer(newmodels.PRICE_PAGE, price_page())
        self.release(NEW)
        self.assertEqual(await self.look(), [], "nothing is spent on a model the bot can't price")
        self.assertEqual((self.offered(), catalog.found[NEW].waiting), ([], "price"))
        self.web.answer(newmodels.PRICE_PAGE, price_page(NEW_ROW))
        self.assertEqual(len(await self.look(hours=1)), 4)
        self.assertEqual((self.offered(), catalog.found[NEW].waiting), (list(pack.COMMANDS), ""))

    async def test_a_model_has_to_take_every_effort_and_a_full_reply(self):
        self.release(NEW, efforts=("low", "medium", "high"))
        self.release(OTHER, max_tokens=32_000)
        self.release("claude-haiku-9", capabilities=None)
        self.release("claude-haiku-9-1", max_tokens=None)
        self.assertEqual(await self.look(), [])
        self.assertEqual({found.waiting for found in catalog.found.values()}, {"limits"})
        self.assertEqual(len(catalog.found), 4)

    async def test_a_command_the_model_turns_down_isnt_offered_it(self):
        self.release(NEW)
        self.turned_down[(NEW, "ask")] = UNSUPPORTED
        tried = await self.look()
        self.assertIn(("claude-haiku-5-5", "ask"), tried, "the same request goes to a model that takes it, to show what was turned down")
        self.assertEqual(self.offered(), ["how_do_i", "brainstorm", "make_model"])
        with self.assertRaises(ValidationError):
            await self.configure(models={"ask": NEW})
        self.assertEqual(await self.look(hours=5), [], "the answer stands for a day")
        del self.turned_down[(NEW, "ask")]
        self.assertEqual(await self.look(hours=25), [(NEW, "ask")])
        self.assertEqual(self.offered(), list(pack.COMMANDS))
        self.assertEqual(await self.look(hours=60), [], "a model every command can use isn't tried again")

    async def test_a_model_no_command_can_use_isnt_offered(self):
        self.release(NEW)
        missing = self.model.error(404, "not_found_error", f"model: {NEW}")
        forbidden = self.model.error(403, "permission_error", "Your organization can't use this model.")
        self.turned_down.update({(NEW, command): reply for command, reply in zip(pack.COMMANDS, (missing, forbidden, UNSUPPORTED, UNSUPPORTED))})
        await self.look()
        self.assertEqual((self.offered(), catalog.found[NEW].waiting), ([], "refused"))

    async def test_an_account_out_of_credit_says_nothing_about_the_model(self):
        self.release(NEW)
        self.turned_down = {(model, command): NO_CREDIT for model in (NEW, "claude-haiku-5-5") for command in pack.COMMANDS}
        with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
            await self.look()
        self.assertEqual((self.offered(), catalog.found[NEW].refused, catalog.found[NEW].waiting), ([], {}, "trial"))
        self.turned_down.clear()
        await self.look(hours=1)
        self.assertEqual(self.offered(), list(pack.COMMANDS), "the next look settles it")

    async def test_a_refusal_is_compared_with_a_built_in_model_the_service_still_runs(self):
        self.release(NEW)
        self.turned_down = {(NEW, "ask"): UNSUPPORTED, **{("claude-haiku-5-5", command): GONE for command in pack.COMMANDS}}
        self.model.models = self.retired("claude-haiku-5-5")
        await self.look()
        self.assertEqual((self.offered(), catalog.found[NEW].waiting), (["how_do_i", "brainstorm", "make_model"], ""))
        catalog.load(None)
        self.model.models = self.retired(*BUILT_IN)
        with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
            await self.look()
        self.assertEqual((self.offered(), catalog.found[NEW].waiting), (["how_do_i", "brainstorm", "make_model"], "trial"), "nothing to compare with, so no verdict")

    async def test_a_retired_model_isnt_tried(self):
        self.web.answer(newmodels.PRICE_PAGE, price_page())
        self.release(NEW)
        await self.look()
        self.assertEqual(catalog.found[NEW].waiting, "price")
        self.web.answer(newmodels.PRICE_PAGE, price_page(NEW_ROW))
        self.model.models = self.retired(NEW)
        self.assertEqual((await self.look(hours=1), self.offered()), ([], []))

    async def test_a_look_cut_short_goes_on_from_there(self):
        self.release(NEW)
        for trouble in (SLOW_DOWN, self.model.error(529, "overloaded_error", "Overloaded"), httpx2.ConnectError("no route")):
            catalog.load(None)
            self.turned_down[(NEW, "ask")] = trouble
            with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
                await self.look()
            self.assertEqual((self.offered(), catalog.found[NEW].waiting), (["how_do_i", "brainstorm"], "trial"))
            self.turned_down.clear()
            await self.restart()
            self.assertEqual(await self.look(hours=1), [(NEW, "ask"), (NEW, "make_model")], "no trial is paid for twice")
            self.assertEqual(self.offered(), list(pack.COMMANDS))

    async def test_a_stop_partway_keeps_the_trials_already_paid_for(self):
        """An update stops the bot whenever it comes, between two trials too."""
        self.release(NEW)
        answers = self.model.decide

        def stopped(request: dict) -> object:
            if command_of(request) == "ask":
                raise asyncio.CancelledError
            return answers(request)

        self.model.decide = stopped
        with self.assertRaises(asyncio.CancelledError):
            await self.look()
        self.model.decide = answers
        await self.restart()
        self.assertEqual(await self.look(hours=1), [(NEW, "ask"), (NEW, "make_model")])

    async def test_trouble_with_one_model_doesnt_hold_up_another(self):
        self.release(NEW, OTHER)
        self.turned_down = {(NEW, command): SLOW_DOWN for command in pack.COMMANDS}
        with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
            await self.look()
        self.assertEqual((self.offered(NEW), self.offered(OTHER)), ([], list(pack.COMMANDS)))

    async def test_a_restart_keeps_what_was_found(self):
        self.release(NEW)
        await self.look()
        used = {"input_tokens": 1_000_000, "output_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
        await self.restart()
        self.assertEqual(self.offered(), list(pack.COMMANDS))
        self.assertEqual(engine.token_cost(NEW, used), 3.0)
        self.assertEqual(await self.look(hours=1), [])

    async def test_a_saved_list_the_bot_cant_read_is_started_over(self):
        for broken in ("not json", '["x"]', '{"found": {"x": {"surprise": 1}}}'):
            await self.db.run("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (pack.CATALOG_KEY, broken))
            with self.assertLogs("captainguild.modules.answers", level="WARNING"):
                await self.restart()
            self.assertEqual((catalog.found, len(catalog.listed)), ({}, len(BUILT_IN)), "and the first look runs at once")

    async def test_a_model_the_service_retired_leaves_the_lists_except_where_its_used(self):
        self.release(NEW)
        await self.look()
        await self.configure(models={"ask": NEW, "brainstorm": "claude-opus-5"})
        before = self.model.models
        for after in (self.retired(NEW, "claude-opus-5"), [row for row in before if row["id"] not in (NEW, "claude-opus-5")]):  # marked, and gone
            self.model.models = before
            await self.look(hours=1)
            self.assertEqual(self.offered(), list(pack.COMMANDS))
            self.model.models = after
            await self.look(hours=2)
            self.assertEqual(self.offered(), [])
            self.assertEqual([command for command in pack.COMMANDS if "claude-opus-5" in catalog.choices(command)], [])
            status = await self.answers._status(mock.Mock(guild_id=self.guild_id, is_admin=True))
            self.assertIn(NEW, status["model_choices"]["ask"], "the page still shows what the command is set to")
            self.assertIn("claude-opus-5", status["model_choices"]["brainstorm"])
            self.assertNotIn(NEW, status["model_choices"]["brainstorm"])
            self.assertEqual(status["new_models"]["found"], [])
        await self.configure(models={"ask": NEW, "brainstorm": "claude-opus-5", "how_do_i": "claude-sonnet-5-6"})  # the page sends all four
        self.assertEqual(self.settings()["models"]["how_do_i"], "claude-sonnet-5-6")

    async def test_a_found_models_price_is_read_again_each_day(self):
        self.release(NEW)
        await self.look()
        self.web.answer(newmodels.PRICE_PAGE, price_page(NEW_ROW.replace("$12 / MTok", "$15 / MTok")))
        await self.look(hours=5)
        self.assertEqual(catalog.price(NEW), NEW_PRICE)
        self.assertEqual(await self.look(hours=25), [])
        self.assertEqual(catalog.price(NEW), Price((3.0, 15.0, 3.75, 0.15)))
        self.web.answer(newmodels.PRICE_PAGE, "", status=503)
        with self.assertLogs("captainguild.core.answers.newmodels", level="WARNING"):
            await self.look(hours=50)
        self.assertEqual(catalog.price(NEW), Price((3.0, 15.0, 3.75, 0.15)), "a page that can't be read changes nothing")
        self.assertEqual(self.offered(), list(pack.COMMANDS))

    async def test_nothing_new_costs_one_free_request(self):
        await self.look()
        self.assertEqual((self.model.looks, self.model.requests, self.web.called(newmodels.PRICE_PAGE)), (1, [], []))

    async def test_a_list_that_doesnt_come_changes_nothing(self):
        self.release(NEW)
        await self.look()
        good = self.model.models
        for trouble in (self.model.error(401, "authentication_error", "invalid x-api-key"), self.model.error(500, "api_error", "oops"), []):
            self.model.models = trouble
            with self.assertLogs(level="WARNING"):
                self.assertEqual(await self.look(hours=1), [])
            self.assertEqual(self.offered(), list(pack.COMMANDS))
        self.model.models = good
        self.assertEqual(await self.look(hours=2), [])

    async def test_the_look_needs_a_key_and_a_server_that_uses_the_pack(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            await self.look()
        await self.configure(enabled=False)
        await self.look()
        self.assertEqual(self.model.looks, 0)
        await self.configure(enabled=True)
        await self.look()
        self.assertEqual(self.model.looks, 1)

    async def test_the_hourly_timer_looks_and_so_does_a_first_start(self):
        self.release(NEW)
        await self.answers._refresh_due({}, {})
        await self.drain()
        self.assertEqual((self.model.looks, self.offered()), (1, list(pack.COMMANDS)))
        await self.restart()
        self.assertEqual(self.model.looks, 1, "a later start waits for the timer")
        await self.db.run("DELETE FROM kv WHERE key = ?", (pack.CATALOG_KEY,))
        await self.restart()
        self.assertEqual((self.model.looks, self.offered()), (2, list(pack.COMMANDS)))

    async def test_a_look_still_running_isnt_started_again(self):
        started, finish = [], asyncio.Event()

        async def slow(*args, **kwargs) -> None:
            started.append(time.time())
            await finish.wait()

        with mock.patch.object(newmodels, "look", slow):
            for _ in range(2):
                await self.answers._refresh_due({}, {})
                await asyncio.sleep(0)
            self.assertEqual(len(started), 1)
            finish.set()
            await self.drain()
            await self.answers._refresh_due({}, {})
            await self.drain()
        self.assertEqual(len(started), 2, "the next hour's look runs")

    async def test_the_page_hears_what_was_found_and_what_waits(self):
        self.web.answer(newmodels.PRICE_PAGE, price_page(NEW_ROW))
        self.release(NEW, OTHER)
        self.turned_down[(NEW, "ask")] = UNSUPPORTED
        before = time.time()
        await self.look()
        news = (await self.answers._status(mock.Mock(guild_id=self.guild_id, is_admin=True)))["new_models"]
        json.dumps(news)
        self.assertGreaterEqual(news["looked_at"], before)
        self.assertEqual({row["model"]: (row["commands"], row["waiting"]) for row in news["found"]},
                         {NEW: (["how_do_i", "brainstorm", "make_model"], ""), OTHER: ([], "price")})


class CatalogTest(unittest.TestCase):
    def test_a_version_built_with_a_found_model_uses_its_own_entry(self):
        older = Catalog()
        older.found = {"claude-opus-5-6": Found("x", 1.0, Price((9.0, 9.0, 9.0, 9.0)), 1.0, ["ask"]), NEW: Found("y", 1.0, NEW_PRICE, 1.0, ["ask"])}
        newer = Catalog()
        newer.load(json.loads(json.dumps(older.saved())))
        self.assertEqual(list(newer.found), [NEW])
        self.assertEqual(newer.choices("ask"), [NEW, *BUILT_IN])
        self.assertEqual(newer.price("claude-opus-5-6"), BUILT_IN["claude-opus-5-6"])

    def test_the_newest_find_comes_first(self):
        found = Catalog()
        found.found = {model: Found(model, 1.0, NEW_PRICE, 1.0, ["ask"]) for model in (NEW, OTHER)}
        self.assertEqual(found.choices("ask")[:3], [OTHER, NEW, "claude-haiku-5-5"])


if __name__ == "__main__":
    unittest.main()
