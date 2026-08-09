# test_history.py
import sys
import time
import asyncio
from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo
from typing import List, Dict, Any, Optional
from telethon import TelegramClient

import config
from parser import parse_message_with_llm, extract_info_from_image, DriverReport, ImageExtractionResult
from db_helper import save_parsed_trip, clear_date_test_data

# Rate-limiting delay between Gemini API calls in backtest mode (seconds)
BATCH_CALL_DELAY = 0.5


async def fetch_telegram_group_messages_for_date(
    client: TelegramClient, 
    group_entity: Any, 
    target_date: date
) -> List[Dict[str, Any]]:
    """
    Retrieves all group messages for the specific shift date in US Eastern Time, 
    converts timestamps to Eastern Time, and returns them sorted chronologically.
    """
    # Define the Eastern Timezone (handles both EST and EDT automatically)
    eastern_tz = ZoneInfo("America/New_York")
    
    group_title = getattr(group_entity, 'title', str(group_entity))
    print(f"📡 Querying Telegram API for Group: '{group_title}' on date: {target_date} (US Eastern)...")

    fetched_messages = []

    # limit=None ensures we don't arbitrarily stop at 1000 messages
    async for message in client.iter_messages(group_entity, limit=None):
        if not message.date:
            continue

        # 1. Convert Telegram's UTC timestamp to US Eastern Time
        msg_eastern = message.date.astimezone(eastern_tz)
        msg_date_only = msg_eastern.date()

        # Stop scanning if we have gone past the target date entirely
        if msg_date_only < target_date:
            break

        # Collect messages that match the exact target shift date in US Eastern time
        if msg_date_only == target_date:
            sender = await message.get_sender()
            driver_id = str(message.sender_id or "Unknown")
            
            driver_name = "Unknown Driver"
            if sender:
                first_name = getattr(sender, 'first_name', '') or ''
                last_name = getattr(sender, 'last_name', '') or ''
                driver_name = f"{first_name} {last_name}".strip() or "Unknown Driver"

            raw_text = message.text or ""
            image_bytes = None

            if message.photo:
                try:
                    image_bytes = await client.download_media(message.photo, file=bytes)
                except Exception as e:
                    print(f"⚠️ Failed to download image for Msg #{message.id}: {e}")

            # 2. Make the datetime "naive" (remove tz info) so MySQL saves exactly these Eastern Time numbers
            local_dt = msg_eastern.replace(tzinfo=None)

            fetched_messages.append({
                "id": message.id,
                "driver_id": driver_id,
                "driver_name": driver_name,
                "text": raw_text,
                "timestamp": local_dt,  # This is now US Eastern Time
                "image_bytes": image_bytes,
                "file_path": None
            })

    # Sort messages chronologically (oldest first)
    fetched_messages.sort(key=lambda x: x["timestamp"])
    print(f"✅ Fetched {len(fetched_messages)} messages from '{group_title}' for {target_date}.")
    return fetched_messages


