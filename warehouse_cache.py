# warehouse_cache.py
import mysql.connector
import time
import config

FACILITY_TYPOS = {
    "309": "300",
    "209": "200",
    "200YARD": "200",
    "300YARD": "300",
}


class WarehouseCache:
    def __init__(self, refresh_interval_seconds=300):
        self.refresh_interval = refresh_interval_seconds
        self.last_refresh = 0
        self.cache = {}
        self.refresh()

    def refresh(self):
        """Loads warehouse mappings from MySQL into local memory."""
        try:
            conn = mysql.connector.connect(**config.MYSQL_CONFIG)
            cursor = conn.cursor(dictionary=True)
            
            cursor.execute("SELECT code, name, address FROM warehouses")
            rows = cursor.fetchall()

            new_cache = {}
            for row in rows:
                code_val = str(row['code']).strip().upper()
                new_cache[code_val] = {
                    "name": row['name'],
                    "address": row.get('address') or 'N/A'
                }

            self.cache = new_cache
            self.last_refresh = time.time()
            cursor.close()
            conn.close()
        except Exception as e:
            print(f"⚠️ WarehouseCache refresh error: {e}")

    def get(self, code: str):
        """
        Looks up facility code:
        1. Checks exact match in database cache first.
        2. Applies typo correction ONLY if exact match fails.
        """
        if not code:
            return None

        if time.time() - self.last_refresh > self.refresh_interval:
            self.refresh()

        clean_code = str(code).strip().upper()

        # Step 1: Direct database lookup
        if clean_code in self.cache:
            return self.cache[clean_code]

        # Step 2: Fallback typo lookup only if database lookup fails
        corrected_code = FACILITY_TYPOS.get(clean_code)
        if corrected_code and corrected_code in self.cache:
            return self.cache[corrected_code]

        return None