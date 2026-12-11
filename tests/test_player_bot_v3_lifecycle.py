"""Lifecycle tests for the isolated aiogram 3 PLAYER entry point."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiogram


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "PLAYER aiogram 3 lifecycle is validated in the isolated aiogram 3 CI job",
)
class PlayerBotV3LifecycleTests(unittest.TestCase):
    def setUp(self):
        from app import player_bot_v3
        self.module = player_bot_v3

    def test_dispatcher_registers_router_and_outer_allowlist_middleware(self):
        from app.group_access_v3 import AllowedGroupMiddleware

        dispatcher = self.module.build_player_v3_dispatcher()
        self.assertEqual(len(dispatcher.sub_routers), 1)
        self.assertEqual(dispatcher.sub_routers[0].name, "mlbb_player")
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

    def test_run_starts_with_exact_update_allowlist_and_closes_session(self):
        bot = self.make_bot()
        dispatcher = SimpleNamespace(start_polling=AsyncMock())
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})), patch.object(
            self.module, "initialize_database"
        ) as initialize, patch.object(
            self.module, "build_player_v3_dispatcher", return_value=dispatcher
        ) as build:
            asyncio.run(self.module.run_player_v3(bot=bot))
        initialize.assert_called_once_with()
        build.assert_called_once_with()
        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=True)
        dispatcher.start_polling.assert_awaited_once_with(
            bot, allowed_updates=["message"], close_bot_session=False
        )
        bot.session.close.assert_awaited_once_with()

    def test_injected_dispatcher_is_used(self):
        bot = self.make_bot()
        dispatcher = SimpleNamespace(start_polling=AsyncMock())
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})), patch.object(
            self.module, "initialize_database"
        ), patch.object(self.module, "build_player_v3_dispatcher") as build:
            asyncio.run(self.module.run_player_v3(bot=bot, dispatcher=dispatcher))
        build.assert_not_called()
        dispatcher.start_polling.assert_awaited_once_with(
            bot, allowed_updates=["message"], close_bot_session=False
        )
        bot.session.close.assert_awaited_once_with()

    def test_session_closes_when_polling_raises(self):
        bot = self.make_bot()
        dispatcher = SimpleNamespace(
            start_polling=AsyncMock(side_effect=RuntimeError("polling failed"))
        )
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})), patch.object(
            self.module, "initialize_database"
        ):
            with self.assertRaisesRegex(RuntimeError, "polling failed"):
                asyncio.run(
                    self.module.run_player_v3(bot=bot, dispatcher=dispatcher)
                )
        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=True)
        bot.session.close.assert_awaited_once_with()

    def test_missing_token_fails_before_database_or_polling(self):
        with patch.object(self.module, "PLAYER_BOT_TOKEN", ""), patch.object(
            self.module, "ALLOWED_GROUP_IDS", frozenset({-100123})
        ), patch.object(self.module, "initialize_database") as initialize:
            with self.assertRaisesRegex(RuntimeError, "PLAYER_BOT_TOKEN"):
                asyncio.run(self.module.run_player_v3())
        initialize.assert_not_called()

    def test_missing_allowlist_fails_closed(self):
        bot = self.make_bot()
        with patch.object(self.module, "ALLOWED_GROUP_IDS", frozenset()), patch.object(
            self.module, "initialize_database"
        ) as initialize:
            with self.assertRaisesRegex(RuntimeError, "ALLOWED_GROUP_IDS"):
                asyncio.run(self.module.run_player_v3(bot=bot))
        initialize.assert_not_called()
        bot.delete_webhook.assert_not_awaited()

    def test_main_delegates_to_async_lifecycle(self):
        with patch.object(self.module.asyncio, "run") as run, patch.object(
            self.module, "run_player_v3"
        ) as lifecycle:
            self.module.main()
        run.assert_called_once()
        lifecycle.assert_called_once_with()
        run.call_args.args[0].close()


if __name__ == "__main__":
    unittest.main()
