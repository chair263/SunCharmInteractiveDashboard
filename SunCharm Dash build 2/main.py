"""FleetDash marine dashboard with VRM monitoring and CAN tools."""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import sys
import threading
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, QThread, Signal
from PySide6.QtGui import QCursor, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QDoubleSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEBENGINE_AVAILABLE = True
except ImportError:
    QWebEngineView = None
    WEBENGINE_AVAILABLE = False


APP_NAME = "FleetDash"
PROJECT_DIR = Path(__file__).resolve().parent
MBTILES_PATH = PROJECT_DIR / "Assets" / "osm-2020-02-10-v3.11_england_norfolk.mbtiles"
MAPLIBRE_FILES = {
    "maplibre-gl.js": ("application/javascript; charset=utf-8", PROJECT_DIR / "Assets" / "maplibre-gl.js"),
    "maplibre-gl.css": ("text/css; charset=utf-8", PROJECT_DIR / "Assets" / "maplibre-gl.css"),
}


class MBTilesServer:
    """Serve compressed vector tiles from the bundled MBTiles archive."""

    def __init__(self, path):
        self.path = Path(path)
        self.server = None
        self.thread = None

    def start(self):
        if not self.path.is_file():
            return None
        archive = str(self.path)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    resource = self.path.split("?", 1)[0].strip("/")
                    if resource in MAPLIBRE_FILES:
                        content_type, asset_path = MAPLIBRE_FILES[resource]
                        data = asset_path.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", content_type)
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "public, max-age=86400")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    parts = resource.split("/")
                    if len(parts) != 4 or parts[0] != "tiles" or not parts[3].endswith(".pbf"):
                        self.send_error(404)
                        return
                    zoom, column = int(parts[1]), int(parts[2])
                    row_xyz = int(parts[3][:-4])
                    row_tms = (1 << zoom) - 1 - row_xyz
                    with sqlite3.connect(f"file:{archive}?mode=ro", uri=True, timeout=5) as db:
                        result = db.execute(
                            "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                            (zoom, column, row_tms),
                        ).fetchone()
                    if result is None:
                        self.send_error(404)
                        return
                    data = result[0]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-protobuf")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(data)
                except (ValueError, sqlite3.Error):
                    self.send_error(400)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
REMOTE_CONSOLE_URL = os.environ.get(
    "FLEETDASH_REMOTE_CONSOLE_URL",
    "http://venus.local"
)

BG = "#06111d"
PANEL = "#0b1b2b"
PANEL_LIGHT = "#10263a"
BORDER = "#214563"
TEXT = "#f2f7ff"
MUTED = "#a6bbcf"
BLUE = "#08a8ff"
BLUE_DARK = "#07569a"
GREEN = "#27d49a"
AMBER = "#ffbd4a"
RED = "#ff5d65"


def make_label(text, size=12, color=TEXT, bold=False):
    label = QLabel(text)
    label.setFont(QFont("Arial", size, QFont.Weight.Bold if bold else QFont.Weight.Normal))
    label.setStyleSheet(f"color: {color}; background: transparent;")
    return label


def make_panel(parent=None, radius=12):
    panel = QFrame(parent)
    panel.setObjectName("panel")
    panel.setStyleSheet(
        f"QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; "
        f"border-radius: {radius}px; }}"
    )
    return panel


