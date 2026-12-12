"""Non-destructive Telegram bot/group permission preflight for VPS acceptance.

Reads credentials from the environment through app.config. Never prints bot
tokens, API hashes, or session data. It sends no messages and changes no
Telegram state.
"""
import asyncio
import logging

from app.config import ALLOWED_GROUP_IDS, GUARD_BOT_TOKEN, OWNER_TELEGRAM_ID, PLAYER_BOT_TOKEN

logger = logging.getLogger(__name__)


def _guard_permission_errors(member):
    errors = []
    status = getattr(member, "status", None)
    if status == "creator":
        # Group owners have every administrative permission implicitly.
        return errors
    if status != "administrator":
        errors.append("GUARD bot must be a group administrator.")
        return errors
    for permission in ("can_delete_messages", "can_restrict_members"):
        if getattr(member, permission, None) is not True:
            errors.append("GUARD bot is missing required permission: {}.".format(
                permission
            ))
    return errors


def _player_membership_errors(member):
    if getattr(member, "status", None) not in (
        "member", "administrator", "creator"
    ):
        return ["PLAYER bot must be an active group member."]
    return []


async def run_preflight(bot_factory=None, emit=print):
    """Check bot identities, group membership, and GUARD moderation rights."""
    tokens = {
        "GUARD": (GUARD_BOT_TOKEN or "").strip(),
        "PLAYER": (PLAYER_BOT_TOKEN or "").strip(),
    }
    if not tokens["GUARD"] or not tokens["PLAYER"]:
        emit("FAIL: GUARD_BOT_TOKEN and PLAYER_BOT_TOKEN must both be configured.")
        return False
    if tokens["GUARD"] == tokens["PLAYER"]:
        emit("FAIL: GUARD and PLAYER must use separate bot tokens.")
        return False
    if not ALLOWED_GROUP_IDS and OWNER_TELEGRAM_ID is None:
        emit("FAIL: configure OWNER_TELEGRAM_ID or ALLOWED_GROUP_IDS.")
        return False
    if not ALLOWED_GROUP_IDS and OWNER_TELEGRAM_ID is not None:
        emit("INFO: owner-controlled mode; group membership/permissions are checked when the owner activates each group.")

    if bot_factory is None:
        from aiogram import Bot
        bot_factory = Bot

    bots = {}
    identities = {}
    passed = True
    try:
        for role, token in tokens.items():
            try:
                bot = bot_factory(token=token)
                bots[role] = bot
                me = await bot.get_me()
                bot_id = getattr(me, "id", None)
                if not isinstance(bot_id, int) or isinstance(bot_id, bool):
                    emit("FAIL: {} bot returned an invalid Telegram identity.".format(role))
                    passed = False
                    continue
                identities[role] = bot_id
                emit("PASS: {} token authenticated as bot ID {}.".format(role, bot_id))
            except Exception:
                emit("FAIL: {} token authentication failed; credential value hidden.".format(role))
                passed = False

        if (
            "GUARD" in identities
            and "PLAYER" in identities
            and identities["GUARD"] == identities["PLAYER"]
        ):
            emit("FAIL: GUARD and PLAYER resolved to the same Telegram bot identity.")
            passed = False

        for group_id in sorted(ALLOWED_GROUP_IDS):
            for role in ("GUARD", "PLAYER"):
                bot = bots.get(role)
                if bot is None or role not in identities:
                    continue
                try:
                    chat = await bot.get_chat(group_id)
                    if getattr(chat, "type", None) not in ("group", "supergroup"):
                        emit("FAIL: {} cannot use configured chat {}: it is not a group.".format(
                            role, group_id
                        ))
                        passed = False
                        continue
                    member = await bot.get_chat_member(group_id, identities[role])
                    errors = (
                        _guard_permission_errors(member)
                        if role == "GUARD"
                        else _player_membership_errors(member)
                    )
                    if errors:
                        for error in errors:
                            emit("FAIL: {} in group {}: {}".format(role, group_id, error))
                        passed = False
                    else:
                        emit("PASS: {} membership/permissions verified in group {}.".format(
                            role, group_id
                        ))
                except Exception:
                    emit("FAIL: {} could not be verified in group {}; check bot access and Telegram connectivity.".format(
                        role, group_id
                    ))
                    passed = False
    finally:
        for role, bot in bots.items():
            try:
                await bot.session.close()
            except Exception:
                emit("WARN: {} bot session did not close cleanly.".format(role))
                passed = False

    emit(
        "PASS: Telegram preflight completed; no messages or group settings were changed."
        if passed
        else "FAIL: Telegram preflight found issues; resolve them before enabling services."
    )
    return passed


def main():
    logging.basicConfig(level=logging.INFO)
    success = asyncio.run(run_preflight())
    raise SystemExit(0 if success else 1)


if __name__ == "__main__":
    main()
