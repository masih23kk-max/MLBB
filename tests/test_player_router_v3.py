"""Behavior tests for the isolated aiogram 3 PLAYER command router."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiogram
from aiogram import Dispatcher


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "PLAYER router migration is validated in the isolated aiogram 3 CI job",
)
class PlayerRouterV3Tests(unittest.TestCase):
    def setUp(self):
        from app import player_router_v3
        self.module = player_router_v3
        allowlist = patch.object(self.module, "is_allowed_group", return_value=True)
        allowlist.start()
        self.addCleanup(allowlist.stop)
        self.router = self.module.create_player_router()

    def make_message(self, text="/queue", chat_type="supergroup", user_id=55, sender_chat=None):
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(
                return_value=SimpleNamespace(status="administrator")
            )
        )
        return SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type=chat_type),
            bot=bot,
            from_user=SimpleNamespace(id=user_id) if user_id is not None else None,
            sender_chat=sender_chat,
            text=text,
            answer=AsyncMock(),
        )

    def handler(self, name):
        return next(
            item.callback for item in self.router.message.handlers
            if item.callback.__name__ == name
        )

    def test_router_registers_and_attaches_to_dispatcher(self):
        dispatcher = Dispatcher()
        dispatcher.include_router(self.router)
        self.assertIs(self.router.parent_router, dispatcher)
        self.assertEqual(self.router.name, "mlbb_player")
        self.assertEqual(len(self.router.message.handlers), 10)

    def test_start_help_preserves_command_documentation(self):
        message = self.make_message("/start")
        asyncio.run(self.handler("start_help")(message))
        response = message.answer.await_args.args[0]
        self.assertIn("/add audio SOURCE TITLE", response)
        self.assertIn("/skip", response)
        self.assertIn("player_service", response)

    def test_add_enqueues_personal_user_request(self):
        message = self.make_message("/add audio https://example.com/song.mp3 My Song")
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "enqueue", return_value=41
        ) as enqueue:
            asyncio.run(self.handler("add_to_queue")(message))
        enqueue.assert_called_once_with(
            -100123, 55, "audio", "https://example.com/song.mp3", "My Song"
        )
        self.assertIn("شناسه صف: #41", message.answer.await_args.args[0])

    def test_add_rejects_anonymous_or_channel_sender(self):
        message = self.make_message(
            "/add audio https://example.com/a.mp3 Title",
            sender_chat=SimpleNamespace(id=-100777),
        )
        with patch.object(self.module.player_storage, "enqueue") as enqueue:
            asyncio.run(self.handler("add_to_queue")(message))
        enqueue.assert_not_called()
        self.assertIn("درخواست‌های ناشناس", message.answer.await_args.args[0])

    def test_add_rejects_invalid_argument_count(self):
        message = self.make_message("/add audio only-source")
        with patch.object(self.module.player_storage, "enqueue") as enqueue:
            asyncio.run(self.handler("add_to_queue")(message))
        enqueue.assert_not_called()
        self.assertIn("قالب دستور", message.answer.await_args.args[0])

    def test_add_reports_validation_error(self):
        message = self.make_message("/add image https://example.com/a Title")
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "enqueue",
            side_effect=ValueError("unsupported media type"),
        ):
            asyncio.run(self.handler("add_to_queue")(message))
        self.assertIn("اطلاعات ورودی معتبر نیست", message.answer.await_args.args[0])

    def test_queue_displays_only_current_groups_items(self):
        message = self.make_message("/queue")
        items = [
            {"id": 7, "media_type": "audio", "title": "Song"},
            {"id": 8, "media_type": "video", "title": "Video"},
        ]
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "get_queue", return_value=items
        ) as get_queue:
            asyncio.run(self.handler("show_queue")(message))
        get_queue.assert_called_once_with(-100123, limit=20)
        response = message.answer.await_args.args[0]
        self.assertIn("#7 [صوت] Song", response)
        self.assertIn("#8 [ویدئو] Video", response)

    def test_queue_empty_response(self):
        message = self.make_message("/queue")
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "get_queue", return_value=[]
        ):
            asyncio.run(self.handler("show_queue")(message))
        self.assertIn("صف این گروه خالی است", message.answer.await_args.args[0])

    def test_remove_allows_owner_to_remove_own_item(self):
        message = self.make_message("/remove 41")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        removed = {"title": "My Song"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "remove_queue_item", return_value=removed
        ) as remove:
            asyncio.run(self.handler("remove_from_queue")(message))
        remove.assert_called_once_with(-100123, 41, 55, allow_any=False)
        self.assertIn("My Song", message.answer.await_args.args[0])

    def test_remove_allows_group_admin_to_remove_any_item(self):
        message = self.make_message("/remove 41")
        removed = {"title": "Other Song"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "remove_queue_item", return_value=removed
        ) as remove:
            asyncio.run(self.handler("remove_from_queue")(message))
        remove.assert_called_once_with(-100123, 41, 55, allow_any=True)

    def test_remove_denies_non_owner_when_not_admin(self):
        message = self.make_message("/remove 41")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "remove_queue_item", return_value=None
        ) as remove:
            asyncio.run(self.handler("remove_from_queue")(message))
        remove.assert_called_once_with(-100123, 41, 55, allow_any=False)
        self.assertIn("فقط مدیران", message.answer.await_args.args[0])

    def test_remove_rejects_invalid_id_before_storage(self):
        message = self.make_message("/remove nope")
        with patch.object(self.module.player_storage, "remove_queue_item") as remove:
            asyncio.run(self.handler("remove_from_queue")(message))
        remove.assert_not_called()
        self.assertIn("قالب دستور", message.answer.await_args.args[0])

    def test_skip_requires_admin(self):
        message = self.make_message("/skip")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        with patch.object(self.module.player_storage, "skip_current") as skip:
            asyncio.run(self.handler("skip_queue_item")(message))
        skip.assert_not_called()
        self.assertIn("فقط برای مدیران", message.answer.await_args.args[0])

    def test_skip_advances_queue_for_admin(self):
        message = self.make_message("/skip")
        item = {"title": "Next Song"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "skip_current", return_value=item
        ) as skip:
            asyncio.run(self.handler("skip_queue_item")(message))
        skip.assert_called_once_with(-100123)
        self.assertIn("Next Song", message.answer.await_args.args[0])

    def test_clearqueue_is_group_scoped(self):
        message = self.make_message("/clearqueue")
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "clear_queue", return_value=3
        ) as clear:
            asyncio.run(self.handler("clear_group_queue")(message))
        clear.assert_called_once_with(-100123)
        self.assertIn("3 مورد", message.answer.await_args.args[0])

    def test_playnext_registers_next_item(self):
        message = self.make_message("/playnext")
        item = {"title": "Next Track"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "start_next", return_value=item
        ) as start:
            asyncio.run(self.handler("play_next_metadata")(message))
        start.assert_called_once_with(-100123)
        self.assertIn("Next Track", message.answer.await_args.args[0])

    def test_now_shows_idle_state(self):
        message = self.make_message("/now")
        with patch.object(
            self.module.player_storage, "get_playback_state",
            return_value={"status": "idle"},
        ):
            asyncio.run(self.handler("show_current_item")(message))
        self.assertIn("موردی به‌عنوان جاری", message.answer.await_args.args[0])

    def test_now_formats_current_state(self):
        message = self.make_message("/now")
        with patch.object(
            self.module.player_storage, "get_playback_state",
            return_value={"status": "playing", "title": "Song", "media_type": "audio"},
        ):
            asyncio.run(self.handler("show_current_item")(message))
        response = message.answer.await_args.args[0]
        self.assertIn("Song", response)
        self.assertIn("در حال پخش", response)

    def test_volume_accepts_range_and_persists_value(self):
        message = self.make_message("/volume 125")
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "set_volume"
        ) as set_volume:
            asyncio.run(self.handler("set_group_volume")(message))
        set_volume.assert_called_once_with(-100123, 125)
        self.assertIn("125٪", message.answer.await_args.args[0])

    def test_volume_rejects_out_of_range_values(self):
        for value in ("-1", "201"):
            message = self.make_message("/volume " + value)
            with patch.object(self.module.player_storage, "set_volume") as set_volume:
                asyncio.run(self.handler("set_group_volume")(message))
            set_volume.assert_not_called()
            self.assertIn("بین 0 تا 200", message.answer.await_args.args[0])

    def test_pause_resume_stop_commands_update_only_their_group(self):
        cases = (
            ("/pause", "pause_playback"),
            ("/resume", "resume_playback"),
            ("/stop", "stop_playback"),
        )
        for command, method_name in cases:
            message = self.make_message(command)
            with patch.object(self.module, "ensure_group"), patch.object(
                self.module.player_storage, method_name, return_value=True
            ) as update:
                asyncio.run(self.handler("playback_state_command")(message))
            update.assert_called_once_with(-100123)
            self.assertIn("سرویس پخش زنده", message.answer.await_args.args[0])

    def test_private_chat_cannot_use_group_queue_commands(self):
        message = self.make_message("/skip", chat_type="private")
        with patch.object(self.module.player_storage, "skip_current") as skip:
            asyncio.run(self.handler("skip_queue_item")(message))
        skip.assert_not_called()

    def test_channel_sender_cannot_run_admin_command_with_compat_user(self):
        message = self.make_message(
            "/skip", sender_chat=SimpleNamespace(id=-100777)
        )
        with patch.object(self.module.player_storage, "skip_current") as skip:
            asyncio.run(self.handler("skip_queue_item")(message))
        message.bot.get_chat_member.assert_not_awaited()
        skip.assert_not_called()
        self.assertIn("فقط برای مدیران", message.answer.await_args.args[0])

    def test_admin_lookup_failure_denies_admin_command(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message("/skip")
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable), patch.object(
            self.module.player_storage, "skip_current"
        ) as skip:
            asyncio.run(self.handler("skip_queue_item")(message))
        skip.assert_not_called()
        self.assertIn("فقط برای مدیران", message.answer.await_args.args[0])

    def test_anonymous_group_admin_can_run_admin_command(self):
        message = self.make_message(
            "/skip", sender_chat=SimpleNamespace(id=-100123)
        )
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module.player_storage, "skip_current", return_value=None
        ) as skip:
            asyncio.run(self.handler("skip_queue_item")(message))
        message.bot.get_chat_member.assert_not_awaited()
        skip.assert_called_once_with(-100123)
        self.assertIn("صف انتظار خالی است", message.answer.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
