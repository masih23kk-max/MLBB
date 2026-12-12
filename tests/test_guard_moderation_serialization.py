"""Concurrency tests for GUARD per-member moderation serialization."""
import asyncio
import unittest
from types import SimpleNamespace

from app.guard_bot import serialize_target_moderation, _moderation_target_locks


class ModerationSerializationTests(unittest.TestCase):
    def setUp(self):
        _moderation_target_locks.clear()

    def tearDown(self):
        _moderation_target_locks.clear()

    @staticmethod
    def message(chat_id, user_id):
        return SimpleNamespace(
            chat=SimpleNamespace(id=chat_id),
            reply_to_message=SimpleNamespace(
                from_user=SimpleNamespace(id=user_id)
            ),
        )

    def test_same_group_member_moderation_runs_in_order(self):
        async def scenario():
            first_started = asyncio.Event()
            release_first = asyncio.Event()
            second_started = asyncio.Event()
            calls = []

            @serialize_target_moderation
            async def operation(message):
                calls.append(("start", message.chat.id, message.reply_to_message.from_user.id))
                if len(calls) == 1:
                    first_started.set()
                    await release_first.wait()
                else:
                    second_started.set()
                calls.append(("end", message.chat.id, message.reply_to_message.from_user.id))

            first = asyncio.create_task(operation(self.message(-1001, 77)))
            await first_started.wait()
            second = asyncio.create_task(operation(self.message(-1001, 77)))
            await asyncio.sleep(0)
            self.assertFalse(second_started.is_set())
            release_first.set()
            await asyncio.gather(first, second)
            self.assertTrue(second_started.is_set())
            self.assertEqual(
                [event[0] for event in calls],
                ["start", "end", "start", "end"],
            )
            self.assertEqual(_moderation_target_locks, {})

        asyncio.run(scenario())

    def test_different_members_can_be_moderated_concurrently(self):
        async def scenario():
            both_started = asyncio.Event()
            release = asyncio.Event()
            started = set()

            @serialize_target_moderation
            async def operation(message):
                started.add(message.reply_to_message.from_user.id)
                if len(started) == 2:
                    both_started.set()
                await release.wait()

            tasks = [
                asyncio.create_task(operation(self.message(-1001, 77))),
                asyncio.create_task(operation(self.message(-1001, 88))),
            ]
            await asyncio.wait_for(both_started.wait(), timeout=1)
            release.set()
            await asyncio.gather(*tasks)
            self.assertEqual(_moderation_target_locks, {})

        asyncio.run(scenario())

    def test_same_user_in_different_groups_is_not_blocked(self):
        async def scenario():
            both_started = asyncio.Event()
            release = asyncio.Event()
            started = set()

            @serialize_target_moderation
            async def operation(message):
                started.add(message.chat.id)
                if len(started) == 2:
                    both_started.set()
                await release.wait()

            tasks = [
                asyncio.create_task(operation(self.message(-1001, 77))),
                asyncio.create_task(operation(self.message(-1002, 77))),
            ]
            await asyncio.wait_for(both_started.wait(), timeout=1)
            release.set()
            await asyncio.gather(*tasks)
            self.assertEqual(_moderation_target_locks, {})

        asyncio.run(scenario())

    def test_cancelled_waiter_releases_its_lock_reference(self):
        async def scenario():
            first_started = asyncio.Event()
            release_first = asyncio.Event()
            cancelled_started = asyncio.Event()

            @serialize_target_moderation
            async def operation(message):
                if message.chat.id == -1001:
                    first_started.set()
                    await release_first.wait()
                else:
                    cancelled_started.set()

            first = asyncio.create_task(operation(self.message(-1001, 77)))
            await first_started.wait()
            waiting = asyncio.create_task(operation(self.message(-1001, 77)))
            await asyncio.sleep(0)
            entry = _moderation_target_locks[(-1001, 77)]
            self.assertEqual(entry["users"], 2)

            waiting.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiting
            self.assertEqual(entry["users"], 1)
            self.assertIs(_moderation_target_locks[(-1001, 77)], entry)

            release_first.set()
            await first
            self.assertEqual(_moderation_target_locks, {})
            self.assertFalse(cancelled_started.is_set())

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
