import os
import mysql.connector
import config

# Location list extracted directly from your facility spreadsheet
LOCATIONS_DATA = [
    ('e1f', 'EAGLE 1 FRONT', 'Plant', '300 NEXUS DR, DALTON, GA 30721 (FRONT)', None),
    ('e1r', 'EAGLE 1 REAR', 'Plant', '300 NEXUS DR, DALTON, GA 30721 (REAR)', None),
    ('e2f', 'EAGLE 2 FRONT', 'Plant', '310 NEXUS DR, DALTON, GA 30721 (FRONT)', None),
    ('e2r', 'EAGLE 2 REAR', 'Plant', '310 NEXUS DR, DALTON, GA 30721 (REAR)', None),
    ('sds', 'SDS WH', 'Warehouse', '128 INNOVATION DR, DALTON, GA 30721', 'SDS'),
    ('3551', 'SDS DALTON', 'Warehouse', '3551 CORPORATE DR, DALTON, GA 30721', '사외창고'),
    ('200f', 'ADV SDS FRONT', 'Warehouse', '200 MOMENI LANE SE, ADAIRSVILLE, GA 30103 (FRONT)', None),
    ('200r', 'ADV SDS REAR', 'Warehouse', '200 MOMENI LANE SE, ADAIRSVILLE, GA 30103 (REAR)', 'ADV'),
    ('7634', 'EPC PACTRA', 'Warehouse', '7634 GA-140, ADAIRSVILLE, GA 30103', None),
    ('1001', 'CTV ES', 'Warehouse', '1001 OLD GRASSDALE RD, CARTERSVILLE, GA 30120', None),
    ('1343', 'CTV GES', 'Warehouse', '1343 CASSVILLE WHITE RD NE, WHITE, GA 30184', None),
    ('1380', 'CTV FNS', 'Warehouse', '1380 CASSVILLE WHITE RD NE, WHITE, GA 30184', 'CTV FNS (물건 실는곳 loading)'),
    ('300', 'ADV FNS', 'Warehouse', '300 INTERNATIONAL PKWY, ADAIRSVILLE, GA 30103', '물건을 내리는곳 Unloading'),
    ('100', 'CTV MTL', 'Warehouse', '100 QCELLS PKWY, WHITE, GA 30184', None),
    ('751', '751 FACILITY', 'Warehouse', '751 LOCATION', None),
    ('cash', 'CASH PLANT', 'Plant', 'CASH LOCATION', 'CASH'),
]


def init_database():
    # Verify PEM certificate exists locally
    pem_path = config.MYSQL_CONFIG.get('ssl_ca')
    if pem_path and not os.path.exists(pem_path):
        print(f"⚠️ Warning: Global bundle PEM file not found at '{pem_path}'!")
        print("Run: 'wget https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem'")

    db_config = config.MYSQL_CONFIG.copy()
    db_name = db_config.pop('database', 'sfl_dispatch')

    print(f"🔌 Connecting to AWS MySQL server at '{db_config.get('host')}' using SSL...")

    try:
        # Step 1: Connect to server without database to create it if missing
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor()
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{db_name}` DEFAULT CHARACTER SET utf8mb4;")
        print(f"✅ Database '{db_name}' verified.")
        cursor.close()
        conn.close()

        # Step 2: Connect directly to target database
        conn = mysql.connector.connect(**config.MYSQL_CONFIG)
        cursor = conn.cursor()

        # 1. Create Warehouses Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS warehouses (
            id INT AUTO_INCREMENT PRIMARY KEY,
            code VARCHAR(50) NOT NULL UNIQUE,
            name VARCHAR(150) NOT NULL,
            facility_type VARCHAR(50) DEFAULT 'Warehouse',
            address VARCHAR(255),
            latitude DECIMAL(10, 8) DEFAULT 0.0,
            longitude DECIMAL(11, 8) DEFAULT 0.0,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_code (code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("✅ Table 'warehouses' verified.")

        # 2. Create Trips Table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS trips (
            trip_id INT AUTO_INCREMENT PRIMARY KEY,
            driver_id VARCHAR(100),
            driver_name VARCHAR(100),
            doc_ref_no VARCHAR(100),
            doc_ref_type ENUM('BOL', 'DELIVERY_NO', 'RESERVATION_NO', 'UNKNOWN') DEFAULT 'UNKNOWN',
            trailer_number VARCHAR(50),
            origin_facility VARCHAR(50),
            destination_facility VARCHAR(50),
            dock_number VARCHAR(20),
            load_status ENUM('Empty', 'Loaded', 'Unknown'),
            trip_status ENUM('DEPARTED', 'EN_ROUTE', 'ARRIVED') DEFAULT 'DEPARTED',
            has_departure_trailer_img BOOLEAN DEFAULT FALSE,
            has_shipper_bol_img BOOLEAN DEFAULT FALSE,
            has_arrival_trailer_img BOOLEAN DEFAULT FALSE,
            has_signed_bol_img BOOLEAN DEFAULT FALSE,
            compliance_status ENUM('PENDING', 'COMPLETE', 'MISSING_DOCS') DEFAULT 'PENDING',
            departed_at DATETIME,
            arrived_at DATETIME,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_doc_ref (doc_ref_no),
            INDEX idx_driver (driver_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("✅ Table 'trips' verified.")

        # 3. Create Trip Documents Table (for BOL / Trailer Photos)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS trip_documents (
            doc_id INT AUTO_INCREMENT PRIMARY KEY,
            trip_id INT,
            doc_type ENUM('Trailer_Photo', 'BOL_Shipper_Only', 'BOL_Fully_Signed', 'Unknown'),
            doc_ref_no VARCHAR(100),
            extracted_trailer VARCHAR(50),
            file_path_or_id VARCHAR(255),
            received_at DATETIME,
            FOREIGN KEY (trip_id) REFERENCES trips(trip_id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("✅ Table 'trip_documents' verified.")

        # 4. Insert / Seed Location Data
        insert_query = """
        INSERT INTO warehouses (code, name, facility_type, address, notes)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE 
            name = VALUES(name),
            facility_type = VALUES(facility_type),
            address = VALUES(address),
            notes = VALUES(notes);
        """
        cursor.executemany(insert_query, LOCATIONS_DATA)
        conn.commit()

        print(f"✅ Successfully seeded {len(LOCATIONS_DATA)} facility location records into AWS MySQL!")

        cursor.close()
        conn.close()

    except Exception as e:
        print(f"❌ Error setting up AWS MySQL database: {e}")


if __name__ == '__main__':
    init_database()