async def reprocess_full_day_from_telegram(target_date_str: str, group_id_val: int):
    # Verify group_id_val is in ALLOWED_GROUP_IDS from config
    allowed_groups = getattr(config, 'ALLOWED_GROUP_IDS', [])
    if allowed_groups and group_id_val not in allowed_groups:
        print(f"🛑 Error: Group ID {group_id_val} is NOT in config.ALLOWED_GROUP_IDS!")
        return

    print(f"\n=======================================================")
    print(f"🔄 STARTING DIRECT TELEGRAM API RE-PROCESS FOR: {target_date_str}")
    print(f"🎯 TARGET GROUP ID: {group_id_val}")
    print(f"=======================================================\n")

    try:
        target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    except ValueError:
        print(f"❌ Invalid date format '{target_date_str}'. Please use YYYY-MM-DD.")
        return

    api_id = getattr(config, 'TELEGRAM_API_ID', None)
    api_hash = getattr(config, 'TELEGRAM_API_HASH', None)
    session_name = getattr(config, 'TELEGRAM_SESSION_NAME', 'dispatch_session')

    client = TelegramClient(session_name, api_id, api_hash)
    await client.start()

    try:
        group_entity = await client.get_entity(group_id_val)
        group_title = getattr(group_entity, 'title', str(group_id_val))
        print(f"🎯 Target Group Verified: '{group_title}'")
    except Exception as e:
        print(f"❌ Failed to resolve group ID {group_id_val}: {e}")
        await client.disconnect()
        return

    # Fetch messages
    raw_messages = await fetch_telegram_group_messages_for_date(client, group_entity, target_date)
    await client.disconnect()

    if not raw_messages:
        print(f"⚠️ No messages found for date {target_date_str}. Aborting.")
        return

    # Clear old data
    clear_date_test_data(target_date_str)

    # Reprocess chronologically
    for idx, msg in enumerate(raw_messages, start=1):
        telegram_msg_id = msg["id"]
        driver_id = msg["driver_id"]
        driver_name = msg["driver_name"]
        raw_text = msg["text"]
        timestamp_dt = msg["timestamp"] # Eastern Time Naive Object
        image_bytes = msg["image_bytes"]
        file_path = msg["file_path"]

        # Display cleanly in terminal as ET
        time_str = timestamp_dt.strftime('%H:%M:%S ET')
        print(f"[{idx}/{len(raw_messages)}] [{time_str}] Msg #{telegram_msg_id} ({driver_name}): '{raw_text[:40]}...'")

        parsed_report: Optional[DriverReport] = None
        extracted_image: Optional[ImageExtractionResult] = None

        if raw_text.strip():
            try:
                parsed_report = parse_message_with_llm(
                    message_text=raw_text,
                    driver_id=driver_id,
                    driver_name=driver_name
                )
            except Exception as e:
                print(f"   ❌ Text Parse Error: {e}")

        if image_bytes:
            try:
                extracted_image = extract_info_from_image(image_bytes=image_bytes)
            except Exception as e:
                print(f"   ❌ Image Extract Error: {e}")

        time.sleep(BATCH_CALL_DELAY)

        # Because timestamp_dt is Eastern naive, MySQL will save it as Eastern time.
        target_trip_id, action_result = save_parsed_trip(
            driver_name=driver_name,
            driver_id=driver_id,
            telegram_msg_id=telegram_msg_id,
            timestamp_dt=timestamp_dt,
            parsed=parsed_report,
            image_info=extracted_image,
            file_path=file_path,
            image_bytes=image_bytes,
            raw_text=raw_text
        )

        print(f"   -> DB Result: Trip ID #{target_trip_id} | Action: {action_result}")

    print(f"\n✅ RE-PROCESSING COMPLETE FOR {target_date_str}.\n")


def prompt_for_group_selection() -> int:
    allowed_groups = getattr(config, 'ALLOWED_GROUP_IDS', [])
    if not allowed_groups:
        fallback_id = getattr(config, 'TELEGRAM_GROUP_ID', None)
        if fallback_id: return int(fallback_id)
        raise ValueError("❌ No groups defined in config.py!")

    if len(allowed_groups) == 1: return int(allowed_groups[0])

    print("\n👥 Allowed Telegram Groups:")
    for idx, g_id in enumerate(allowed_groups, start=1):
        print(f"  [{idx}] Group ID: {g_id}")

    while True:
        choice = input(f"\nSelect Group [1-{len(allowed_groups)}]: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(allowed_groups):
            return int(allowed_groups[int(choice) - 1])
        print(f"❌ Invalid selection.")


def prompt_for_valid_date() -> str:
    while True:
        user_input = input("📅 Enter the shift date to process (YYYY-MM-DD): ").strip()
        try:
            return datetime.strptime(user_input, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            print("❌ Invalid date format. Please use YYYY-MM-DD (e.g., 2026-08-08).\n")


if __name__ == "__main__":
    print("🚀 Initializing test_history runner...")

    try:
        if len(sys.argv) > 2:
            TARGET_GROUP_ID = int(sys.argv[2].strip())
        else:
            TARGET_GROUP_ID = prompt_for_group_selection()
    except Exception as err:
        print(f"❌ Group Selection Error: {err}")
        sys.exit(1)

    if len(sys.argv) > 1:
        raw_date = sys.argv[1].strip()
        try:
            TARGET_DATE_STR = datetime.strptime(raw_date, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            TARGET_DATE_STR = prompt_for_valid_date()
    else:
        TARGET_DATE_STR = prompt_for_valid_date()

    print(f"▶️ Starting Telethon worker for Date: {TARGET_DATE_STR} | Group: {TARGET_GROUP_ID}\n")

    try:
        asyncio.run(reprocess_full_day_from_telegram(TARGET_DATE_STR, TARGET_GROUP_ID))
    except KeyboardInterrupt:
        print("\n⛔ Process cancelled by user.")
    except Exception as e:
        print(f"\n❌ Execution Error: {e}")