def make_button(text, selected=False):
    button = QPushButton(text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setMinimumHeight(54)
    button.setStyleSheet(f"""
        QPushButton {{
            color: {TEXT if selected else MUTED};
            background: {BLUE_DARK if selected else PANEL};
            border: 1px solid {BLUE if selected else BORDER};
            border-radius: 10px;
            padding: 8px 12px;
            font-size: 13px;
            font-weight: {'bold' if selected else 'normal'};
        }}
        QPushButton:hover {{
            background: #123957;
            border-color: {BLUE};
            color: white;
        }}
    """)
    return button


class MetricCard(QFrame):
    def __init__(self, heading, value, detail, accent=BLUE, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            f"QFrame {{ background: {PANEL}; border: 1px solid {BORDER}; "
            "border-radius: 12px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(5)
        layout.addWidget(make_label(heading.upper(), 10, MUTED, True))
        self.value_label = make_label(value, 25, accent, True)
        layout.addWidget(self.value_label)
        layout.addWidget(make_label(detail, 10, MUTED))



try:
    import can as python_can
except ImportError:
    python_can = None

import paho.mqtt.client as mqtt


def password_digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class CanReceiver(QThread):
    frame_received = Signal(str, str, str)
    status_changed = Signal(str)

    def __init__(self, interface, channel, bitrate, parent=None):
        super().__init__(parent)
        self.interface = interface
        self.channel = channel
        self.bitrate = bitrate
        self.bus = None
        self._lock = threading.Lock()
        self._stopping = False

    def run(self):
        try:
            self.bus = python_can.Bus(interface=self.interface, channel=self.channel, bitrate=self.bitrate)
            self.status_changed.emit(f"Connected: {self.interface} / {self.channel} at {self.bitrate:,} bit/s")
            while not self._stopping:
                message = self.bus.recv(timeout=0.25)
                if message is not None:
                    data = " ".join(f"{byte:02X}" for byte in message.data)
                    self.frame_received.emit(datetime.now().strftime("%H:%M:%S.%f")[:-3], f"{message.arbitration_id:08X}", data)
        except Exception as exc:
            self.status_changed.emit(f"CAN error: {exc}")
        finally:
            if self.bus is not None:
                self.bus.shutdown()
                self.bus = None
            self.status_changed.emit("Disconnected")

    def send_message(self, arbitration_id, data, extended):
        with self._lock:
            if self.bus is None:
                raise RuntimeError("Connect to a CAN interface before sending.")
            self.bus.send(python_can.Message(arbitration_id=arbitration_id, data=data, is_extended_id=extended))

    def stop(self):
        self._stopping = True
        self.wait(1500)



class VrmPoller(QThread):
    values_received = Signal(float, float, float, float, float, float, float, str)
    status_changed = Signal(str)

    def __init__(self, token, site_id, soc_code="SOC", speed_code="", interval=30, parent=None):
        super().__init__(parent)
        self.token = token.strip()
        self.site_id = site_id.strip()
        self.soc_code = soc_code.strip().lower()
        self.speed_code = speed_code.strip().lower()
        self.interval = max(15, int(interval))
        self._stopping = False

    def run(self):
        url = f"https://vrmapi.victronenergy.com/v2/installations/{self.site_id}/diagnostics?count=1000"
        request = urllib.request.Request(url, headers={"x-authorization": f"Token {self.token}", "Accept": "application/json"})
        while not self._stopping:
            try:
                with urllib.request.urlopen(request, timeout=8) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                records = payload.get("records", [])
                if isinstance(records, dict):
                    records = records.get("data", records)
                    if isinstance(records, dict):
                        records = list(records.values())
                records = [item for item in records if isinstance(item, dict)]
                by_code = {str(item.get("code", "")).lower(): item for item in records}
                soc = self._number(by_code.get(self.soc_code))
                speed_record = by_code.get(self.speed_code) if self.speed_code else None
                if speed_record is None:
                    speed_record = self._find_record(records, ("speed",), require_gps=True)
                latitude_record = by_code.get("lt") or self._find_record(records, ("latitude",), require_gps=True)
                longitude_record = by_code.get("lg") or self._find_record(records, ("longitude",), require_gps=True)
                course_record = self._find_record(records, ("course", "heading"), require_gps=True)
                voltage_record = by_code.get("bv") or self._find_record(records, ("battery voltage",))
                current_record = by_code.get("i") or self._find_record(records, ("battery current",))
                speed = self._number(speed_record)
                latitude = self._number(latitude_record)
                longitude = self._number(longitude_record)
                course = self._number(course_record)
                voltage = self._number(voltage_record)
                current = self._number(current_record)
                found = ", ".join(f"{code}: {item.get('description', '')}".rstrip(": ") for code, item in sorted(by_code.items()))
                self.values_received.emit(soc, speed, latitude, longitude, course, voltage, current, found)
                self.status_changed.emit("VRM connected • updated " + time.strftime("%H:%M:%S"))
            except urllib.error.HTTPError as exc:
                detail = "Unauthorized token or site access" if exc.code in (401, 403) else f"HTTP {exc.code}"
                self.status_changed.emit(f"VRM error: {detail}")
            except Exception as exc:
                self.status_changed.emit(f"VRM error: {exc}")
            for _ in range(self.interval * 10):
                if self._stopping:
                    break
                self.msleep(100)

    @staticmethod
    def _find_record(records, terms, require_gps=False):
        for item in records:
            description = str(item.get("description", "")).lower()
            context = " ".join(str(item.get(key, "")) for key in ("Device", "device", "dbusServiceType", "dbusPath")).lower()
            if any(term in description for term in terms) and (not require_gps or "gps" in context or "ground" in description):
                return item
        return None

    @staticmethod
    def _number(record):
        if not record:
            return float("nan")
        for key in ("rawValue", "formattedValue"):
            value = record.get(key)
            if isinstance(value, (int, float)):
                return float(value)
            if isinstance(value, str):
                match = re.search(r"[-+]?\d+(?:[.,]\d+)?", value)
                if match:
                    try:
                        return float(match.group(0).replace(",", "."))
                    except ValueError:
                        pass
        return float("nan")

    def stop(self):
        self._stopping = True
        self.wait(10000)


class CerboMqttWorker(QThread):
    """Maintain a Victron MQTT subscription and its required keepalive."""
    values_received = Signal(float, float, float, float, float, float, float, str)
    status_changed = Signal(str)

    def __init__(self, host, port, portal_id, parent=None):
        super().__init__(parent)
        self.host = host.strip()
        self.port = int(port)
        self.portal_id = portal_id.strip()
        self.echo_token = secrets.token_hex(8)
        self._stopping = False
        self._values = {"soc": float("nan"), "speed": float("nan"), "lat": float("nan"),
                        "lon": float("nan"), "course": float("nan"), "voltage": float("nan"),
                        "current": float("nan")}
        self._lock = threading.Lock()

    @staticmethod
    def _number(payload):
        try:
            if isinstance(payload, bytes):
                payload = payload.decode("utf-8")
            data = json.loads(payload)
            value = data.get("value") if isinstance(data, dict) else data
            return float(value)
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            return float("nan")

    def run(self):
        if mqtt is None:
            self.status_changed.emit("MQTT unavailable: install paho-mqtt")
            return
        try:
            try:
                client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="sun_charm_dashboard")
            except AttributeError:  # paho-mqtt 1.x
                client = mqtt.Client(client_id="sun_charm_dashboard")

            def on_connect(client, userdata, flags, reason_code, properties=None):
                # Paho 2.x supplies ReasonCode objects; older releases use an int.
                failed = reason_code.is_failure if hasattr(reason_code, "is_failure") else reason_code != 0
                if failed:
                    self.status_changed.emit(f"Cerbo MQTT connection failed: {reason_code}")
                    return
                client.subscribe(f"N/{self.portal_id}/#")
                client.subscribe("suncharm/cerbo/battery/#")
                initial_keepalive = json.dumps({
                    "keepalive-options": [{"full-publish-completed-echo": self.echo_token}]
                })
                client.publish(f"R/{self.portal_id}/keepalive", payload=initial_keepalive, qos=0, retain=False)
                self.status_changed.emit(f"Cerbo MQTT connected to {self.host}")

            def on_disconnect(client, userdata, *args):
                if self._stopping:
                    return
                reason = args[-2] if len(args) >= 2 else (args[-1] if args else "unknown reason")
                self.status_changed.emit(f"Cerbo MQTT connection lost: {reason}")

            def on_message(client, userdata, message):
                if message.topic == f"N/{self.portal_id}/full_publish_completed":
                    try:
                        completion = json.loads(message.payload.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        return
                    if completion.get("full-publish-completed-echo") == self.echo_token:
                        self.status_changed.emit("Cerbo MQTT connected; initial full publish completed")
                    return
                suffix = message.topic.split(f"N/{self.portal_id}/", 1)[-1].lower()
                value = self._number(message.payload)
                if value != value:
                    return
                key = None
                mappings = {
                    "soc": ("/dc/battery/soc", "/battery/soc"),
                    "voltage": ("/dc/battery/voltage", "/battery/voltage"),
                    "current": ("/dc/battery/current", "/battery/current"),
                    "speed": ("/gps/speed", "/speed"),
                    "lat": ("/gps/latitude", "/latitude"),
                    "lon": ("/gps/longitude", "/longitude"),
                    "course": ("/gps/course", "/gps/heading", "/course"),
                }
                for name, endings in mappings.items():
                    if any(suffix.endswith(end) for end in endings):
                        key = name
                        break
                if key:
                    with self._lock:
                        self._values[key] = value
                        v = self._values.copy()
                    self.values_received.emit(v["soc"], v["speed"], v["lat"], v["lon"],
                                              v["course"], v["voltage"], v["current"],
                                              "Victron Cerbo MQTT")

            client.on_connect = on_connect
            client.on_disconnect = on_disconnect
            client.on_message = on_message
            client.connect(self.host, self.port, keepalive=60)
            client.loop_start()
            last_keepalive = time.monotonic()
            while not self._stopping:
                if time.monotonic() - last_keepalive >= 30:
                    client.publish(f"R/{self.portal_id}/keepalive",
                                   payload=json.dumps({"keepalive-options": ["suppress-republish"]}),
                                   qos=0, retain=False)
                    last_keepalive = time.monotonic()
                self.msleep(200)
            client.loop_stop()
            client.disconnect()
            self.status_changed.emit("Cerbo MQTT disconnected")
        except Exception as exc:
            self.status_changed.emit(f"Cerbo MQTT error: {exc}")

    def stop(self):
        self._stopping = True
        self.wait(5000)


class SettingsPasswordOverlay(QWidget):
    """Touch-friendly password keypad drawn inside the dashboard window."""

    password_submitted = Signal(str)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background-color: rgba(3, 9, 16, 252);")

        overlay_layout = QVBoxLayout(self)
        overlay_layout.setContentsMargins(16, 16, 16, 16)
        overlay_layout.addStretch(1)
        centered = QHBoxLayout()
        centered.addStretch(1)

        card = QFrame()
        card.setFixedWidth(380)
        card.setStyleSheet(
            "QFrame { background: #0b1b2b; border: 1px solid #214563; border-radius: 16px; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        heading = make_label("Enter settings password", 17, TEXT, True)
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)

        self.entry = QLineEdit()
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setReadOnly(True)
        self.entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.entry.setMinimumHeight(54)
        self.entry.setStyleSheet(
            "QLineEdit { color: #f2f7ff; background: #06111d; border: 1px solid #214563; "
            "border-radius: 10px; font-size: 24px; padding: 6px; }"
        )
        layout.addWidget(self.entry)

        self.error_label = make_label("", 10, RED, True)
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.error_label)

        keypad = QGridLayout()
        keypad.setSpacing(10)
        for digit in range(1, 10):
            button = self._key_button(str(digit))
            button.clicked.connect(lambda _checked=False, value=str(digit): self._append(value))
            keypad.addWidget(button, (digit - 1) // 3, (digit - 1) % 3)
        clear_button = self._key_button("Clear", smaller=True)
        clear_button.clicked.connect(self.entry.clear)
        keypad.addWidget(clear_button, 3, 0)
        zero_button = self._key_button("0")
        zero_button.clicked.connect(lambda: self._append("0"))
        keypad.addWidget(zero_button, 3, 1)
        backspace_button = self._key_button("⌫", smaller=True)
        backspace_button.setToolTip("Delete the last digit")
        backspace_button.clicked.connect(lambda: self.entry.setText(self.entry.text()[:-1]))
        keypad.addWidget(backspace_button, 3, 2)
        layout.addLayout(keypad)

        actions = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.setMinimumHeight(54)
        cancel.clicked.connect(self.cancelled.emit)
        enter = QPushButton("Enter")
        enter.setMinimumHeight(54)
        enter.setDefault(True)
        enter.setStyleSheet("QPushButton { background: #07569a; color: white; font-weight: bold; }")
        enter.clicked.connect(lambda: self.password_submitted.emit(self.entry.text()))
        actions.addWidget(cancel)
        actions.addWidget(enter)
        layout.addLayout(actions)

        centered.addWidget(card)
        centered.addStretch(1)
        overlay_layout.addLayout(centered)
        overlay_layout.addStretch(1)

    @staticmethod
    def _key_button(text, smaller=False):
        button = QPushButton(text)
        button.setMinimumSize(90, 64)
        button.setStyleSheet(
            "QPushButton { color: #f2f7ff; background: #10263a; border: 1px solid #214563; "
            f"border-radius: 10px; font-size: {'15' if smaller else '24'}px; }}"
            "QPushButton:pressed { background: #07569a; }"
        )
        return button

    def _append(self, value):
        self.error_label.clear()
        self.entry.setText(self.entry.text() + value)

    def show_error(self):
        self.entry.clear()
        self.error_label.setText("Incorrect password. Try again.")


class SettingsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.window = parent
        self.settings = parent.settings
        self.receiver = None
        self.periodic_timer = QTimer(self)
        self.periodic_timer.timeout.connect(self.send_can_message)
        self.setWindowTitle("FleetDash Settings")
        self.resize(760, 600)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        general = QWidget()
        form = QFormLayout(general)
        self.url_edit = QLineEdit(self.settings.value("vrm_url", REMOTE_CONSOLE_URL))
        self.theme_box = QComboBox()
        self.theme_box.addItems(["Ocean", "Teal", "Amber"])
        self.theme_box.setCurrentText(self.settings.value("theme", "Ocean"))
        form.addRow("Cerbo / VRM URL", self.url_edit)
        form.addRow("Colour theme", self.theme_box)
        self.change_password_button = QPushButton("Change settings password…")
        self.change_password_button.clicked.connect(self.change_password)
        form.addRow("Access", self.change_password_button)
        self.exit_button = QPushButton("Exit FleetDash")
        self.exit_button.clicked.connect(self.window.close)
        form.addRow("Application", self.exit_button)
        self.tabs.addTab(general, "General")

        vrm_tab = QWidget()
        vrm_form = QFormLayout(vrm_tab)
        self.site_id_edit = QLineEdit(self.settings.value("vrm_site_id", ""))
        self.api_token_edit = QLineEdit(os.environ.get("FLEETDASH_VRM_TOKEN", ""))
        self.api_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.soc_code_edit = QLineEdit(self.settings.value("vrm_soc_code", "SOC"))
        self.speed_code_edit = QLineEdit(self.settings.value("vrm_speed_code", ""))
        self.speed_code_edit.setPlaceholderText("Leave blank to auto-detect GPS speed")
        self.api_interval = QSpinBox()
        self.api_interval.setRange(15, 3600)
        self.api_interval.setValue(int(self.settings.value("vrm_poll_seconds", 30)))
        vrm_form.addRow("Installation ID", self.site_id_edit)
        vrm_form.addRow("Access token", self.api_token_edit)
        vrm_form.addRow("Battery SOC code", self.soc_code_edit)
        vrm_form.addRow("Speed code", self.speed_code_edit)
        vrm_form.addRow("Refresh interval (seconds)", self.api_interval)
        self.vrm_status = make_label("Token is read from FLEETDASH_VRM_TOKEN and is not saved here.", 9, MUTED)
        self.vrm_status.setWordWrap(True)
        vrm_form.addRow("Status", self.vrm_status)
        self.vrm_start_button = QPushButton("Save and connect to VRM")
        self.vrm_start_button.clicked.connect(self.save_vrm_settings)
        vrm_form.addRow(self.vrm_start_button)
        self.diagnostics_label = QPlainTextEdit()
        self.diagnostics_label.setReadOnly(True)
        self.diagnostics_label.setMaximumHeight(120)
        self.diagnostics_label.setPlaceholderText("Available API diagnostic codes will appear here after a successful connection.")
        vrm_form.addRow("Available codes", self.diagnostics_label)
        self.tabs.addTab(vrm_tab, "VRM API")

        mqtt_tab = QWidget()
        mqtt_form = QFormLayout(mqtt_tab)
        self.mqtt_host_edit = QLineEdit(self.settings.value("mqtt_host", "venus.local"))
        self.mqtt_host_edit.setPlaceholderText("Cerbo IP address or hostname")
        self.mqtt_port = QSpinBox()
        self.mqtt_port.setRange(1, 65535)
        self.mqtt_port.setValue(int(self.settings.value("mqtt_port", 1883)))
        self.mqtt_portal_edit = QLineEdit(self.settings.value("mqtt_portal_id", "c0619abc90ff"))
        self.mqtt_status = make_label("MQTT not connected. Requires paho-mqtt.", 9, MUTED)
        self.mqtt_status.setWordWrap(True)
        mqtt_form.addRow("Cerbo address", self.mqtt_host_edit)
        mqtt_form.addRow("MQTT port", self.mqtt_port)
        mqtt_form.addRow("VRM Portal ID", self.mqtt_portal_edit)
        mqtt_form.addRow("Status", self.mqtt_status)
        mqtt_buttons = QHBoxLayout()
        self.mqtt_save_button = QPushButton("Save settings")
        self.mqtt_save_button.clicked.connect(self.save_mqtt_config)
        self.mqtt_start_button = QPushButton("Connect")
        self.mqtt_start_button.clicked.connect(self.connect_mqtt)
        self.mqtt_disconnect_button = QPushButton("Disconnect")
        self.mqtt_disconnect_button.clicked.connect(self.disconnect_mqtt)
        mqtt_buttons.addWidget(self.mqtt_save_button)
        mqtt_buttons.addWidget(self.mqtt_start_button)
        mqtt_buttons.addWidget(self.mqtt_disconnect_button)
        mqtt_form.addRow(mqtt_buttons)
        mqtt_note = make_label("Subscribes to N/<Portal ID>/# and sends the initial and 30-second keepalive messages. Install paho-mqtt in this Python environment if needed: pip install paho-mqtt", 9, MUTED)
        mqtt_note.setWordWrap(True)
        mqtt_form.addRow(mqtt_note)
        self.tabs.addTab(mqtt_tab, "Cerbo MQTT")

        can_tab = QWidget()
        can_layout = QVBoxLayout(can_tab)
        config = QFormLayout()
        self.port_box = QComboBox()
        self.port_box.setEditable(True)
        self.port_box.addItems(["can0", "can1"])
        self.port_box.setCurrentText(self.settings.value("can_port", "can0"))
        self.bitrate_box = QComboBox()
        for rate in (125000, 250000, 500000, 800000, 1000000):
            self.bitrate_box.addItem(f"{rate:,} bit/s", rate)
        selected_rate = int(self.settings.value("can_bitrate", 250000))
        index = self.bitrate_box.findData(selected_rate)
        self.bitrate_box.setCurrentIndex(max(index, 0))
        config.addRow("SocketCAN port", self.port_box)
        config.addRow("Bus speed", self.bitrate_box)
        can_layout.addLayout(config)
        controls = QHBoxLayout()
        self.connect_button = QPushButton("Connect / monitor")
        self.connect_button.clicked.connect(self.connect_can)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.clicked.connect(self.disconnect_can)
        controls.addWidget(self.connect_button)
        controls.addWidget(self.disconnect_button)
        self.can_status = make_label("CAN disconnected", 10, MUTED)
        controls.addWidget(self.can_status, 1)
        can_layout.addLayout(controls)
        self.frames = QTableWidget(0, 3)
        self.frames.setHorizontalHeaderLabels(["Time", "ID (hex)", "Data (hex)"])
        self.frames.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.frames.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        can_layout.addWidget(self.frames, 1)
        send_form = QFormLayout()
        self.id_edit = QLineEdit("123")
        self.id_edit.setPlaceholderText("e.g. 123 or 18FF50E5")
        self.bytes_edit = QLineEdit("00 00 00 00 00 00 00 00")
        self.bytes_edit.setPlaceholderText("0–8 bytes, e.g. 01 A0 FF")
        self.frequency = QSpinBox()
        self.frequency.setRange(1, 100)
        self.frequency.setValue(1)
        self.extended = QCheckBox("29-bit extended ID")
        send_form.addRow("Message ID (hex)", self.id_edit)
        send_form.addRow("Data bytes (hex)", self.bytes_edit)
        send_form.addRow("Frequency (Hz)", self.frequency)
        can_layout.addLayout(send_form)
        can_layout.addWidget(self.extended)
        send_buttons = QHBoxLayout()
        once = QPushButton("Send once")
        once.clicked.connect(self.send_can_message)
        self.repeat_button = QPushButton("Start periodic send")
        self.repeat_button.clicked.connect(self.toggle_periodic)
        send_buttons.addWidget(once)
        send_buttons.addWidget(self.repeat_button)
        can_layout.addLayout(send_buttons)
        note = make_label("Sending transmits directly on the selected physical bus. Verify the ID and payload before sending.", 9, AMBER)
        note.setWordWrap(True)
        can_layout.addWidget(note)
        self.tabs.addTab(can_tab, "CAN")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Save).clicked.connect(self.save_settings)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)
        if python_can is None:
            self.can_status.setText("Install python-can to use CAN hardware")

    def change_password(self):
        first, ok = QInputDialog.getText(self, "Change password", "New settings password:", QLineEdit.EchoMode.Password)
        if not ok or not first:
            return
        second, ok = QInputDialog.getText(self, "Confirm password", "Enter it again:", QLineEdit.EchoMode.Password)
        if ok and hmac.compare_digest(first, second):
            self.settings.setValue("password_hash", password_digest(first))
            QMessageBox.information(self, "Password updated", "Settings password changed.")
        elif ok:
            QMessageBox.warning(self, "Password mismatch", "The passwords did not match.")

    def save_vrm_settings(self):
        self.settings.setValue("vrm_site_id", self.site_id_edit.text().strip())
        self.settings.setValue("vrm_soc_code", self.soc_code_edit.text().strip() or "SOC")
        self.settings.setValue("vrm_speed_code", self.speed_code_edit.text().strip() or "")
        self.settings.setValue("vrm_poll_seconds", self.api_interval.value())
        self.window.start_vrm(self.api_token_edit.text(), self.site_id_edit.text(), self.soc_code_edit.text(), self.speed_code_edit.text(), self.api_interval.value())

    def save_mqtt_config(self):
        host = self.mqtt_host_edit.text().strip()
        portal_id = self.mqtt_portal_edit.text().strip()
        if not host or not re.fullmatch(r"[A-Za-z0-9_-]{6,32}", portal_id):
            QMessageBox.warning(self, "MQTT settings required", "Enter the Cerbo address and a valid Portal ID.")
            return False
        self.settings.setValue("mqtt_host", host)
        self.settings.setValue("mqtt_port", self.mqtt_port.value())
        self.settings.setValue("mqtt_portal_id", portal_id)
        self.mqtt_status.setText("MQTT settings saved.")
        return True

    def connect_mqtt(self):
        if not self.save_mqtt_config():
            return
        host = self.mqtt_host_edit.text().strip()
        portal_id = self.mqtt_portal_edit.text().strip()
        self.window.start_mqtt(host, self.mqtt_port.value(), portal_id)

    def disconnect_mqtt(self):
        self.window.stop_mqtt()

    def save_settings(self):
        old_url = self.settings.value("vrm_url", REMOTE_CONSOLE_URL)
        new_url = self.url_edit.text().strip()
        if not new_url.startswith(("http://", "https://")):
            QMessageBox.warning(self, "Invalid URL", "Enter a URL beginning with http:// or https://.")
            return
        self.settings.setValue("vrm_url", new_url)
        self.settings.setValue("theme", self.theme_box.currentText())
        self.settings.setValue("can_port", self.port_box.currentText().strip())
        self.settings.setValue("can_bitrate", self.bitrate_box.currentData())
        self.settings.setValue("vrm_site_id", self.site_id_edit.text().strip())
        self.settings.setValue("vrm_soc_code", self.soc_code_edit.text().strip() or "SOC")
        self.settings.setValue("vrm_speed_code", self.speed_code_edit.text().strip() or "")
        self.settings.setValue("vrm_poll_seconds", self.api_interval.value())
        self.settings.setValue("mqtt_host", self.mqtt_host_edit.text().strip())
        self.settings.setValue("mqtt_port", self.mqtt_port.value())
        self.settings.setValue("mqtt_portal_id", self.mqtt_portal_edit.text().strip())
        if old_url != new_url:
            self.window.reload_console(new_url)
        self.window.apply_theme(self.theme_box.currentText())
        QMessageBox.information(self, "Saved", "Settings saved.")

    def connect_can(self):
        if python_can is None:
            QMessageBox.warning(self, "CAN unavailable", "Install python-can and configure SocketCAN on the device.")
            return
        self.disconnect_can()
        self.receiver = CanReceiver("socketcan", self.port_box.currentText().strip(), int(self.bitrate_box.currentData()), self)
        self.receiver.frame_received.connect(self.add_frame)
        self.receiver.status_changed.connect(self.can_status.setText)
        self.receiver.start()

    def disconnect_can(self):
        self.periodic_timer.stop()
        self.repeat_button.setText("Start periodic send")
        if self.receiver is not None:
            self.receiver.stop()
            self.receiver = None

    def add_frame(self, timestamp, arbitration_id, data):
        row = self.frames.rowCount()
        self.frames.insertRow(row)
        for column, value in enumerate((timestamp, arbitration_id, data)):
            self.frames.setItem(row, column, QTableWidgetItem(value))
        if self.frames.rowCount() > 1000:
            self.frames.removeRow(0)
        self.frames.scrollToBottom()

    def parse_message(self):
        raw_id = self.id_edit.text().strip().lower().removeprefix("0x")
        if not raw_id or any(char not in "0123456789abcdef" for char in raw_id):
            raise ValueError("Message ID must be hexadecimal.")
        arbitration_id = int(raw_id, 16)
        maximum = 0x1FFFFFFF if self.extended.isChecked() else 0x7FF
        if arbitration_id > maximum:
            raise ValueError(f"ID exceeds the selected {'29-bit' if self.extended.isChecked() else '11-bit'} range.")
        parts = self.bytes_edit.text().replace(",", " ").split()
        if len(parts) > 8 or any(len(part.removeprefix("0x")) not in (1, 2) or any(c not in "0123456789abcdefABCDEF" for c in part.removeprefix("0x")) for part in parts):
            raise ValueError("Enter up to 8 hexadecimal bytes, separated by spaces.")
        return arbitration_id, bytes(int(part.removeprefix("0x"), 16) for part in parts), self.extended.isChecked()

    def send_can_message(self):
        try:
            if self.receiver is None or not self.receiver.isRunning():
                raise RuntimeError("Connect to a CAN interface first.")
            self.receiver.send_message(*self.parse_message())
        except Exception as exc:
            QMessageBox.warning(self, "CAN send failed", str(exc))

    def toggle_periodic(self):
        if self.periodic_timer.isActive():
            self.periodic_timer.stop()
            self.repeat_button.setText("Start periodic send")
        else:
            try:
                self.parse_message()
                if self.receiver is None or not self.receiver.isRunning():
                    raise RuntimeError("Connect to a CAN interface first.")
            except Exception as exc:
                QMessageBox.warning(self, "Cannot start", str(exc))
                return
            self.periodic_timer.start(max(10, round(1000 / self.frequency.value())))
            self.repeat_button.setText("Stop periodic send")

    def closeEvent(self, event):
        self.disconnect_can()
        super().closeEvent(event)

