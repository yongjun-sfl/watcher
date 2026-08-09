# db_helper.py
import mysql.connector
import config
from datetime import datetime, timedelta
from typing import Optional, Dict, Any

# Import parser safely to avoid namespace shadowing
import parser

DriverReport = parser.DriverReport
ImageExtractionResult = parser.ImageExtractionResult

FAIL_FAST = True


def normalize_log_date(raw_date_str: Optional[str], fallback_dt: datetime) -> str:
    """Normalizes raw date strings into standard YYYY-MM-DD format."""
    if not raw_date_str:
        return fallback_dt.strftime('%Y-%m-%d')
    for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%m-%d-%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(raw_date_str.strip(), fmt).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return fallback_dt.strftime('%Y-%m-%d')


def get_driver_from_db(cursor, telegram_user_id: Optional[int], fallback_name: str) -> Dict[str, Any]:
    """
    Looks up driver details in the 'drivers' table using their numeric Telegram User ID.
    Falls back to full name matching if the telegram_user_id is not yet mapped.
    """
    driver = None

    # 1. Primary lookup by telegram_user_id
    if telegram_user_id:
        query = """
            SELECT driver_id, telegram_user_id, full_name_eng, full_name_kor, carrier_name, truck_lp, truck_vin
            FROM drivers
            WHERE telegram_user_id = %s AND status = 'ACTIVE'
            LIMIT 1
        """
        cursor.execute(query, (telegram_user_id,))
        driver = cursor.fetchone()

    # 2. Fallback lookup by Korean or English Name
    if not driver and fallback_name:
        clean_name = fallback_name.strip().upper()
        query_name = """
            SELECT driver_id, telegram_user_id, full_name_eng, full_name_kor, carrier_name, truck_lp, truck_vin
            FROM drivers
            WHERE (UPPER(full_name_eng) = %s OR UPPER(full_name_kor) = %s) AND status = 'ACTIVE'
            LIMIT 1
        """
        cursor.execute(query_name, (clean_name, clean_name))
        driver = cursor.fetchone()

    if driver:
        # Use telegram_user_id as primary identifier; fallback to DB primary key if null
        active_id = str(driver['telegram_user_id'] or driver['driver_id'])
        canonical_name = driver['full_name_eng'] or driver['full_name_kor'] or fallback_name
        return {
            "driver_id": active_id,
            "driver_name": canonical_name,
            "carrier_name": driver['carrier_name'],
            "truck_lp": driver['truck_lp']
        }

    return {
        "driver_id": str(telegram_user_id) if telegram_user_id else "0",
        "driver_name": fallback_name,
        "carrier_name": None,
        "truck_lp": None
    }


