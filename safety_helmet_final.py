import csv
import base64
import cv2
import math
import os
import sqlite3
import threading
import time
from datetime import datetime

import board
import lgpio
from smbus2 import SMBus
from adafruit_bme280 import basic as adafruit_bme280
from flask import Flask, jsonify, render_template_string, send_file

# ============================================================
# SMART SAFETY HELMET - COMPLETE DASHBOARD
# Accurate sensor backend + 3D helmet + CSV + SQLite + history
# ============================================================
I2C_BUS = 1
BME_ADDRESS = 0x76
MPU_ADDRESS = 0x68
MAG_ADDRESS = 0x0C

# GPIO assignments — matches the current physical wiring diagram
MQ2_GPIO = 17       # GPIO17, physical Pin 11
MQ3_GPIO = 27       # GPIO27, physical Pin 13
MQ135_GPIO = 22     # GPIO22, physical Pin 15
FLAME_GPIO = 23     # GPIO23, physical Pin 16

BASE_DIR = os.path.expanduser("~/safety_helmet")
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
CSV_FILE = os.path.join(DATA_DIR, "helmet_data.csv")
SQLITE_FILE = os.path.join(DATA_DIR, "helmet_data.db")

app = Flask(__name__)
data_lock = threading.Lock()
stop_event = threading.Event()
CAMERA_INDEX = 0
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 10
camera_lock = threading.Lock()
latest_jpeg = None
last_video_send = 0.0

sensor_data = {
    "timestamp": "", "temperature": None, "pressure": None, "humidity": None,
    "accel_x": None, "accel_y": None, "accel_z": None,
    "gyro_x": None, "gyro_y": None, "gyro_z": None,
    "mag_x": None, "mag_y": None, "mag_z": None,
    "roll": None, "pitch": None, "yaw": None,
    "mq2": 1, "mq135": 1, "mq3": 1, "flame": 1,
    "mq2_status": "NORMAL", "mq135_status": "NORMAL",
    "mq3_status": "NORMAL", "flame_status": "NORMAL",
    "magnetometer": "INITIALIZING", "system": "INITIALIZING",
    "max30100_status": "NOT_AVAILABLE", "heart_rate": None, "spo2": None,
    "i2c_errors": 0, "five_g_forwarding": "disabled", "last_error": ""
}

CSV_FIELDS = list(sensor_data.keys())

# ------------------------- MPU9250 --------------------------
WHO_AM_I = 0x75
PWR_MGMT_1 = 0x6B
ACCEL_CONFIG = 0x1C
GYRO_CONFIG = 0x1B
ACCEL_CONFIG2 = 0x1D
ACCEL_XOUT_H = 0x3B
GYRO_XOUT_H = 0x43
USER_CTRL = 0x6A
INT_PIN_CFG = 0x37

# -------------------------- AK8963 --------------------------
AK_WHO_AM_I = 0x00
AK_ST1 = 0x02
AK_XOUT_L = 0x03
AK_ST2 = 0x09
AK_CNTL1 = 0x0A
AK_ASAX = 0x10
mag_asa = [1.0, 1.0, 1.0]


def signed16(high, low):
    value = (high << 8) | low
    return value - 65536 if value >= 32768 else value


def read_accelerometer(bus):
    v = bus.read_i2c_block_data(MPU_ADDRESS, ACCEL_XOUT_H, 6)
    return (signed16(v[0], v[1]) / 16384.0,
            signed16(v[2], v[3]) / 16384.0,
            signed16(v[4], v[5]) / 16384.0)


def read_gyroscope(bus):
    v = bus.read_i2c_block_data(MPU_ADDRESS, GYRO_XOUT_H, 6)
    return (signed16(v[0], v[1]) / 131.0,
            signed16(v[2], v[3]) / 131.0,
            signed16(v[4], v[5]) / 131.0)


