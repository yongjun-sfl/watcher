# config.py

import os

GEMINI_API_KEY = "AQ.Ab8RN6KbCDYkfhy0R6q-3nVT6q5qsi5N24xwdVdCiQPDh4ohGw"
TELEGRAM_API_ID = 34227368 
TELEGRAM_API_HASH = '4562a1f64467b5f10bf197371f02529b'

# Telegram Group ID(s)
TELEGRAM_GROUPS = {
    #"1": {"name": "Primary Dispatch Group", "id": -1004484454842},
    #"2": {"name": "Secondary Test Group",  "id": -1001987654321}  # <--- Replace with your 2nd group ID
}

# Default fallback if unspecified
TELEGRAM_GROUP_ID = -1004484454842

# OPTION B (Strict): Specify exact 11 Driver Telegram User IDs allowed to submit updates
# Driver: JOHN | ID: 7700279239
# Driver: 한기수 기사님 | ID: 6786826579
# Driver: 정재욱 기사님 Billy Jung | ID: 8020397253
# Driver: 매튜조 | ID: 8294701763
# Driver: 윤근 | ID: 8553276041
# Driver: 홍일표 기사님 | ID: 8096644676
# Driver: .윤석환 기사님 | ID: 6619801377


ALLOWED_DRIVER_IDS = [
    7700279239, 6786826579, 8020397253, 8294701763, 8553276041,
    8096644676, 6619801377, 8432811547
]

# Base directory path to locate global-bundle.pem
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SSL_CA_PATH = os.path.join(BASE_DIR, "../../pems/global-bundle.pem")

# AWS MySQL Database Configuration
MYSQL_CONFIG = {
    # Replace with your AWS RDS Endpoint (e.g., 'sfl-db.c123456789.us-east-1.rds.amazonaws.com') or EC2 IP
    'host': 'sfl-web-db-2.ch2i8oo40qy3.us-east-2.rds.amazonaws.com',
    'user': 'admin',  # Your AWS DB Master Username
    'password': 'Jyk5183305200!!',
    'database': 'sfl_dispatch',
    'port': 3306,
    'connect_timeout': 10,
    # SSL / Global Bundle Configuration
    'ssl_ca': SSL_CA_PATH,
    'ssl_disabled': False,
    'ssl_verify_cert': True
}

WAREHOUSE_CACHE_REFRESH_SECONDS = 300