"""Lifecycle tests for the isolated aiogram 3 GUARD entry point."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiogram


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "GUARD aiogram 3 lifecycle is validated in the isolated aiogram 3 CI job",
)
class GuardBotV3LifecycleTests(unittest.TestCase):
    def setUp(self):
        from app import guard_bot_v3
        self.module = guard_bot_v3

    def test_dispatcher_registers_router_and_outer_allowlist_middleware(self):
        from app.group_access_v3 import AllowedGroupMiddleware

        dispatcher = self.module.build_guard_v3_dispatcher()
        self.assertEqual(len(dispatcher.sub_routers), 1)
        self.assertEqual(dispatcher.sub_routers[0].name, "mlbb_guard")
        self.assertIs(dispatcher.sub_routers[0].parent_router, dispatcher)
        middlewares = getattr(
            dispatcher.update.outer_middleware, "_middlewares", []
        )
        self.assertTrue(
            any(isinstance(item, AllowedGroupMiddleware) for item in middlewares)
        )

    def make_bot(self):
        return SimpleNamespace(
            delete_webhook=AsyncMock(),
            session=SimpleNamespace(close=AsyncMock()),
        )

    def test_run_clears_pending_updates_starts_with_exact_allowlist_and_closes(self):
        bot = self.make_bot()
        dispatcher = SimpleNamespace(start_polling=AsyncMock())
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})), patch.object(
            self.module, "initialize_database"
        ) as initialize, patch.object(
            self.module, "build_guard_v3_dispatcher", return_value=dispatcher
        ) as build:
            asyncio.run(self.module.run_guard_v3(bot=bot))
        initialize.assert_called_once_with()
        build.assert_called_once_with()
        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=True)
        dispatcher.start_polling.assert_awaited_once_with(
            bot,
            allowed_updates=["message", "my_chat_member"],
            close_bot_session=False,
        )
        bot.session.close.assert_awaited_once_with()

    def test_run_uses_injected_dispatcher_and_preserves_update_set(self):
        bot = self.make_bot()
        dispatcher = SimpleNamespace(start_polling=AsyncMock())
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})), patch.object(
            self.module, "initialize_database"
        ):
            asyncio.run(self.module.run_guard_v3(bot=bot, dispatcher=dispatcher))
        dispatcher.start_polling.assert_awaited_once_with(
            bot,
            allowed_updates=["message", "my_chat_member"],
            close_bot_session=False,
        )
        bot.session.close.assert_awaited_once_with()

    def test_session_closes_even_when_polling_fails(self):
        bot = self.make_bot()
        dispatcher = SimpleNamespace(
            start_polling=AsyncMock(side_effect=RuntimeError("polling failed"))
        )
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})), patch.object(
            self.module, "initialize_database"
        ):
            with self.assertRaisesRegex(RuntimeError, "polling failed"):
                asyncio.run(
                    self.module.run_guard_v3(bot=bot, dispatcher=dispatcher)
                )
        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=True)
        bot.session.close.assert_awaited_once_with()

    def test_missing_token_fails_before_database_or_polling(self):
        with patch.object(self.module, "GUARD_BOT_TOKEN", ""), patch.object(
            self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})
        ), patch.object(self.module, "initialize_database") as initialize:
            with self.assertRaisesRegex(RuntimeError, "GUARD_BOT_TOKEN"):
                asyncio.run(self.module.run_guard_v3())
        initialize.assert_not_called()

    def test_missing_allowlist_fails_closed(self):
        bot = self.make_bot()
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset()), patch.object(
            self.module, "initialize_database"
        ) as initialize:
            with self.assertRaisesRegex(RuntimeError, "ALLOWED_GROUP_IDS"):
                asyncio.run(self.module.run_guard_v3(bot=bot))
        initialize.assert_not_called()
        bot.delete_webhook.assert_not_awaited()

    def test_main_delegates_to_async_lifecycle(self):
        with patch.object(self.module.asyncio, "run") as run, patch.object(
            self.module, "run_guard_v3"
        ) as lifecycle:
            self.module.main()
        run.assert_called_once()
        lifecycle.assert_called_once_with()
        run.call_args.args[0].close()


if __name__ == "__main__":
    unittest.main()