def save_parsed_trip(
    driver_name: str, 
    driver_id: str,  # Passed as event.sender_id (Telegram User ID)
    telegram_msg_id: int, 
    timestamp_dt: datetime, 
    parsed: Optional[DriverReport], 
    image_info: Optional[ImageExtractionResult],
    file_path: Optional[str] = None,
    image_bytes: Optional[bytes] = None,
    raw_text: Optional[str] = None
):
    try:
        conn = mysql.connector.connect(**config.MYSQL_CONFIG)
        cursor = conn.cursor(dictionary=True)

        shift_date_str = timestamp_dt.strftime('%Y-%m-%d')
        doc_no = image_info.doc_ref_no if image_info else None
        doc_type = (image_info.doc_ref_type if image_info else "UNKNOWN") or "UNKNOWN"
        cargo = image_info.cargo_type if image_info else "Unknown"

        # Read allowed Telegram User IDs from config
        raw_allowed_ids = getattr(config, 'ALLOWED_DRIVER_IDS', [])
        allowed_ids = []
        for item in raw_allowed_ids:
            try:
                allowed_ids.append(int(item))
            except (ValueError, TypeError):
                pass

        try:
            telegram_user_id = int(driver_id) if driver_id else None
        except (ValueError, TypeError):
            telegram_user_id = None

        is_allowed_driver = (telegram_user_id in allowed_ids) if allowed_ids else True

        # -----------------------------------------------------------------
        # 1. HARD GATEKEEPER: NON-DRIVER SENDER OR NON-WORK MESSAGE
        # -----------------------------------------------------------------
        if not is_allowed_driver or (parsed and not parsed.is_work_related):
            # DISPATCHER / NON-DRIVER BOL BACKFILL EXCEPTION
            if image_info and "BOL" in image_info.image_type and doc_no:
                cursor.execute("""
                    SELECT td.doc_id, td.trip_id, t.driver_id, t.driver_name
                    FROM trip_documents td
                    JOIN trips t ON td.trip_id = t.trip_id
                    WHERE td.doc_ref_no = %s
                    ORDER BY td.received_at DESC LIMIT 1
                """, (doc_no,))
                matched_doc = cursor.fetchone()

                if matched_doc:
                    s_signed = 1 if image_info.shipper_signed else 0
                    r_signed = 1 if image_info.receiver_signed else 0
                    sig_valid = 1 if (cargo == "RM" and s_signed) or (cargo == "FG" and s_signed and r_signed) else 0

                    cursor.execute("""
                        UPDATE trip_documents SET
                            doc_type = %s,
                            file_path = COALESCE(%s, file_path),
                            doc_image_blob = COALESCE(%s, doc_image_blob),
                            cargo_type = IF(%s != 'Unknown', %s, cargo_type),
                            shipper_signed = %s,
                            receiver_signed = %s,
                            signature_valid = %s,
                            received_at = %s
                        WHERE doc_id = %s
                    """, (
                        image_info.image_type, file_path, image_bytes, 
                        cargo, cargo, s_signed, r_signed, sig_valid, timestamp_dt, 
                        matched_doc['doc_id']
                    ))
                    conn.commit()
                    cursor.close()
                    conn.close()
                    print(f"✅ Dispatcher update: Linked signed BOL {doc_no} to Trip #{matched_doc['trip_id']} ({matched_doc['driver_name']})")
                    return matched_doc['trip_id'], "DISPATCHER_UPDATED_HISTORICAL_BOL"

            # Clean exit without logging non-driver / non-work activity
            cursor.close()
            conn.close()
            return None, "SKIPPED_NON_WORK"

        # -----------------------------------------------------------------
        # 2. ENRICH DRIVER DATA FROM DB TABLE
        # -----------------------------------------------------------------
        driver_meta = get_driver_from_db(cursor, telegram_user_id, driver_name)
        active_driver_id = driver_meta['driver_id']
        active_driver_name = driver_meta['driver_name']

        # -----------------------------------------------------------------
        # 3. HANDWRITTEN DAILY MANIFEST / PAPER LOG HANDLING
        # -----------------------------------------------------------------
        if image_info and image_info.image_type == "Daily_Paper_Log":
            log_date_str = normalize_log_date(image_info.log_date, timestamp_dt)
            is_late = 1 if (shift_date_str > log_date_str) else 0

            cursor.execute("""
                INSERT INTO driver_shift_logs 
                (driver_id, driver_name, shift_date, received_at, telegram_message_id, file_path, log_image_blob, is_late_submission)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    received_at = VALUES(received_at),
                    file_path = VALUES(file_path),
                    log_image_blob = VALUES(log_image_blob),
                    is_late_submission = VALUES(is_late_submission)
            """, (active_driver_id, active_driver_name, log_date_str, timestamp_dt, str(telegram_msg_id), file_path, image_bytes, is_late))

            conn.commit()
            cursor.close()
            conn.close()
            
            print(f"📄 Saved Paper Manifest Log for {active_driver_name} (Log Date: {log_date_str}) in driver_shift_logs.")
            return None, "DAILY_LOG_SAVED"

        # -----------------------------------------------------------------
        # 4. TRIP BOUNDARY & MOVEMENT LOGIC
        # -----------------------------------------------------------------
        trailer_no = (parsed.trailer_number if parsed else None) or (image_info.trailer_number if image_info else None)
        origin = parsed.origin_facility_code if parsed else None
        dest = parsed.destination_facility_code if parsed else None
        dock = parsed.dock_number if parsed else None
        load_status = parsed.load_status if parsed else "Unknown"
        status = parsed.status if parsed else "En Route"  # DEFINED HERE FIRST
        raw_text_lower = (raw_text or "").lower()

        # AUTO-FILL MISSING ORIGIN FALLBACK
        if not origin:
            cursor.execute("""
                SELECT destination_facility 
                FROM trips 
                WHERE driver_id = %s 
                  AND destination_facility IS NOT NULL 
                ORDER BY created_at DESC 
                LIMIT 1
            """, (active_driver_id,))
            last_trip = cursor.fetchone()
            if last_trip and last_trip.get('destination_facility'):
                origin = last_trip['destination_facility']

        is_live_unload = "live unload" in raw_text_lower or "live unloading" in raw_text_lower
        is_live_load = "live load" in raw_text_lower or "live loading" in raw_text_lower
        is_drop = any(kw in raw_text_lower for kw in ["drop", "dropped", "하차 완료", "하차"]) and not is_live_unload
        is_pickup = any(kw in raw_text_lower for kw in ["pick up", "pickup", "picking up", "상차", "상차 완료"])

        is_unload_action = is_drop or is_live_unload or status == "Unloaded"
        is_load_action = is_pickup or is_live_load or status == "Loaded" or "loaded" in raw_text_lower

        # Safely determine movement timing
        departed_time = timestamp_dt if (is_load_action or status in ["En Route", "Loaded"]) else None
        arrived_time = timestamp_dt if (is_unload_action or status in ["Arrived", "Unloaded", "Completed"]) else None

        matched_doc = None
        target_trip_id = None

        if image_info and "BOL" in image_info.image_type and doc_no:
            cursor.execute("""
                SELECT td.doc_id, td.trip_id 
                FROM trip_documents td
                JOIN trips t ON td.trip_id = t.trip_id
                WHERE td.doc_ref_no = %s
                ORDER BY td.received_at DESC LIMIT 1
            """, (doc_no,))
            matched_doc = cursor.fetchone()
            if matched_doc:
                target_trip_id = matched_doc['trip_id']

        if not target_trip_id:
            cutoff_time = timestamp_dt - timedelta(hours=24)
            cursor.execute("""
                SELECT trip_id, origin_facility, destination_facility, trailer_number, trip_status 
                FROM trips 
                WHERE driver_id = %s 
                  AND created_at >= %s 
                  AND trip_status != 'COMPLETED'
                ORDER BY created_at DESC LIMIT 1
            """, (active_driver_id, cutoff_time))
            
            existing_trip = cursor.fetchone()
            should_start_new_trip = False

            if not existing_trip:
                should_start_new_trip = True
            else:
                # 1. New pickup action explicitly starts a new leg
                if is_pickup:
                    should_start_new_trip = True
                # 2. Driver switched trailers
                elif trailer_no and existing_trip['trailer_number'] and trailer_no != existing_trip['trailer_number']:
                    should_start_new_trip = True
                # 3. Destination changed to a new facility (and message is not just a drop/arrival at current dest)
                elif dest and existing_trip['destination_facility'] and dest != existing_trip['destination_facility'] and not is_drop:
                    should_start_new_trip = True

            # If starting a new trip, close out the previous active trip
            if should_start_new_trip and existing_trip:
                cursor.execute("""
                    UPDATE trips 
                    SET trip_status = 'COMPLETED',
                        unloading_finished_at = COALESCE(unloading_finished_at, %s)
                    WHERE trip_id = %s
                """, (timestamp_dt, existing_trip['trip_id']))

            trip_status = "COMPLETED" if is_drop else ("ARRIVED" if (is_live_unload or is_live_load or status == "Arrived") else ("IN_PROGRESS" if is_load_action else "EN_ROUTE"))

            if should_start_new_trip:
                cursor.execute("""
                    INSERT INTO trips 
                    (driver_id, telegram_message_id, driver_name, doc_ref_no, doc_ref_type, trailer_number, 
                     origin_facility, destination_facility, dock_number, load_status, trip_status, departed_at, arrived_at, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    active_driver_id, str(telegram_msg_id), active_driver_name, doc_no, doc_type, trailer_no, 
                    origin, dest, dock, load_status, trip_status, 
                    timestamp_dt if not is_drop else None, timestamp_dt if is_drop else None, timestamp_dt
                ))
                trip_id = cursor.lastrowid
                action = "NEW_TRIP"
            else:
                trip_id = existing_trip['trip_id']
                # UPDATE EXISTING TRIP: Do NOT overwrite origin_facility or initial load_status if already set
                cursor.execute("""
                    UPDATE trips SET
                        driver_name = %s,
                        doc_ref_no = COALESCE(%s, doc_ref_no),
                        doc_ref_type = COALESCE(%s, doc_ref_type),
                        trailer_number = COALESCE(%s, trailer_number),
                        destination_facility = COALESCE(%s, destination_facility),
                        dock_number = COALESCE(%s, dock_number),
                        trip_status = %s,
                        arrived_at = COALESCE(arrived_at, %s)
                    WHERE trip_id = %s
                """, (
                    active_driver_name, doc_no, doc_type, trailer_no, 
                    dest, dock, trip_status, timestamp_dt if (is_drop or is_unload_action) else None, trip_id
                ))
                action = "UPDATED_TRIP"
            target_trip_id = trip_id
        else:
            action = "UPDATED_HISTORICAL_BOL"

        # -----------------------------------------------------------------
        # 5. RECORD TRIP UPDATE
        # -----------------------------------------------------------------
        loc_code = dest or origin or (parsed.raw_location_string if parsed else None)
        trans_notes = parsed.translated_notes if parsed else None
        
        cursor.execute("""
            INSERT INTO trip_updates 
            (trip_id, telegram_message_id, raw_text, parsed_status, load_status, location_code, dock_number, translated_notes, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                raw_text = VALUES(raw_text),
                parsed_status = VALUES(parsed_status),
                load_status = VALUES(load_status),
                translated_notes = VALUES(translated_notes)
        """, (target_trip_id, str(telegram_msg_id), raw_text, status, load_status, loc_code, dock, trans_notes, timestamp_dt))

        # -----------------------------------------------------------------
        # 6. SAVE TRIP DOCUMENT
        # -----------------------------------------------------------------
        if (image_bytes or file_path) and target_trip_id:
            img_type = image_info.image_type if image_info else "Other_Document"
            s_signed = 1 if (image_info and image_info.shipper_signed) else 0
            r_signed = 1 if (image_info and image_info.receiver_signed) else 0
            sig_valid = 1 if (cargo == "RM" and s_signed) or (cargo == "FG" and s_signed and r_signed) else 0

            if matched_doc:
                cursor.execute("""
                    UPDATE trip_documents SET
                        doc_type = %s,
                        file_path = COALESCE(%s, file_path),
                        doc_image_blob = COALESCE(%s, doc_image_blob),
                        extracted_trailer = COALESCE(%s, extracted_trailer),
                        cargo_type = IF(%s != 'Unknown', %s, cargo_type),
                        shipper_signed = %s,
                        receiver_signed = %s,
                        signature_valid = %s,
                        received_at = %s
                    WHERE doc_id = %s
                """, (
                    img_type, file_path, image_bytes, trailer_no, 
                    cargo, cargo, s_signed, r_signed, sig_valid, timestamp_dt, 
                    matched_doc['doc_id']
                ))
            else:
                if "BOL" in img_type:
                    cursor.execute("DELETE FROM trip_documents WHERE trip_id = %s AND doc_type LIKE 'BOL%%'", (target_trip_id,))

                cursor.execute("""
                    INSERT INTO trip_documents 
                    (trip_id, doc_type, doc_ref_no, file_path, doc_image_blob, extracted_trailer, cargo_type, shipper_signed, receiver_signed, signature_valid, received_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (target_trip_id, img_type, doc_no, file_path, image_bytes, trailer_no, cargo, s_signed, r_signed, sig_valid, timestamp_dt))

        # -----------------------------------------------------------------
        # 7. UPSERT DRIVER DAILY SUMMARY ROW
        # -----------------------------------------------------------------
        if is_live_unload:
            activity = f"Live Unloading at {dest or loc_code or 'Dock'}"
        elif is_live_load:
            activity = f"Live Loading at {origin or loc_code or 'Dock'}"
        elif is_drop:
            activity = f"Dropped Trailer at {dest or loc_code or 'Yard'} ({dock or 'Yard'})"
        elif status == "En Route":
            activity = f"En Route from {origin or 'Origin'} to {dest or 'Destination'}"
        elif status == "Arrived":
            activity = f"Arrived at {dest or loc_code or 'Facility'} ({dock or 'Gate'})"
        else:
            activity = f"{status} - {raw_text[:50]}" if raw_text else status

        inc_rm = 0
        inc_fg = 0
        inc_total_product = 0

        if action == "NEW_TRIP" and load_status != "Empty":
            inc_total_product = 1
            if cargo == "RM":
                inc_rm = 1
            elif cargo == "FG":
                inc_fg = 1

        cursor.execute("""
            INSERT INTO driver_daily_summaries 
            (shift_date, driver_id, driver_name, first_check_in_at, current_location_code, origin, destination, last_update_time, cargo_type, current_activity, rm_trips_count, fg_trips_count, total_trips_count)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                driver_name = VALUES(driver_name),
                first_check_in_at = COALESCE(first_check_in_at, VALUES(first_check_in_at)),
                current_location_code = COALESCE(VALUES(current_location_code), current_location_code),
                origin = COALESCE(VALUES(origin), origin),
                destination = COALESCE(VALUES(destination), destination),
                last_update_time = VALUES(last_update_time),
                cargo_type = IF(VALUES(cargo_type) != 'Unknown', VALUES(cargo_type), cargo_type),
                current_activity = VALUES(current_activity),
                rm_trips_count = rm_trips_count + %s,
                fg_trips_count = fg_trips_count + %s,
                total_trips_count = total_trips_count + %s
        """, (
            shift_date_str, active_driver_id, active_driver_name, timestamp_dt, 
            loc_code or 'Unknown', origin or 'N/A', dest or 'N/A', 
            timestamp_dt, cargo, activity, inc_rm, inc_fg, inc_total_product,
            inc_rm, inc_fg, inc_total_product
        ))

        conn.commit()
        cursor.close()
        conn.close()
        return target_trip_id, action

    except Exception as e:
        if FAIL_FAST:
            print(f"\n🚨 [FAIL FAST ACTIVE] SQL Exception caught in save_parsed_trip:")
            raise e
        else:
            print(f"❌ DB Insert Error: {e}")
            return None, "ERROR"


def clear_date_test_data(date_str: str):
    """Deletes all test records for a date to allow clean re-runs."""
    try:
        conn = mysql.connector.connect(**config.MYSQL_CONFIG)
        cursor = conn.cursor()

        cursor.execute("DELETE tu FROM trip_updates tu JOIN trips t ON tu.trip_id = t.trip_id WHERE DATE(t.created_at) = %s", (date_str,))
        cursor.execute("DELETE td FROM trip_documents td JOIN trips t ON td.trip_id = t.trip_id WHERE DATE(t.created_at) = %s", (date_str,))
        cursor.execute("DELETE FROM trips WHERE DATE(created_at) = %s", (date_str,))
        cursor.execute("DELETE FROM driver_daily_summaries WHERE shift_date = %s", (date_str,))
        cursor.execute("DELETE FROM driver_shift_logs WHERE shift_date = %s", (date_str,))

        conn.commit()
        print(f"🧹 Successfully cleared all database records for test date: {date_str}")
        cursor.close()
        conn.close()
    except Exception as e:
        print(f"⚠️ Error clearing test data for date {date_str}: {e}")