def initialize_magnetometer(bus):
    global mag_asa
    bus.write_byte_data(MPU_ADDRESS, USER_CTRL, 0x00)
    bus.write_byte_data(MPU_ADDRESS, INT_PIN_CFG, 0x02)
    time.sleep(0.10)

    mag_id = bus.read_byte_data(MAG_ADDRESS, AK_WHO_AM_I)
    print(f"AK8963 WHO_AM_I = 0x{mag_id:02X}")
    if mag_id != 0x48:
        raise RuntimeError(f"AK8963 not detected: 0x{mag_id:02X}")

    bus.write_byte_data(MAG_ADDRESS, AK_CNTL1, 0x00)
    time.sleep(0.01)
    bus.write_byte_data(MAG_ADDRESS, AK_CNTL1, 0x0F)
    time.sleep(0.01)
    asa = bus.read_i2c_block_data(MAG_ADDRESS, AK_ASAX, 3)
    mag_asa = [((x - 128) / 256.0) + 1.0 for x in asa]
    bus.write_byte_data(MAG_ADDRESS, AK_CNTL1, 0x00)
    time.sleep(0.01)
    bus.write_byte_data(MAG_ADDRESS, AK_CNTL1, 0x16)
    time.sleep(0.10)


def read_magnetometer(bus):
    st1 = bus.read_byte_data(MAG_ADDRESS, AK_ST1)
    if not (st1 & 0x01):
        return None
    v = bus.read_i2c_block_data(MAG_ADDRESS, AK_XOUT_L, 7)
    if v[6] & 0x08:
        return None
    mx = signed16(v[1], v[0])
    my = signed16(v[3], v[2])
    mz = signed16(v[5], v[4])
    scale = 0.1495
    return (mx * scale * mag_asa[0], my * scale * mag_asa[1], mz * scale * mag_asa[2])


def calculate_orientation(ax, ay, az, mx, my, mz):
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    if norm < 0.05:
        return 0.0, 0.0, 0.0
    ax, ay, az = ax / norm, ay / norm, az / norm
    pitch = math.atan2(-ax, math.sqrt(ay * ay + az * az))
    roll = math.atan2(ay, az)
    mx_c = mx * math.cos(pitch) + mz * math.sin(pitch)
    my_c = (mx * math.sin(roll) * math.sin(pitch)
            + my * math.cos(roll)
            - mz * math.sin(roll) * math.cos(pitch))
    yaw = math.atan2(my_c, mx_c)
    return math.degrees(roll), math.degrees(pitch), math.degrees(yaw) % 360.0


# ---------------------- Data logging -------------------------
def ensure_csv():
    if not os.path.exists(CSV_FILE) or os.path.getsize(CSV_FILE) == 0:
        with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=CSV_FIELDS).writeheader()


def ensure_sqlite():
    with sqlite3.connect(SQLITE_FILE) as db:
        columns = ", ".join(f'"{k}" TEXT' for k in CSV_FIELDS)
        db.execute(f'CREATE TABLE IF NOT EXISTS helmet_data (id INTEGER PRIMARY KEY AUTOINCREMENT, {columns})')
        db.commit()


def log_data(row):
    safe = {k: row.get(k) for k in CSV_FIELDS}
    with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=CSV_FIELDS).writerow(safe)
    with sqlite3.connect(SQLITE_FILE, timeout=5) as db:
        cols = ",".join(f'"{k}"' for k in CSV_FIELDS)
        marks = ",".join("?" for _ in CSV_FIELDS)
        db.execute(f'INSERT INTO helmet_data ({cols}) VALUES ({marks})', [safe[k] for k in CSV_FIELDS])
        db.commit()


def history_rows(limit=120):
    try:
        with sqlite3.connect(SQLITE_FILE) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT * FROM helmet_data ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(r) for r in reversed(rows)]
    except Exception:
        return []


# ---------------------- Hardware setup -----------------------
print("=" * 70)
print("SMART SAFETY HELMET - COMPLETE 3D DASHBOARD")
print("=" * 70)
ensure_csv()
ensure_sqlite()

i2c = board.I2C()
bme = adafruit_bme280.Adafruit_BME280_I2C(i2c, address=BME_ADDRESS)
mpu = SMBus(I2C_BUS)
mpu.write_byte_data(MPU_ADDRESS, PWR_MGMT_1, 0x00)
time.sleep(0.10)
mpu.write_byte_data(MPU_ADDRESS, ACCEL_CONFIG, 0x00)
mpu.write_byte_data(MPU_ADDRESS, GYRO_CONFIG, 0x00)
mpu.write_byte_data(MPU_ADDRESS, ACCEL_CONFIG2, 0x03)
mpu_id = mpu.read_byte_data(MPU_ADDRESS, WHO_AM_I)
print(f"MPU9250 WHO_AM_I: 0x{mpu_id:02X}")

