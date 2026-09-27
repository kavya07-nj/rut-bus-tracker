# app.py
# STEP 4: Added SMS handling - receives passenger query, matches route, calculates ETA, replies
# This is the last major piece: /sms is the webhook Twilio calls when a passenger texts your number.

from flask import Flask, request, jsonify, render_template_string
from twilio.twiml.messaging_response import MessagingResponse
import sqlite3
from datetime import datetime
import math
import re

app = Flask(__name__)
DB_NAME = "bus_tracker.db"

GEOFENCE_RADIUS_METERS = 100
AVERAGE_BUS_SPEED_KMPH = 30  # rough estimate for rural roads - can be refined later per-route


def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bus_locations (
            bus_number TEXT PRIMARY KEY,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            last_updated TEXT NOT NULL,
            last_stop_reached TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS stops (
            stop_code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS routes (
            bus_number TEXT NOT NULL,
            stop_code TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            PRIMARY KEY (bus_number, stop_code)
        )
    """)

    conn.commit()
    conn.close()


def haversine_distance(lat1, lon1, lat2, lon2):
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def check_geofence(bus_number, latitude, longitude):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("""
        SELECT stops.stop_code, stops.latitude, stops.longitude
        FROM routes JOIN stops ON routes.stop_code = stops.stop_code
        WHERE routes.bus_number = ? ORDER BY routes.sequence
    """, (bus_number,))
    route_stops = cursor.fetchall()
    conn.close()
    for stop_code, stop_lat, stop_lon in route_stops:
        if haversine_distance(latitude, longitude, stop_lat, stop_lon) <= GEOFENCE_RADIUS_METERS:
            return stop_code
    return None


def find_matching_buses(from_stop, to_stop):
    """Finds buses whose route includes from_stop before to_stop (correct direction)."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("""
        SELECT r1.bus_number FROM routes r1
        JOIN routes r2 ON r1.bus_number = r2.bus_number
        WHERE r1.stop_code = ? AND r2.stop_code = ? AND r1.sequence < r2.sequence
    """, (from_stop, to_stop))
    matches = [row[0] for row in cursor.fetchall()]
    conn.close()
    return matches


def get_eta_to_stop(bus_number, stop_code):
    """Calculates ETA (in minutes) for a bus to reach a given stop, based on current position."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute("SELECT latitude, longitude FROM bus_locations WHERE bus_number = ?", (bus_number,))
    bus_row = cursor.fetchone()

    cursor.execute("SELECT latitude, longitude FROM stops WHERE stop_code = ?", (stop_code,))
    stop_row = cursor.fetchone()
    conn.close()

    if not bus_row or not stop_row:
        return None

    bus_lat, bus_lon = bus_row
    stop_lat, stop_lon = stop_row

    distance_m = haversine_distance(bus_lat, bus_lon, stop_lat, stop_lon)
    distance_km = distance_m / 1000
    eta_hours = distance_km / AVERAGE_BUS_SPEED_KMPH
    eta_minutes = round(eta_hours * 60)

    return eta_minutes


@app.route("/")
def home():
    return "Bus Tracking Server is running!"


@app.route("/add_stop", methods=["POST"])
def add_stop():
    data = request.get_json()
    required = ["stop_code", "name", "latitude", "longitude"]
    if not data or not all(k in data for k in required):
        return jsonify({"error": f"Missing fields, need: {required}"}), 400
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO stops (stop_code, name, latitude, longitude) VALUES (?, ?, ?, ?)",
                   (data["stop_code"], data["name"], data["latitude"], data["longitude"]))
    conn.commit()
    conn.close()
    return jsonify({"status": "success", "stop_added": data}), 200


@app.route("/add_route", methods=["POST"])
def add_route():
    data = request.get_json()
    required = ["bus_number", "stop_code", "sequence"]
    if not data or not all(k in data for k in required):
        return jsonify({"error": f"Missing fields, need: {required}"}), 400
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO routes (bus_number, stop_code, sequence) VALUES (?, ?, ?)",
                   (data["bus_number"], data["stop_code"], data["sequence"]))
    conn.commit()
    conn.close()
    return jsonify({"status": "success", "route_added": data}), 200


ADMIN_PAGE = """
<!DOCTYPE html>
<html>
<head>
    <title>Bus Stop Manager</title>
    <style>
        body { font-family: Arial, sans-serif; max-width: 700px; margin: 40px auto; padding: 0 20px; }
        h1 { color: #2b4a6f; }
        table { width: 100%; border-collapse: collapse; margin-top: 20px; }
        th, td { border: 1px solid #ccc; padding: 8px; text-align: left; }
        th { background: #2b4a6f; color: white; }
        input { padding: 6px; margin: 4px 0; width: 90%; }
        button { padding: 8px 16px; background: #2b4a6f; color: white; border: none; cursor: pointer; }
        .delete-btn { background: #c0392b; padding: 4px 10px; font-size: 12px; }
        .msg { color: green; font-weight: bold; }
    </style>
</head>
<body>
    <h1>Bus Stop Manager</h1>
    {% if message %}<p class="msg">{{ message }}</p>{% endif %}

    <h3>Add / Update a Stop</h3>
    <form method="POST" action="/admin/add_stop">
        Stop Code: <input type="text" name="stop_code" required><br>
        Name: <input type="text" name="name" required><br>
        Latitude: <input type="text" name="latitude" required><br>
        Longitude: <input type="text" name="longitude" required><br>
        <button type="submit">Save Stop</button>
    </form>

    <h3>Current Stops</h3>
    <table>
        <tr><th>Code</th><th>Name</th><th>Latitude</th><th>Longitude</th><th></th></tr>
        {% for stop in stops %}
        <tr>
            <td>{{ stop[0] }}</td><td>{{ stop[1] }}</td><td>{{ stop[2] }}</td><td>{{ stop[3] }}</td>
            <td><form method="POST" action="/admin/delete_stop" style="margin:0">
                <input type="hidden" name="stop_code" value="{{ stop[0] }}">
                <button class="delete-btn" type="submit">Delete</button>
            </form></td>
        </tr>
        {% endfor %}
    </table>
</body>
</html>
"""


