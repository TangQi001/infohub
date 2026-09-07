"""One-off interactive Telegram login.

Run it once per deployment; the resulting session file lives in the `app_data`
volume and every later collection pass reuses it:

    docker compose run --rm worker python -m app.tg_login

Asks for your phone number, the code Telegram sends you, and a 2FA password if
you have one. Nothing is written to the repository.
"""
from __future__ import annotations

import asyncio
import sys

from .config import settings


async def main() -> int:
    from telethon import TelegramClient

    if not settings.telegram_api_id or not settings.telegram_api_hash:
        print(
            "INFOHUB_TELEGRAM_API_ID and INFOHUB_TELEGRAM_API_HASH must be set in .env.\n"
            "Get them from https://my.telegram.org -> API development tools.",
            file=sys.stderr,
        )
        return 1

    proxy = None
    if settings.proxy_or_none:
        import urllib.parse

        import socks

        parsed = urllib.parse.urlparse(settings.http_proxy)
        if parsed.hostname and parsed.port:
            scheme = socks.HTTP if parsed.scheme.startswith("http") else socks.SOCKS5
            proxy = (scheme, parsed.hostname, parsed.port)

    session_path = settings.session_dir / settings.telegram_session_name
    client = TelegramClient(str(session_path), settings.telegram_api_id, settings.telegram_api_hash, proxy=proxy)

    await client.start()  # prompts for phone / code / 2FA as needed
    me = await client.get_me()
    print(f"\nAuthorised as {me.first_name or ''} (@{me.username or 'no-username'}, id={me.id}).")
    print(f"Session stored at {session_path}.session inside the app_data volume.")

    print("\nChats this account can read (add the ones you want as telegram feeds):")
    async for dialog in client.iter_dialogs(limit=40):
        if dialog.is_group or dialog.is_channel:
            print(f"  {dialog.id!s:>16}  {dialog.name}")

    await client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
