"""Tests for the first isolated aiogram 3 GUARD router migration."""
import asyncio
import unittest
from unittest.mock import AsyncMock

import aiogram
from aiogram import Dispatcher


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "GUARD router migration is validated in the isolated aiogram 3 CI job",
)
class GuardRouterV3Tests(unittest.TestCase):
    def test_router_registers_and_attaches_to_dispatcher(self):
        from app.guard_router_v3 import create_guard_router

        router = create_guard_router()
        dispatcher = Dispatcher()
        dispatcher.include_router(router)

        self.assertIs(router.parent_router, dispatcher)
        self.assertEqual(router.name, "mlbb_guard")
        self.assertEqual(len(router.message.handlers), 1)

    def test_start_help_handler_preserves_existing_help_response(self):
        from app.guard_router_v3 import GUARD_HELP_TEXT, create_guard_router

        router = create_guard_router()
        handler = router.message.handlers[0].callback
        message = type("MessageStub", (), {})()
        message.answer = AsyncMock()

        asyncio.run(handler(message))

        message.answer.assert_awaited_once_with(GUARD_HELP_TEXT)
        self.assertIn("/guard_status", GUARD_HELP_TEXT)
        self.assertIn("/mute 10m و /unmute", GUARD_HELP_TEXT)
        self.assertIn("/ban و /unban", GUARD_HELP_TEXT)


if __name__ == "__main__":
    unittest.main()
