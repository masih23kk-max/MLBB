import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiogram


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "GUARD runtime migration is validated in the isolated aiogram 3 CI job",
)
class GuardRuntimeV3Tests(unittest.TestCase):
    def setUp(self):
        from app import guard_runtime_v3
        self.module = guard_runtime_v3

    def fake_bot(self):
        return SimpleNamespace(
            delete_webhook=AsyncMock(),
            session=SimpleNamespace(close=AsyncMock()),
        )

    def test_build_dispatcher_attaches_allowlist_middleware_and_guard_router(self):
        from aiogram import Dispatcher
        from app.group_access_v3 import AllowedGroupMiddleware

        dispatcher = self.module.build_guard_dispatcher()
        self.assertIsInstance(dispatcher, Dispatcher)
        self.assertEqual(len(dispatcher.sub_routers), 1)
        self.assertEqual(dispatcher.sub_routers[0].name, "mlbb_guard")
        middleware = dispatcher.update.outer_middleware
        self.assertTrue(
            any(isinstance(item, AllowedGroupMiddleware)
                for item in middleware._middlewares)
        )

    def test_polling_drops_pending_updates_starts_and_closes_session(self):
        bot = self.fake_bot()
        dispatcher = SimpleNamespace(start_polling=AsyncMock())

        asyncio.run(self.module.run_guard_polling(bot, dispatcher))

        bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=True)
        dispatcher.start_polling.assert_awaited_once_with(
            bot,
            allowed_updates=["message", "my_chat_member"],
            close_bot_session=False,
        )
        bot.session.close.assert_awaited_once()

    def test_session_closes_when_webhook_cleanup_fails(self):
        bot = self.fake_bot()
        bot.delete_webhook.side_effect = RuntimeError("telegram unavailable")
        dispatcher = SimpleNamespace(start_polling=AsyncMock())

        with self.assertRaisesRegex(RuntimeError, "telegram unavailable"):
            asyncio.run(self.module.run_guard_polling(bot, dispatcher))

        dispatcher.start_polling.assert_not_awaited()
        bot.session.close.assert_awaited_once()

    def test_session_closes_when_polling_raises(self):
        bot = self.fake_bot()
        dispatcher = SimpleNamespace(
            start_polling=AsyncMock(side_effect=RuntimeError("polling stopped"))
        )

        with self.assertRaisesRegex(RuntimeError, "polling stopped"):
            asyncio.run(self.module.run_guard_polling(bot, dispatcher))

        bot.session.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