class FleetDash(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(720, 900)
        self.resize(900, 1200)
        self.settings = __import__("PySide6.QtCore", fromlist=["QSettings"]).QSettings(APP_NAME, APP_NAME)
        self.vrm_worker = None
        self.mqtt_worker = None
        self.map_web = None
        self.map_html = None
        self.settings_password_overlay = None
        self.mbtiles_server = MBTilesServer(MBTILES_PATH)
        self.map_tile_url = self.mbtiles_server.start()
        self.console_web = None
        self.console_loaded = False
        self.console_url_to_load = None
        self.last_vrm_values = None
        self.vrm_status_text = "VRM not connected"
        self.current_page = "map"
        self.switch_names = ["Navigation Lights", "Anchor Light", "Cabin Lights", "Bilge Pump", "Water Pump", "Fridge", "Shore Power"]
        self.switch_buttons = {}
        self.pages = {}

        root = QWidget()
        root.setStyleSheet(f"background: {BG}; color: {TEXT};")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(10)

        # Top status strip
        top = QHBoxLayout()
        settings_button = QPushButton("⚙ Settings")
        settings_button.clicked.connect(self.open_settings)
        top.addWidget(settings_button)
        refresh_button = QPushButton("↻ Refresh pages")
        refresh_button.setToolTip("Reload the map and Cerbo Remote Console")
        refresh_button.clicked.connect(self.refresh_embedded_pages)
        top.addWidget(refresh_button)
        top.addWidget(make_label("FleetDash", 18, TEXT, True))
        top.addStretch()
        self.clock_label = make_label("", 11, MUTED)
        top.addWidget(self.clock_label)
        top.addSpacing(8)
        self.vrm_status_label = make_label("● VRM not connected", 10, AMBER, True)
        top.addWidget(self.vrm_status_label)
        outer.addLayout(top)

        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)
        outer.addWidget(self.content, 1)

        # Floating navigation that appears when the pointer approaches the bottom edge.
        self.nav_panel = QFrame(root)
        self.nav_panel.setObjectName("floatingNav")
        self.nav_panel.setStyleSheet(
            f"QFrame#floatingNav {{ background: {PANEL}; border: 1px solid {BORDER}; "
            "border-radius: 16px; }}"
        )
        nav = QHBoxLayout(self.nav_panel)
        nav.setContentsMargins(10, 8, 10, 8)
        nav.setSpacing(8)
        self.nav_buttons = {}
        for key, title in (
            ("map", "⌖Map"),
            ("console", "▣Cerbo Console"),
            ("switching", "☷Switching"),
        ):
            button = make_button(title, key == "map")
            button.setMinimumHeight(66)
            button.clicked.connect(lambda checked=False, page=key: self.show_page(page))
            self.nav_buttons[key] = button
            nav.addWidget(button, 1)
        self.nav_panel.setFixedSize(390, 88)
        self.nav_panel.hide()
        self._nav_hide_timer = QTimer(self)
        self._nav_hide_timer.setSingleShot(True)
        self._nav_hide_timer.timeout.connect(self.nav_panel.hide)
        self._nav_hover_timer = QTimer(self)
        self._nav_hover_timer.timeout.connect(self.update_floating_nav)
        self._nav_hover_timer.start(100)
        self.position_floating_nav()

        self.pages["map"] = self.build_map_page()
        self.pages["console"] = self.build_console_page()
        self.pages["switching"] = self.build_switching_page()
        self.show_page("map")

        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self.update_clock)
        self.clock_timer.start(1000)
        self.update_clock()
        # VRM's API is cloud-hosted; only start it when the user explicitly
        # chooses Save and connect in Settings.
        mqtt_host = self.settings.value("mqtt_host", "venus.local")
        mqtt_portal_id = self.settings.value("mqtt_portal_id", "c0619abc90ff")
        if mqtt_host and mqtt_portal_id:
            self.start_mqtt(mqtt_host, int(self.settings.value("mqtt_port", 1883)), mqtt_portal_id)

    def closeEvent(self, event):
        if self.vrm_worker is not None:
            self.vrm_worker.stop()
            self.vrm_worker = None
        if self.mqtt_worker is not None:
            self.mqtt_worker.stop()
            self.mqtt_worker = None
        self.mbtiles_server.stop()
        super().closeEvent(event)

    def position_floating_nav(self):
        root = self.centralWidget()
        if root is not None:
            if self.settings_password_overlay is not None:
                self.nav_panel.hide()
                return
            margin = 18
            x = max(margin, (root.width() - self.nav_panel.width()) // 2)
            y = root.height() - self.nav_panel.height() - margin
            self.nav_panel.move(x, y)
            self.nav_panel.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.position_floating_nav()
        if self.settings_password_overlay is not None:
            root = self.centralWidget()
            self.settings_password_overlay.setGeometry(root.rect())
            self.settings_password_overlay.raise_()

    def update_floating_nav(self):
        root = self.centralWidget()
        if root is None:
            return
        if self.settings_password_overlay is not None:
            self.nav_panel.hide()
            return
        pointer = root.mapFromGlobal(QCursor.pos())
        near_bottom = root.rect().contains(pointer) and pointer.y() >= root.height() - 100
        over_nav = self.nav_panel.geometry().contains(pointer)
        if near_bottom or over_nav:
            self._nav_hide_timer.stop()
            if not self.nav_panel.isVisible():
                self.position_floating_nav()
                self.nav_panel.show()
                self.nav_panel.raise_()
        elif self.nav_panel.isVisible() and not self._nav_hide_timer.isActive():
            self._nav_hide_timer.start(700)
    def update_clock(self):
        self.clock_label.setText(datetime.now().strftime("%H:%M  •  %a %d %b"))


    def start_vrm(self, token, site_id, soc_code="SOC", speed_code="", interval=30):
        if not token.strip() or not site_id.strip():
            QMessageBox.warning(self, "VRM setup required", "Enter the installation ID and set FLEETDASH_VRM_TOKEN in the environment.")
            return
        if self.vrm_worker is not None:
            self.vrm_worker.stop()
        self.vrm_worker = VrmPoller(token, site_id, soc_code, speed_code, interval, self)
        self.vrm_worker.values_received.connect(self.update_vrm_values)
        self.vrm_worker.status_changed.connect(self.set_vrm_status)
        self.vrm_worker.start()
        self.vrm_status_text = "Connecting to VRM…"

    def set_vrm_status(self, status):
        self.vrm_status_text = status
        color = GREEN if "connected" in status.lower() else AMBER
        self.vrm_status_label.setText("● " + status)
        self.vrm_status_label.setStyleSheet(f"color: {color}; background: transparent;")
        if status.startswith("VRM error"):
            self.gps_status_label.setText("● GPS • Data unavailable")
            self.gps_status_label.setStyleSheet(f"color: {AMBER}; background: transparent;")
        for dialog in self.findChildren(SettingsDialog):
            dialog.vrm_status.setText(status)
            if "MQTT" in status:
                dialog.mqtt_status.setText(status)

    def start_mqtt(self, host, port, portal_id):
        self.stop_mqtt()
        worker = CerboMqttWorker(host, port, portal_id, self)
        self.mqtt_worker = worker
        worker.values_received.connect(self.update_vrm_values)
        worker.status_changed.connect(
            lambda status, source=worker: self.set_vrm_status(status)
            if self.mqtt_worker is source else None
        )
        self.set_vrm_status(f"Cerbo MQTT connecting to {host}:{port}…")
        worker.start()

    def stop_mqtt(self):
        if self.mqtt_worker is not None:
            worker = self.mqtt_worker
            self.mqtt_worker = None
            worker.stop()
            self.set_vrm_status("Cerbo MQTT disconnected")
    def update_vrm_values(self, soc, speed, latitude, longitude, course, voltage, current, codes):
        incoming = (soc, speed, latitude, longitude, course, voltage, current)
        previous = self.last_vrm_values or (float("nan"),) * len(incoming)
        self.last_vrm_values = tuple(
            value if value == value else old_value
            for value, old_value in zip(incoming, previous)
        )
        soc, speed, latitude, longitude, course, voltage, current = self.last_vrm_values
        self.push_map_values()
        if latitude == latitude and longitude == longitude:
            self.gps_status_label.setText("● GPS • Fix received")
            self.gps_status_label.setStyleSheet(f"color: {GREEN}; background: transparent;")
        for widget in self.findChildren(QPlainTextEdit):
            if widget.isReadOnly() and widget.placeholderText().startswith("Available API diagnostic"):
                widget.setPlainText(codes or "No diagnostic codes returned")

    def push_map_values(self, load_finished=True):
        if not load_finished or self.map_web is None or self.last_vrm_values is None:
            return
        values = self.last_vrm_values
        js_values = ["null" if value != value else str(value) for value in values]
        self.map_web.page().runJavaScript(f"window.setVrmData({','.join(js_values)})")

    def refresh_embedded_pages(self):
        if self.map_web is not None and self.map_html is not None:
            self.map_web.setHtml(self.map_html, QUrl((self.map_tile_url or "https://localhost") + "/"))
        if self.console_web is not None and self.console_loaded:
            self.console_web.reload()

    def open_settings(self):
        if self.settings_password_overlay is not None:
            return
        root = self.centralWidget()
        overlay = SettingsPasswordOverlay(root)
        self.settings_password_overlay = overlay
        overlay.password_submitted.connect(self.check_settings_password)
        overlay.cancelled.connect(self.close_settings_password)
        overlay.setGeometry(root.rect())
        overlay.show()
        overlay.raise_()
        self.nav_panel.hide()

    def check_settings_password(self, password):
        stored = self.settings.value("password_hash") or password_digest("7935")
        if hmac.compare_digest(password_digest(password), stored):
            self.close_settings_password()
            SettingsDialog(self).exec()
            return
        if self.settings_password_overlay is not None:
            self.settings_password_overlay.show_error()

    def close_settings_password(self):
        overlay = self.settings_password_overlay
        if overlay is None:
            return
        self.settings_password_overlay = None
        overlay.hide()
        overlay.deleteLater()

    def apply_theme(self, theme):
        global BLUE
        accents = {"Ocean": "#08a8ff", "Teal": "#20c997", "Amber": "#ffbd4a"}
        BLUE = accents.get(theme, "#08a8ff")
        current = self.current_page
        self.pages = {
            "map": self.build_map_page(),
            "console": self.build_console_page(),
            "switching": self.build_switching_page(),
        }
        self.show_page(current)
    def reload_console(self, url):
        self.pages["console"] = self.build_console_page()
        self.pages["switching"] = self.build_switching_page()
        if self.current_page == "console":
            self.show_page("console")
    def clear_content(self):
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)

    def show_page(self, page):
        self.current_page = page
        self.clear_content()
        self.content_layout.addWidget(self.pages[page])
        if page == "console" and self.console_web is not None and not self.console_loaded:
            self.console_web.setUrl(QUrl(self.console_url_to_load or REMOTE_CONSOLE_URL))
            self.console_loaded = True
        if page == "map" and hasattr(self, "map_web") and self.map_web is not None:
            QTimer.singleShot(250, self.refresh_map_layout)
        for key, button in self.nav_buttons.items():
            button.setStyleSheet(make_button("", key == page).styleSheet())
            labels = {"map": "⌖\nMap", "console": "▣\nCerbo Console", "switching": "☷\nSwitching"}
            button.setText(labels[key])

    def refresh_map_layout(self):
        if self.map_web is not None and self.map_web.isVisible():
            self.map_web.page().runJavaScript("if(window.refreshFleetMap) window.refreshFleetMap();")

    def build_map_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        map_panel = make_panel()
        map_layout = QVBoxLayout(map_panel)
        map_layout.setContentsMargins(8, 8, 8, 8)

        if WEBENGINE_AVAILABLE:
            web = QWebEngineView()
            web.setMinimumHeight(340)
            web.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            html = r"""
            <!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
            <link rel="stylesheet" href="maplibre-gl.css"/>
            <script src="maplibre-gl.js"></script>
            <style>
            html,body,#map{height:100%;margin:0;background:#0b1b2b;overflow:hidden}
            .boat-wrap{width:46px;height:66px;filter:drop-shadow(0 2px 5px #001);transform-origin:50% 50%}
            .boat-wrap svg{display:block;width:100%;height:100%}
            .gauge.position{font-size:12px;min-width:130px}
            .map-hud{position:absolute;z-index:3;top:0;left:0;display:flex;flex-wrap:wrap;gap:8px;max-width:calc(100vw - 150px);pointer-events:none;margin:12px}
            .gauge{min-width:88px;padding:9px 12px;border:1px solid rgba(138,186,255,.38);border-radius:12px;
              background:rgba(6,17,29,.88);box-shadow:0 4px 16px rgba(0,0,0,.28);color:#f2f7ff;
              font:700 18px Arial,sans-serif;backdrop-filter:blur(8px)}
            .gauge small{display:block;margin-bottom:3px;color:#a6bbcf;font-size:10px;letter-spacing:.09em;text-transform:uppercase}
            .gauge .soc{color:#27d49a}.gauge .speed{color:#43cfff}
            .battery-panel{position:absolute;z-index:3;bottom:14px;left:14px;display:flex;gap:8px;padding:9px;border:1px solid rgba(138,186,255,.42);border-radius:16px;
              background:rgba(6,17,29,.9);box-shadow:0 4px 16px rgba(0,0,0,.32);backdrop-filter:blur(8px)}
            .battery-dial{--fill:0%;--dial:#27d49a;width:64px;height:64px;position:relative;display:grid;place-items:center;
              border-radius:50%;background:conic-gradient(var(--dial) var(--fill),rgba(138,186,255,.18) 0)}
            .battery-dial:before{content:"";position:absolute;inset:5px;border-radius:50%;background:#071523;border:1px solid rgba(138,186,255,.25)}
            .battery-center{position:relative;z-index:1;text-align:center;color:#f2f7ff;font:700 12px Arial,sans-serif}
            .battery-center small{display:block;margin-bottom:3px;color:#a6bbcf;font:700 8px Arial,sans-serif;letter-spacing:.08em}
            .recenter{position:absolute;z-index:3;top:14px;right:14px;border:1px solid #08a8ff;border-radius:10px;
              padding:10px 13px;background:rgba(6,17,29,.9);color:#f2f7ff;font:700 12px Arial,sans-serif;
              box-shadow:0 4px 16px rgba(0,0,0,.28);cursor:pointer}
            .recenter:hover{background:#07569a}.recenter.following{border-color:#27d49a}
            </style></head>
            <body>
            <div id="map"></div>
            <div class="map-hud"><div class="gauge"><small>Speed over ground</small><span class="speed" id="speed">--</span></div><div class="gauge"><small>Course</small><span class="speed" id="course">--</span></div><div class="gauge position"><small>Position</small><span id="position">Waiting for GPS</span></div></div>
            <div class="battery-panel"><div class="battery-dial" id="voltageDial" style="--dial:#43cfff"><div class="battery-center"><small>VOLTS</small><span id="batteryVoltage">--</span></div></div><div class="battery-dial" id="currentDial" style="--dial:#ffbd4a"><div class="battery-center"><small>AMPS</small><span id="batteryCurrent">--</span></div></div><div class="battery-dial" id="socDial" style="--dial:#27d49a"><div class="battery-center"><small>SOC</small><span id="batterySoc">--</span></div></div></div>
            <button id="recenter" class="recenter following" type="button">◎ Follow boat</button>
            <script>
            const barnesBrinkcraft=[1.41003,52.71117];
            const norfolkBounds=[[0.15447,52.35478],[1.992789,53.35573]];
            let boatPosition=barnesBrinkcraft;
            let hasGpsFix=false;
            const tileBase='__TILE_SERVER__';
            const map=new maplibregl.Map({container:'map',center:boatPosition,zoom:14,minZoom:8,maxZoom:18,
              maxBounds:norfolkBounds,renderWorldCopies:false,
              style:{version:8,sources:{norfolk:{type:'vector',tiles:[tileBase+'/tiles/{z}/{x}/{y}.pbf'],minzoom:0,maxzoom:14,bounds:[0.15447,52.35478,1.992789,53.35573]}},
              layers:[
                {id:'background',type:'background',paint:{'background-color':'#dce7d6'}},
                {id:'water',type:'fill',source:'norfolk','source-layer':'water',paint:{'fill-color':'#9cc8df'}},
                {id:'waterway',type:'line',source:'norfolk','source-layer':'waterway',paint:{'line-color':'#9cc8df','line-width':1.2}},
                {id:'landcover',type:'fill',source:'norfolk','source-layer':'landcover',paint:{'fill-color':'#d2dfc8','fill-opacity':0.75}},
                {id:'landuse',type:'fill',source:'norfolk','source-layer':'landuse',paint:{'fill-color':'#d8e2cb','fill-opacity':0.65}},
                {id:'building',type:'fill',source:'norfolk','source-layer':'building',minzoom:12,paint:{'fill-color':'#d7d2c7','fill-outline-color':'#c1bcaf'}},
                {id:'roads-casing',type:'line',source:'norfolk','source-layer':'transportation',filter:['in',['get','class'],['literal',['motorway','trunk','primary','secondary']]],paint:{'line-color':'#fff4d6','line-width':['interpolate',['linear'],['zoom'],5,1,12,5]}},
                {id:'roads',type:'line',source:'norfolk','source-layer':'transportation',paint:{'line-color':'#f7f4ec','line-width':['interpolate',['linear'],['zoom'],5,0.35,12,2.2]}}
              ]}});
            map.addControl(new maplibregl.NavigationControl({showCompass:true}),'bottom-right');
            map.addControl(new maplibregl.AttributionControl({customAttribution:'© OpenStreetMap contributors'}),'bottom-right');
            const boatElement=document.createElement('div');boatElement.className='boat-wrap';boatElement.id='boatIcon';
            boatElement.innerHTML='<svg viewBox="0 0 48 72" aria-label="Boat facing north"><path d="M24 2 C17 10 10 25 10 46 C10 58 16 67 24 70 C32 67 38 58 38 46 C38 25 31 10 24 2Z" fill="#08a8ff" stroke="#f2f7ff" stroke-width="3"/><path d="M17 29 L31 29 L34 43 L14 43Z" fill="#dff5ff" stroke="#07569a" stroke-width="2"/><path d="M20 47 L28 47 L28 56 L20 56Z" fill="#07569a"/></svg>';
            const boat=new maplibregl.Marker({element:boatElement,anchor:'center'}).setLngLat(boatPosition).addTo(map);boatElement.style.display='none';
            function setDial(id,value,text,percent){
              if(!Number.isFinite(percent)) return;
              document.getElementById(id).style.setProperty('--fill',Math.max(0,Math.min(100,percent))+"%");
              document.getElementById(text).textContent=value;
            }
            window.setVrmData=function(soc,speed,lat,lon,course,voltage,current){
              if(Number.isFinite(soc)) setDial("socDial",Math.round(soc)+"%","batterySoc",soc);
              if(Number.isFinite(voltage)){
                const nominalMax=voltage<20?16:(voltage<35?32:64);
                setDial("voltageDial",voltage.toFixed(1),"batteryVoltage",(voltage/nominalMax)*100);
              }
              if(Number.isFinite(current)) setDial("currentDial",current.toFixed(1),"batteryCurrent",(Math.abs(current)/200)*100);
              if(Number.isFinite(speed)) document.getElementById("speed").textContent=(speed*2.23694).toFixed(1)+" mph";
              if(Number.isFinite(course)){
                const heading=((course%360)+360)%360;
                document.getElementById("course").textContent=heading.toFixed(0)+"°";
                document.getElementById("boatIcon").style.transform="rotate("+heading+"deg)";
              }
              if(Number.isFinite(lat)&&Number.isFinite(lon)&&Math.abs(lat)<=90&&Math.abs(lon)<=180){
                boatPosition=[lon,lat];
                boat.setLngLat(boatPosition);
                boatElement.style.display='block';
                document.getElementById("position").textContent=lat.toFixed(5)+", "+lon.toFixed(5);
                if(!hasGpsFix){map.jumpTo({center:boatPosition,zoom:13});hasGpsFix=true;}
                else if(following) map.jumpTo({center:boatPosition});
              }
            };
            let following=true;
            const recenter=document.getElementById('recenter');
            function setFollowing(value){
              following=value;
              recenter.classList.toggle('following',following);
              recenter.textContent=following?'◎ Following boat':'◎ Follow boat';
            }
            recenter.addEventListener('click',()=>{setFollowing(true);map.flyTo({center:boatPosition,zoom:Math.max(map.getZoom(),13)});});
            map.on('dragstart',()=>setFollowing(false));
            window.refreshFleetMap=function(){map.resize();};
            setTimeout(()=>map.resize(),250);
            </script></body></html>
            """
            html = html.replace("__TILE_SERVER__", self.map_tile_url or "")
            self.map_web = web
            self.map_html = html
            web.loadFinished.connect(self.push_map_values)
            if self.map_tile_url is None:
                html = html.replace(
                    "<div id=\"map\"></div>",
                    "<div id=\"map\"></div><div style=\"position:absolute;z-index:5;top:45%;left:10%;right:10%;text-align:center;color:white;font:16px Arial\">Norfolk map file is missing from the Assets folder.</div>",
                )
                self.map_html = html
            web.setHtml(self.map_html, QUrl((self.map_tile_url or "https://localhost") + "/"))
            map_layout.addWidget(web, 1)
        else:
            map_layout.addWidget(make_label("Map preview needs PySide6 Qt WebEngine.", 14, MUTED, True))
            map_layout.addWidget(make_label("Install with: pip install PySide6-Addons", 11, MUTED))
            map_layout.addStretch()

        layout.addWidget(map_panel, 1)


        status = make_panel()
        row = QHBoxLayout(status)
        row.setContentsMargins(12, 10, 12, 10)
        self.gps_status_label = make_label("● GPS • Waiting for fix", 10, MUTED, True)
        row.addWidget(self.gps_status_label)
        row.addStretch()
        layout.addWidget(status)
        return page

    def build_switching_page(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        header = make_panel()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 12, 14, 12)
        header_layout.addWidget(make_label("Digital Switching", 18, TEXT, True))
        header_layout.addStretch()
        header_layout.addWidget(make_label("OUTPUTS NOT CONFIGURED", 10, AMBER, True))
        outer.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        contents = QWidget()
        rows = QVBoxLayout(contents)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(8)
        descriptions = {
            "Navigation Lights": "Port and starboard navigation lights",
            "Anchor Light": "Masthead anchor light",
            "Cabin Lights": "Interior cabin lighting",
            "Bilge Pump": "Bilge pump output",
            "Water Pump": "Fresh water pump output",
            "Fridge": "Fridge / freezer output",
            "Shore Power": "Charger / shore power output",
        }
        icons = {"Navigation Lights": "☼", "Anchor Light": "⚓", "Cabin Lights": "☀", "Bilge Pump": "▤", "Water Pump": "◉", "Fridge": "❄", "Shore Power": "ϟ"}
        for name in self.switch_names:
            row = make_panel()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(12, 10, 12, 10)
            row_layout.setSpacing(10)
            icon = QLabel(icons[name])
            icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon.setFixedSize(42, 42)
            icon.setStyleSheet(f"color: {BLUE}; background: {PANEL_LIGHT}; border: 1px solid {BORDER}; border-radius: 21px; font-size: 20px;")
            row_layout.addWidget(icon)
            text_col = QVBoxLayout()
            text_col.addWidget(make_label(name, 12, TEXT, True))
            desc = make_label(descriptions[name], 9, MUTED)
            desc.setWordWrap(True)
            text_col.addWidget(desc)
            row_layout.addLayout(text_col, 1)
            button = QPushButton("—")
            button.setEnabled(False)
            button.setMinimumWidth(88)
            button.setMinimumHeight(40)
            button.setToolTip("Configure a CAN output mapping before enabling this control.")
            button.setStyleSheet(f"color: white; background: {PANEL_LIGHT}; border: 1px solid {BORDER}; border-radius: 20px; padding: 6px 16px; font-size: 12px; font-weight: bold;")
            self.switch_buttons[name] = button
            row_layout.addWidget(button)
            row_layout.addWidget(make_label("Not configured", 9, MUTED))
            rows.addWidget(row)
        rows.addStretch()
        scroll.setWidget(contents)
        outer.addWidget(scroll, 1)
        footer = make_panel()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(12, 10, 12, 10)
        footer_layout.addWidget(make_label("No CAN output mappings are configured. Set them up before enabling controls.", 10, AMBER, True))
        outer.addWidget(footer)
        return page
    def build_console_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header = make_panel()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 12, 14, 12)
        header_layout.addWidget(make_label("Victron Cerbo GX", 17, TEXT, True))
        header_layout.addStretch()
        header_layout.addWidget(make_label("REMOTE CONSOLE", 10, BLUE, True))
        layout.addWidget(header)

        if WEBENGINE_AVAILABLE:
            browser_panel = make_panel()
            browser_layout = QVBoxLayout(browser_panel)
            browser_layout.setContentsMargins(4, 4, 4, 4)
            browser = QWebEngineView()
            self.console_web = browser
            console_url = self.settings.value("vrm_url", REMOTE_CONSOLE_URL)
            self.console_url_to_load = console_url
            self.console_loaded = False
            browser_layout.addWidget(browser)
            layout.addWidget(browser_panel, 1)
            note = make_label(
                f"Console URL: {console_url}",
                9, MUTED
            )
            note.setWordWrap(True)
            layout.addWidget(note)
        else:
            notice = make_panel()
            notice_layout = QVBoxLayout(notice)
            notice_layout.setContentsMargins(18, 18, 18, 18)
            notice_layout.addWidget(make_label("Cerbo Remote Console", 18, TEXT, True))
            notice_layout.addWidget(make_label("Qt WebEngine is not installed.", 12, AMBER))
            notice_layout.addWidget(make_label("Install PySide6-Addons, then set the Remote Console URL.", 11, MUTED))
            notice_layout.addStretch()
            layout.addWidget(notice, 1)
        return page


def main():
    QApplication.setApplicationName(APP_NAME)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = FleetDash()
    window.showFullScreen()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