@app.route("/admin")
def admin_page():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT stop_code, name, latitude, longitude FROM stops")
    stops = cursor.fetchall()
    conn.close()
    return render_template_string(ADMIN_PAGE, stops=stops, message=request.args.get("message"))


@app.route("/admin/add_stop", methods=["POST"])
def admin_add_stop():
    stop_code = request.form.get("stop_code", "").strip().upper()
    name = request.form.get("name", "").strip()
    latitude = request.form.get("latitude", "").strip()
    longitude = request.form.get("longitude", "").strip()

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO stops (stop_code, name, latitude, longitude) VALUES (?, ?, ?, ?)",
                   (stop_code, name, float(latitude), float(longitude)))
    conn.commit()
    conn.close()
    return admin_page_redirect(f"Saved stop {stop_code}")


@app.route("/admin/delete_stop", methods=["POST"])
def admin_delete_stop():
    stop_code = request.form.get("stop_code", "").strip()
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM stops WHERE stop_code = ?", (stop_code,))
    conn.commit()
    conn.close()
    return admin_page_redirect(f"Deleted stop {stop_code}")


def admin_page_redirect(message):
    from flask import redirect, url_for
    return redirect(url_for("admin_page", message=message))


@app.route("/get_stops", methods=["GET"])
def get_stops():
    """This is what the ESP32 calls (over GSM/GPRS) to fetch the latest stop list."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT stop_code, name, latitude, longitude FROM stops")
    rows = cursor.fetchall()
    conn.close()
    stops = [{"stop_code": r[0], "name": r[1], "latitude": r[2], "longitude": r[3]} for r in rows]
    return jsonify(stops), 200


@app.route("/update_location", methods=["POST"])
def update_location():
    data = request.get_json()
    if not data or "latitude" not in data or "longitude" not in data or "bus_number" not in data:
        return jsonify({"error": "Missing bus_number, latitude, or longitude"}), 400

    bus_number = data["bus_number"]
    latitude = data["latitude"]
    longitude = data["longitude"]
    timestamp = datetime.now().isoformat()
    reached_stop = check_geofence(bus_number, latitude, longitude)

    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    if reached_stop:
        cursor.execute("""
            INSERT OR REPLACE INTO bus_locations (bus_number, latitude, longitude, last_updated, last_stop_reached)
            VALUES (?, ?, ?, ?, ?)
        """, (bus_number, latitude, longitude, timestamp, reached_stop))
    else:
        cursor.execute("""
            INSERT INTO bus_locations (bus_number, latitude, longitude, last_updated, last_stop_reached)
            VALUES (?, ?, ?, ?, NULL)
            ON CONFLICT(bus_number) DO UPDATE SET
                latitude = excluded.latitude, longitude = excluded.longitude, last_updated = excluded.last_updated
        """, (bus_number, latitude, longitude, timestamp))
    conn.commit()
    conn.close()

    return jsonify({"status": "success", "bus_number": bus_number, "latitude": latitude,
                     "longitude": longitude, "timestamp": timestamp, "stop_reached": reached_stop}), 200


@app.route("/current_location/<bus_number>", methods=["GET"])
def current_location(bus_number):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM bus_locations WHERE bus_number = ?", (bus_number,))
    row = cursor.fetchone()
    conn.close()
    if row is None:
        return jsonify({"error": f"No data for bus {bus_number}"}), 404
    return jsonify({"bus_number": row[0], "latitude": row[1], "longitude": row[2],
                     "last_updated": row[3], "last_stop_reached": row[4]}), 200


@app.route("/all_buses", methods=["GET"])
def all_buses():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM bus_locations")
    rows = cursor.fetchall()
    conn.close()
    return jsonify([{"bus_number": r[0], "latitude": r[1], "longitude": r[2],
                      "last_updated": r[3], "last_stop_reached": r[4]} for r in rows]), 200


@app.route("/sms", methods=["POST"])
def sms_reply():
    """This is the webhook Twilio calls whenever someone texts your Twilio number.
    Expects a message body like: FROM S1 TO S2"""
    incoming_msg = request.form.get("Body", "").strip()
    print(f"Received SMS: '{incoming_msg}'")

    resp = MessagingResponse()

    # Parse "FROM <code> TO <code>" - case insensitive
    match = re.match(r"FROM\s+(\S+)\s+TO\s+(\S+)", incoming_msg, re.IGNORECASE)

    if not match:
        resp.message("Sorry, I couldn't understand that. Please text in the format: FROM S1 TO S2")
        return str(resp)

    from_stop = match.group(1).upper()
    to_stop = match.group(2).upper()

    matching_buses = find_matching_buses(from_stop, to_stop)

    if not matching_buses:
        resp.message(f"No bus found running from {from_stop} to {to_stop}. Please check the stop codes.")
        return str(resp)

    reply_lines = []
    for bus_number in matching_buses:
        eta = get_eta_to_stop(bus_number, from_stop)
        if eta is None:
            reply_lines.append(f"Bus {bus_number}: location not available yet")
        else:
            reply_lines.append(f"Bus {bus_number}: ~{eta} min to {from_stop}")

    resp.message("\n".join(reply_lines))
    return str(resp)


if __name__ == "__main__":
    init_db()
    import os
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=True, host="0.0.0.0", port=port)