magnetometer_available = False
try:
    initialize_magnetometer(mpu)
    magnetometer_available = True
    print("AK8963 magnetometer: OK")
except Exception as exc:
    print("Magnetometer initialization error:", exc)

chip = lgpio.gpiochip_open(0)
for gpio in (MQ2_GPIO, MQ135_GPIO, FLAME_GPIO, MQ3_GPIO):
    lgpio.gpio_claim_input(chip, gpio, lgpio.SET_PULL_UP)

print("MQ-2     : GPIO17 (Pin 11)")
print("MQ-3     : GPIO27 (Pin 13)")
print("MQ-135   : GPIO22 (Pin 15)")
print("Flame    : GPIO23 (Pin 16)")
print(f"CSV     : {CSV_FILE}")
print(f"SQLite  : {SQLITE_FILE}")


FIVE_G_RECEIVER_URL = "http://10.45.0.1:9000/api/helmet-data"
def forward_sensor_data_to_5g(data):
    import json, urllib.request
    try:
        req=urllib.request.Request(FIVE_G_RECEIVER_URL,data=json.dumps(data,allow_nan=False).encode(),headers={"Content-Type":"application/json"},method="POST")
        with urllib.request.urlopen(req,timeout=3) as r:
            print("[5G] Data transmitted successfully" if r.status==200 else f"[5G HTTP ERROR] {r.status}")
    except Exception as exc: print(f"[5G CONNECTION ERROR] {exc}")

def camera_loop():
    global latest_jpeg
    cam=cv2.VideoCapture(CAMERA_INDEX, cv2.CAP_V4L2)
    cam.set(cv2.CAP_PROP_FRAME_WIDTH,CAMERA_WIDTH); cam.set(cv2.CAP_PROP_FRAME_HEIGHT,CAMERA_HEIGHT); cam.set(cv2.CAP_PROP_FPS,CAMERA_FPS)
    if not cam.isOpened(): print("[CAMERA ERROR] Logitech USB webcam could not be opened"); return
    print("[CAMERA] Logitech USB webcam started")
    while not stop_event.is_set():
        ok,frame=cam.read()
        if ok:
            ok,enc=cv2.imencode('.jpg',frame,[int(cv2.IMWRITE_JPEG_QUALITY),70])
            if ok:
                with camera_lock: latest_jpeg=enc.tobytes()
        time.sleep(0.1)
    cam.release()

@app.route('/video_feed')
def video_feed():
    def gen():
        while not stop_event.is_set():
            with camera_lock: frame=latest_jpeg
            if frame: yield b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'+frame+b'\r\n'
            time.sleep(0.08)
    return app.response_class(gen(),mimetype='multipart/x-mixed-replace; boundary=frame')

def sensor_loop():
    while not stop_event.is_set():
        try:
            temperature = bme.temperature
            pressure = bme.pressure
            humidity = bme.relative_humidity
            ax, ay, az = read_accelerometer(mpu)
            gx, gy, gz = read_gyroscope(mpu)

            mag = read_magnetometer(mpu) if magnetometer_available else None
            if mag is not None:
                mx, my, mz = mag
                roll, pitch, yaw = calculate_orientation(ax, ay, az, mx, my, mz)
                mag_status = "ACTIVE"
            else:
                mx = my = mz = 0.0
                roll = math.degrees(math.atan2(ay, az))
                pitch = math.degrees(math.atan2(-ax, math.sqrt(ay * ay + az * az)))
                yaw = 0.0
                mag_status = "WAITING"

            mq2 = int(lgpio.gpio_read(chip, MQ2_GPIO))
            mq135 = int(lgpio.gpio_read(chip, MQ135_GPIO))
            flame = int(lgpio.gpio_read(chip, FLAME_GPIO))
            mq3 = int(lgpio.gpio_read(chip, MQ3_GPIO))
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            row = {
                "timestamp": timestamp,
                "temperature": round(temperature, 2), "pressure": round(pressure, 2), "humidity": round(humidity, 2),
                "accel_x": round(ax, 3), "accel_y": round(ay, 3), "accel_z": round(az, 3),
                "gyro_x": round(gx, 3), "gyro_y": round(gy, 3), "gyro_z": round(gz, 3),
                "mag_x": round(mx, 2), "mag_y": round(my, 2), "mag_z": round(mz, 2),
                "roll": round(roll, 1), "pitch": round(pitch, 1), "yaw": round(yaw, 1),
                "mq2": mq2, "mq135": mq135, "mq3": mq3, "flame": flame,
                "mq2_status": "DETECTED" if mq2 == 0 else "NORMAL",
                "mq135_status": "DETECTED" if mq135 == 0 else "NORMAL",
                "mq3_status": "DETECTED" if mq3 == 0 else "NORMAL",
                "flame_status": "DETECTED" if flame == 0 else "NORMAL",
                "magnetometer": mag_status, "system": "ONLINE",
                "max30100_status": "NOT_AVAILABLE", "heart_rate": None, "spo2": None,
                "i2c_errors": sensor_data.get("i2c_errors", 0),
                "five_g_forwarding": "disabled", "last_error": ""
            }
            with data_lock:
                sensor_data.update(row)
                snapshot = dict(sensor_data)
            log_data(snapshot)
            packet=dict(snapshot)
            global last_video_send
            now=time.monotonic()
            if now-last_video_send >= 0.5:
                with camera_lock: frame=latest_jpeg
                packet["video_frame_base64"] = base64.b64encode(frame).decode() if frame else None
                last_video_send=now
            else:
                packet["video_frame_base64"] = None
            forward_sensor_data_to_5g(packet)
        except Exception as exc:
            print("Sensor error:", exc)
            with data_lock:
                sensor_data["system"] = "SENSOR ERROR"
                sensor_data["i2c_errors"] = int(sensor_data.get("i2c_errors", 0)) + 1
                sensor_data["last_error"] = str(exc)
        time.sleep(0.10)


HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Smart Safety Helmet</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
<style>
*{box-sizing:border-box}html,body{margin:0;background:#03080e;color:#eaf8ff;font:12px Arial,sans-serif}body{background:radial-gradient(circle at 50% -15%,#12324a 0,#07131e 42%,#02060a 100%)}
.header{height:84px;padding:0 28px;display:flex;align-items:center;justify-content:space-between;background:#030a11;border-bottom:1px solid #164b69}.title{font-size:28px;font-weight:900;letter-spacing:1.5px}.title span{color:#08d9ff}.subtitle{margin-top:5px;color:#7995a6;font-size:12px}.connection{padding:10px 18px;border:1px solid #00ef9b;border-radius:22px;color:#00ef9b;font-weight:800}
.dashboard{max-width:1750px;margin:auto;padding:18px;display:grid;grid-template-columns:300px minmax(500px,1fr) 310px;gap:18px}.card{background:linear-gradient(145deg,#0d2131,#050f18);border:1px solid #164966;border-radius:15px;padding:18px;box-shadow:0 12px 30px #0005}.system{grid-column:1/4;display:flex;justify-content:space-between}.environment{grid-column:1}.model{grid-column:2;grid-row:span 2;min-height:700px;position:relative;overflow:hidden}.orientation{grid-column:3}.motion{grid-column:1}.gas{grid-column:3}.history{grid-column:1/3}.health{grid-column:3}.card-title{color:#0be0ff;font-size:14px;font-weight:900;margin-bottom:15px}.metric{padding:12px 0;border-bottom:1px solid #173648}.metric-name{color:#819aa8;font-size:11px}.metric-value{font-size:27px;font-weight:900;color:#ffd24a;margin-top:4px}.unit{font-size:12px;color:#8ca6b5;font-weight:normal}.angle,.row,.status-row{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid #173648}.angle-value{color:#ffd24a;font-size:24px;font-weight:900}.label{color:#91a8b5}.badge{padding:6px 10px;border-radius:15px;font-weight:900;font-size:10px}.normal{color:#00f29a;border:1px solid #00b978;background:#00f29a12}.alert{color:#ff6268;border:1px solid #ff5555;background:#ff464612;animation:pulse 1s infinite}@keyframes pulse{50%{box-shadow:0 0 18px #ff464677}}.note{color:#708b9a;font-size:10px;line-height:1.5;margin-top:12px}.three{height:610px}.chartbox{height:320px}.download{display:inline-block;margin-top:10px;padding:8px 12px;border:1px solid #24708e;border-radius:7px;color:#fff;text-decoration:none;background:#0b3042}.warning{display:none;grid-column:1/4;padding:14px;background:#4b101c;color:#ffb1ba;border:1px solid #ff405d;border-radius:8px;font-weight:900;font-size:15px}.warning.show{display:block}
@media(max-width:1150px){.dashboard{grid-template-columns:1fr 1fr}.system,.warning{grid-column:1/3}.model{grid-column:1/3;grid-row:auto}.environment,.motion,.history{grid-column:1}.orientation,.gas,.health{grid-column:2}.history{grid-column:1/3}.health{grid-column:1/3}}@media(max-width:700px){.header{height:auto;padding:16px;gap:10px}.title{font-size:20px}.dashboard{display:block}.card,.system,.warning{margin-bottom:16px}.three{height:500px}}
</style></head><body>
<div class="header"><div><div class="title">SMART SAFETY <span>HELMET</span></div><div class="subtitle">Real-time Industrial Safety Monitoring | Raspberry Pi 5</div></div><div id="connection" class="connection">● CONNECTING</div></div>
<div class="dashboard"><div id="warning" class="warning">⚠ HAZARD DETECTED — CHECK THE HELMET ENVIRONMENT</div>
<div class="card system"><div>SYSTEM STATUS: <strong id="system" class="normal">CONNECTING</strong></div><div>LAST UPDATE: <strong id="timestamp">--</strong></div></div>
<div class="card environment"><div class="card-title">ENVIRONMENT — BME280</div><div class="metric"><div class="metric-name">TEMPERATURE</div><div class="metric-value"><span id="temperature">--</span> <span class="unit">°C</span></div></div><div class="metric"><div class="metric-name">PRESSURE</div><div class="metric-value"><span id="pressure">--</span> <span class="unit">hPa</span></div></div><div class="metric"><div class="metric-name">HUMIDITY</div><div class="metric-value"><span id="humidity">--</span> <span class="unit">%</span></div></div></div>
<div class="card camera"><div class="card-title">LIVE USB WEBCAM — LOGITECH</div><img src="/video_feed" style="width:100%;border-radius:10px" alt="Live webcam"></div><div class="card model"><div class="card-title">◈ LIVE 3D HELMET — SENSOR ORIENTATION</div><div class="note">Drag to rotate manually. Scroll to zoom. Model follows roll, pitch and yaw.</div><div id="three" class="three"></div></div>
<div class="card orientation"><div class="card-title">◉ ORIENTATION — LIVE</div><div class="angle"><span>ROLL</span><span class="angle-value"><span id="roll">--</span>°</span></div><div class="angle"><span>PITCH</span><span class="angle-value"><span id="pitch">--</span>°</span></div><div class="angle"><span>YAW</span><span class="angle-value"><span id="yaw">--</span>°</span></div><div class="row"><span>Magnetometer</span><b id="magstatus">--</b></div></div>
<div class="card motion"><div class="card-title">∿ MOTION — MPU9250</div><div class="row"><span>Accel X</span><b id="ax">--</b></div><div class="row"><span>Accel Y</span><b id="ay">--</b></div><div class="row"><span>Accel Z</span><b id="az">--</b></div><div class="row"><span>Gyro X/Y/Z</span><b id="gyro">-- / -- / --</b></div><div class="row"><span>Mag X/Y/Z</span><b id="mag">-- / -- / --</b></div></div>
<div class="card gas"><div class="card-title">♨ GAS & FIRE STATUS</div><div class="status-row"><span>MQ-2</span><span id="mq2" class="badge normal">NORMAL</span></div><div class="status-row"><span>MQ-135</span><span id="mq135" class="badge normal">NORMAL</span></div><div class="status-row"><span>MQ-3</span><span id="mq3" class="badge normal">NORMAL</span></div><div class="status-row"><span>FLAME</span><span id="flame" class="badge normal">NORMAL</span></div><div class="note">Digital threshold status only; not calibrated gas concentration.</div></div>
<div class="card history"><div class="card-title">LIVE SENSOR HISTORY</div><div class="chartbox"><canvas id="historyChart"></canvas></div></div>
<div class="card health"><div class="card-title">SYSTEM HEALTH / DATA</div><div class="row"><span>I²C errors</span><b id="errors">0</b></div><div class="row"><span>CSV logging</span><b>Enabled</b></div><div class="row"><span>SQLite logging</span><b>Enabled</b></div><div class="row"><span>5G forwarding</span><b>Disabled</b></div><div class="row"><span>MAX30100</span><b>NOT_AVAILABLE</b></div><a class="download" href="/download/csv">Download CSV</a> <a class="download" href="/download/sqlite">Download SQLite</a></div>
</div>
<script>
const $=id=>document.getElementById(id);let chart;
function num(v,n=2){return v===null||v===undefined||!Number.isFinite(Number(v))?'--':Number(v).toFixed(n)}
function set(id,v){$(id).textContent=v??'--'}
function badge(id,v){$(id).textContent=v;$(id).className='badge '+(v==='NORMAL'?'normal':'alert')}
function initChart(){chart=new Chart($('historyChart'),{type:'line',data:{labels:[],datasets:[
{label:'Temperature °C',data:[],borderColor:'#ffd24a',pointRadius:0,borderWidth:2},
{label:'Humidity %',data:[],borderColor:'#08d9ff',pointRadius:0,borderWidth:2},
{label:'Roll °',data:[],borderColor:'#ff4f9a',pointRadius:0,borderWidth:2},
{label:'Pitch °',data:[],borderColor:'#b18cff',pointRadius:0,borderWidth:2},
{label:'Yaw °',data:[],borderColor:'#00ef9b',pointRadius:0,borderWidth:2}]},options:{responsive:true,maintainAspectRatio:false,animation:false,plugins:{legend:{labels:{color:'#d7edf7'}}},scales:{x:{ticks:{color:'#7fa6ba',maxTicksLimit:10}},y:{ticks:{color:'#7fa6ba'}}}}})}
const box=$('three'),scene=new THREE.Scene();scene.background=new THREE.Color(0x06121c);const camera=new THREE.PerspectiveCamera(42,1,.1,100);camera.position.set(0,1.2,7.6);const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));box.appendChild(renderer.domElement);scene.add(new THREE.AmbientLight(0xffffff,1.7));const key=new THREE.DirectionalLight(0xffffff,3);key.position.set(4,7,6);scene.add(key);scene.add(new THREE.PointLight(0x008cff,2.7,18));
const helmet=new THREE.Group();const yellow=new THREE.MeshStandardMaterial({color:0xffc21a,metalness:.12,roughness:.24});const dark=new THREE.MeshStandardMaterial({color:0x202a31,metalness:.2,roughness:.65});
const dome=new THREE.Mesh(new THREE.SphereGeometry(2.15,64,32,0,Math.PI*2,0,Math.PI*.62),yellow);dome.scale.set(1,.82,.92);dome.position.y=.65;helmet.add(dome);const brim=new THREE.Mesh(new THREE.CylinderGeometry(2.65,2.45,.18,64),yellow);brim.scale.z=.70;brim.position.y=-.45;helmet.add(brim);const visor=new THREE.Mesh(new THREE.BoxGeometry(2.8,.14,.38),yellow);visor.position.set(0,-.34,1.85);visor.rotation.x=-.08;helmet.add(visor);
for(let i=-2;i<=2;i++){const rib=new THREE.Mesh(new THREE.BoxGeometry(.13,1.55,3.15),yellow);rib.position.set(i*.42,.68,0);rib.rotation.x=Math.PI/2;rib.rotation.z=i*.025;rib.scale.z=.23;helmet.add(rib)}for(const side of[-1,1]){const m=new THREE.Mesh(new THREE.BoxGeometry(.38,.65,.65),dark);m.position.set(side*2,.05,0);helmet.add(m)}const band=new THREE.Mesh(new THREE.TorusGeometry(1.88,.10,18,72),dark);band.rotation.x=Math.PI/2;band.position.y=-.25;band.scale.z=.78;helmet.add(band);const rear=new THREE.Mesh(new THREE.BoxGeometry(.8,.35,.22),dark);rear.position.set(0,0,-1.85);helmet.add(rear);helmet.position.y=.15;scene.add(helmet);
const grid=new THREE.GridHelper(10,20,0x18506b,0x0c2a3a);grid.position.y=-1.33;scene.add(grid);let drag=false,px=0,py=0,manualX=0,manualY=0;renderer.domElement.addEventListener('pointerdown',e=>{drag=true;px=e.clientX;py=e.clientY});window.addEventListener('pointerup',()=>drag=false);window.addEventListener('pointermove',e=>{if(drag){manualY+=(e.clientX-px)*.01;manualX+=(e.clientY-py)*.01;px=e.clientX;py=e.clientY}});renderer.domElement.addEventListener('wheel',e=>{e.preventDefault();camera.position.z=Math.max(3.8,Math.min(12,camera.position.z+e.deltaY*.006))},{passive:false});
let tr=0,tp=0,ty=0,sr=0,sp=0,sy=0;function smooth(a,b,f){let d=b-a;while(d>180)d-=360;while(d<-180)d+=360;return a+d*f}function animate(){requestAnimationFrame(animate);sr+=(tr-sr)*.2;sp+=(tp-sp)*.2;sy=smooth(sy,ty,.2);helmet.rotation.z=THREE.MathUtils.degToRad(sr)+manualX;helmet.rotation.x=THREE.MathUtils.degToRad(sp);helmet.rotation.y=THREE.MathUtils.degToRad(sy)+manualY;renderer.render(scene,camera)}
function resize(){const w=box.clientWidth,h=box.clientHeight;renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix()}addEventListener('resize',resize);resize();animate();
async function update(){try{const response=await fetch('/api/data',{cache:'no-store'});const d=await response.json();$('connection').textContent='● CONNECTED';set('system',d.system);set('timestamp',d.timestamp);set('temperature',num(d.temperature));set('pressure',num(d.pressure));set('humidity',num(d.humidity));set('roll',num(d.roll,1));set('pitch',num(d.pitch,1));set('yaw',num(d.yaw,1));set('magstatus',d.magnetometer);set('ax',num(d.accel_x,3));set('ay',num(d.accel_y,3));set('az',num(d.accel_z,3));set('gyro',[d.gyro_x,d.gyro_y,d.gyro_z].map(v=>num(v,3)).join(' / '));set('mag',[d.mag_x,d.mag_y,d.mag_z].map(v=>num(v,2)).join(' / '));['mq2','mq135','mq3','flame'].forEach(k=>badge(k,d[k+'_status']));$('warning').classList.toggle('show',['mq2','mq135','mq3','flame'].some(k=>d[k+'_status']==='DETECTED'));set('errors',d.i2c_errors||0);tr=Number(d.roll)||0;tp=Number(d.pitch)||0;ty=Number(d.yaw)||0}catch(e){$('connection').textContent='● DISCONNECTED';set('system','CONNECTION ERROR')}}
async function updateHistory(){try{const response=await fetch('/api/history?limit=120',{cache:'no-store'});const rows=await response.json();chart.data.labels=rows.map(r=>(r.timestamp||'').slice(11,19));chart.data.datasets[0].data=rows.map(r=>Number(r.temperature));chart.data.datasets[1].data=rows.map(r=>Number(r.humidity));chart.data.datasets[2].data=rows.map(r=>Number(r.roll));chart.data.datasets[3].data=rows.map(r=>Number(r.pitch));chart.data.datasets[4].data=rows.map(r=>Number(r.yaw));chart.update('none')}catch(e){}}
initChart();update();updateHistory();setInterval(update,200);setInterval(updateHistory,1000);
</script></body></html>'''


@app.route('/')
def index():
    return render_template_string(HTML)


@app.route('/api/data')
def api_data():
    with data_lock:
        return jsonify(dict(sensor_data))


@app.route('/api/history')
def api_history():
    try:
        limit = min(max(int(__import__('flask').request.args.get('limit', 120)), 1), 1000)
    except Exception:
        limit = 120
    return jsonify(history_rows(limit))


@app.route('/api/health')
def api_health():
    with data_lock:
        return jsonify({"system": sensor_data.get("system"), "i2c_errors": sensor_data.get("i2c_errors", 0), "csv": CSV_FILE, "sqlite": SQLITE_FILE})


@app.route('/download/csv')
def download_csv():
    return send_file(CSV_FILE, as_attachment=True, download_name='helmet_data.csv')


@app.route('/download/sqlite')
def download_sqlite():
    return send_file(SQLITE_FILE, as_attachment=True, download_name='helmet_data.db')


if __name__ == '__main__':
    thread = threading.Thread(target=sensor_loop, daemon=True)
    thread.start()
    threading.Thread(target=camera_loop, daemon=True).start()
    print('Dashboard: http://<PI-IP>:5000')
    try:
        app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
    finally:
        stop_event.set()
        try: lgpio.gpiochip_close(chip)
        except Exception: pass
        try: mpu.close()
        except Exception: pass
