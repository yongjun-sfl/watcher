import asyncio
from telethon import TelegramClient
import config  # Imports credentials from your config.py

client = TelegramClient('dispatcher_session', config.TELEGRAM_API_ID, config.TELEGRAM_API_HASH)

async def main():
    # 'async with client:' handles connecting AND graceful disconnecting
    async with client:
        print("\n==================================================")
        print("      YOUR TELEGRAM GROUPS & CHAT IDS")
        print("==================================================\n")

        found_groups = 0

        # Iterate over all chats in your Telegram account
        async for dialog in client.iter_dialogs():
            if dialog.is_group:
                found_groups += 1
                print(f"Group Name : {dialog.name}")
                print(f"Chat ID    : {dialog.id}")  # Includes negative sign (e.g. -100...)
                print("-" * 50)

        if found_groups == 0:
            print("❌ No group chats found. Ensure your account is joined to the target group!")
        else:
            print(f"\n✅ Total Groups Found: {found_groups}\n")

if __name__ == '__main__':
    # asyncio.run() manages the loop lifecycle cleanly
    asyncio.run(main())