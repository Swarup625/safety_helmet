import csv
import json
import math
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CSV_SOURCE = DATA_DIR / "helmet_data.csv"
DOCS_DIR = BASE_DIR / "docs"
API_DIR = DOCS_DIR / "api"

MAX_FRAMES = 250

NUMERIC_FIELDS = {
    "temperature", "pressure", "humidity",
    "accel_x", "accel_y", "accel_z",
    "gyro_x", "gyro_y", "gyro_z",
    "mag_x", "mag_y", "mag_z",
    "roll", "pitch", "yaw",
    "mq2", "mq135", "mq3", "flame", "i2c_errors"
}


def parse_row(raw: dict) -> dict:
    parsed = {}
    for k, v in raw.items():
        if v is None or v == "" or v == "None":
            parsed[k] = None
        elif k in NUMERIC_FIELDS:
            try:
                num = float(v)
                parsed[k] = int(num) if k in {"mq2", "mq135", "mq3", "flame", "i2c_errors"} else round(num, 3)
            except ValueError:
                parsed[k] = None
        else:
            parsed[k] = v
    return parsed


def load_frames() -> list[dict]:
    if CSV_SOURCE.exists() and CSV_SOURCE.stat().st_size > 0:
        with CSV_SOURCE.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        if rows:
            return [parse_row(r) for r in rows[-MAX_FRAMES:]]

    # Fallback synthetic telemetry if data/helmet_data.csv is not present
    frames = []
    for i in range(60):
        t = i * 0.25
        roll = round(14.0 * math.sin(t), 1)
        pitch = round(9.0 * math.cos(t * 0.8), 1)
        yaw = round((i * 6.0) % 360.0, 1)
        frames.append({
            "timestamp": f"2026-11-29 00:00:{i:02d}",
            "temperature": round(28.4 + 0.3 * math.sin(t), 2),
            "pressure": round(1008.2 + 0.2 * math.cos(t), 2),
            "humidity": round(61.5 + 0.8 * math.sin(t * 0.5), 2),
            "accel_x": round(math.sin(math.radians(pitch)), 3),
            "accel_y": round(math.sin(math.radians(roll)), 3),
            "accel_z": 0.98,
            "gyro_x": round(1.2 * math.cos(t), 3),
            "gyro_y": round(-0.9 * math.sin(t), 3),
            "gyro_z": 0.4,
            "mag_x": 24.1, "mag_y": -11.3, "mag_z": 38.7,
            "roll": roll, "pitch": pitch, "yaw": yaw,
            "mq2": 1, "mq135": 1, "mq3": 1, "flame": 1,
            "mq2_status": "NORMAL", "mq135_status": "NORMAL",
            "mq3_status": "NORMAL", "flame_status": "NORMAL",
            "magnetometer": "ACTIVE", "system": "REPLAY (STATIC DEMO)",
            "max30100_status": "NOT_AVAILABLE", "i2c_errors": 0
        })
    return frames


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Smart Safety Helmet — Telemetry Dashboard</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
<style>
*{box-sizing:border-box}html,body{margin:0;background:#03080e;color:#eaf8ff;font:12px Arial,sans-serif}
body{background:radial-gradient(circle at 50% -15%,#12324a 0,#07131e 42%,#02060a 100%)}
.header{min-height:84px;padding:12px 28px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;background:#030a11;border-bottom:1px solid #164b69}
.title{font-size:28px;font-weight:900;letter-spacing:1.5px}.title span{color:#08d9ff}
.subtitle{margin-top:5px;color:#7995a6;font-size:12px}
.controls{display:flex;align-items:center;gap:10px}
.connection{padding:10px 18px;border:1px solid #00ef9b;border-radius:22px;color:#00ef9b;font-weight:800}
.btn{padding:10px 14px;border:1px solid #24708e;border-radius:20px;background:#0b3042;color:#eaf8ff;font-weight:700;cursor:pointer}
.btn:hover{background:#12455e}
.dashboard{max-width:1750px;margin:auto;padding:18px;display:grid;grid-template-columns:300px minmax(500px,1fr) 310px;gap:18px}
.card{background:linear-gradient(145deg,#0d2131,#050f18);border:1px solid #164966;border-radius:15px;padding:18px;box-shadow:0 12px 30px #0005}
.system{grid-column:1/4;display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px}
.environment{grid-column:1}.camera{grid-column:1}.model{grid-column:2;grid-row:span 3;min-height:720px;position:relative;overflow:hidden}
.orientation{grid-column:3}.motion{grid-column:1}.gas{grid-column:3}.history{grid-column:1/3}.health{grid-column:3}
.card-title{color:#0be0ff;font-size:14px;font-weight:900;margin-bottom:15px}
.metric{padding:12px 0;border-bottom:1px solid #173648}.metric-name{color:#819aa8;font-size:11px}
.metric-value{font-size:27px;font-weight:900;color:#ffd24a;margin-top:4px}.unit{font-size:12px;color:#8ca6b5;font-weight:normal}
.angle,.row,.status-row{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid #173648}
.angle-value{color:#ffd24a;font-size:24px;font-weight:900}
.badge{padding:6px 10px;border-radius:15px;font-weight:900;font-size:10px}
.normal{color:#00f29a;border:1px solid #00b978;background:#00f29a12}
.alert{color:#ff6268;border:1px solid #ff5555;background:#ff464612;animation:pulse 1s infinite}
@keyframes pulse{50%{box-shadow:0 0 18px #ff464677}}
.note{color:#708b9a;font-size:11px;line-height:1.5;margin-top:10px}
.cam-placeholder{padding:18px;border:1px dashed #24708e;border-radius:10px;background:#040d15;color:#8ca6b5;line-height:1.6}
.three{height:630px}.chartbox{height:320px}
.download{display:inline-block;margin-top:10px;margin-right:6px;padding:8px 12px;border:1px solid #24708e;border-radius:7px;color:#fff;text-decoration:none;background:#0b3042}
.warning{display:none;grid-column:1/4;padding:14px;background:#4b101c;color:#ffb1ba;border:1px solid #ff405d;border-radius:8px;font-weight:900;font-size:15px}
.warning.show{display:block}
@media(max-width:1150px){
  .dashboard{grid-template-columns:1fr 1fr}
  .system,.warning,.model,.history,.health{grid-column:1/3}
  .model{grid-row:auto}
  .environment,.motion,.camera{grid-column:1}
  .orientation,.gas{grid-column:2}
}
@media(max-width:700px){
  .title{font-size:20px}.dashboard{display:block}.card,.system,.warning{margin-bottom:16px}.three{height:460px}
}
</style></head><body>
<div class="header">
  <div>
    <div class="title">SMART SAFETY <span>HELMET</span></div>
    <div class="subtitle">Industrial Safety Telemetry &amp; 3D Orientation | Raspberry Pi 5 + BME280 + MPU9250</div>
  </div>
  <div class="controls">
    <button id="togglePlay" class="btn" type="button">Pause Replay</button>
    <div id="connection" class="connection">● TELEMETRY REPLAY</div>
  </div>
</div>
<div class="dashboard">
  <div id="warning" class="warning">⚠ HAZARD DETECTED — CHECK THE HELMET ENVIRONMENT</div>
  <div class="card system">
    <div>SYSTEM MODE: <strong id="system" class="normal">TELEMETRY REPLAY</strong></div>
    <div>FRAME: <strong id="frameIdx">--</strong></div>
    <div>RECORDED TIMESTAMP: <strong id="timestamp">--</strong></div>
  </div>
  <div class="card environment">
    <div class="card-title">ENVIRONMENT — BME280</div>
    <div class="metric"><div class="metric-name">TEMPERATURE</div><div class="metric-value"><span id="temperature">--</span> <span class="unit">°C</span></div></div>
    <div class="metric"><div class="metric-name">PRESSURE</div><div class="metric-value"><span id="pressure">--</span> <span class="unit">hPa</span></div></div>
    <div class="metric"><div class="metric-name">HUMIDITY</div><div class="metric-value"><span id="humidity">--</span> <span class="unit">%</span></div></div>
  </div>
  <div class="card camera">
    <div class="card-title">USB WEBCAM — EDGE STREAM</div>
    <div class="cam-placeholder">Live MJPEG feed runs on the local Raspberry Pi 5 server (<code>/video_feed</code>). GitHub Pages displays recorded sensor telemetry playback.</div>
  </div>
  <div class="card model">
    <div class="card-title">◈ LIVE 3D HELMET — SENSOR ORIENTATION</div>
    <div class="note">Drag to rotate manually. Scroll to zoom. Model follows recorded roll, pitch, and yaw.</div>
    <div id="three" class="three"></div>
  </div>
  <div class="card orientation">
    <div class="card-title">◉ ORIENTATION — MPU9250</div>
    <div class="angle"><span>ROLL</span><span class="angle-value"><span id="roll">--</span>°</span></div>
    <div class="angle"><span>PITCH</span><span class="angle-value"><span id="pitch">--</span>°</span></div>
    <div class="angle"><span>YAW</span><span class="angle-value"><span id="yaw">--</span>°</span></div>
    <div class="row"><span>Magnetometer</span><b id="magstatus">--</b></div>
  </div>
  <div class="card motion">
    <div class="card-title">∿ MOTION — 9-AXIS IMU</div>
    <div class="row"><span>Accel X</span><b id="ax">--</b></div>
    <div class="row"><span>Accel Y</span><b id="ay">--</b></div>
    <div class="row"><span>Accel Z</span><b id="az">--</b></div>
    <div class="row"><span>Gyro X/Y/Z</span><b id="gyro">-- / -- / --</b></div>
    <div class="row"><span>Mag X/Y/Z</span><b id="mag">-- / -- / --</b></div>
  </div>
  <div class="card gas">
    <div class="card-title">♨ GAS &amp; FIRE STATUS</div>
    <div class="status-row"><span>MQ-2</span><span id="mq2" class="badge normal">NORMAL</span></div>
    <div class="status-row"><span>MQ-135</span><span id="mq135" class="badge normal">NORMAL</span></div>
    <div class="status-row"><span>MQ-3</span><span id="mq3" class="badge normal">NORMAL</span></div>
    <div class="status-row"><span>FLAME</span><span id="flame" class="badge normal">NORMAL</span></div>
    <div class="note">Digital threshold status only; not calibrated gas concentration.</div>
  </div>
  <div class="card history">
    <div class="card-title">SENSOR TELEMETRY HISTORY</div>
    <div class="chartbox"><canvas id="historyChart"></canvas></div>
  </div>
  <div class="card health">
    <div class="card-title">SYSTEM HEALTH / DATA</div>
    <div class="row"><span>I²C errors</span><b id="errors">0</b></div>
    <div class="row"><span>Deployment</span><b>GitHub Pages (Static)</b></div>
    <div class="row"><span>Edge Backend</span><b>Flask + Raspberry Pi 5</b></div>
    <div class="row"><span>MAX30100</span><b id="max30100">NOT_AVAILABLE</b></div>
    <a class="download" href="./api/helmet_data_sample.csv" download>Download CSV</a>
    <a class="download" href="./api/telemetry.json" download>Download JSON</a>
  </div>
</div>
<script>
const $=id=>document.getElementById(id);
let chart, frames=[], idx=0, playing=true;
function num(v,n=2){return v===null||v===undefined||!Number.isFinite(Number(v))?'--':Number(v).toFixed(n)}
function set(id,v){$(id).textContent=v??'--'}
function badge(id,v){const val=v||'NORMAL';$(id).textContent=val;$(id).className='badge '+(val==='NORMAL'?'normal':'alert')}
function initChart(){
  chart=new Chart($('historyChart'),{
    type:'line',
    data:{labels:[],datasets:[
      {label:'Temperature °C',data:[],borderColor:'#ffd24a',pointRadius:0,borderWidth:2},
      {label:'Humidity %',data:[],borderColor:'#08d9ff',pointRadius:0,borderWidth:2},
      {label:'Roll °',data:[],borderColor:'#ff4f9a',pointRadius:0,borderWidth:2},
      {label:'Pitch °',data:[],borderColor:'#b18cff',pointRadius:0,borderWidth:2},
      {label:'Yaw °',data:[],borderColor:'#00ef9b',pointRadius:0,borderWidth:2}
    ]},
    options:{responsive:true,maintainAspectRatio:false,animation:false,plugins:{legend:{labels:{color:'#d7edf7'}}},scales:{x:{ticks:{color:'#7fa6ba',maxTicksLimit:10}},y:{ticks:{color:'#7fa6ba'}}}}
  });
}
const box=$('three'),scene=new THREE.Scene();scene.background=new THREE.Color(0x06121c);
const camera=new THREE.PerspectiveCamera(42,1,.1,100);camera.position.set(0,1.2,7.6);
const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));box.appendChild(renderer.domElement);
scene.add(new THREE.AmbientLight(0xffffff,1.7));const key=new THREE.DirectionalLight(0xffffff,3);key.position.set(4,7,6);scene.add(key);scene.add(new THREE.PointLight(0x008cff,2.7,18));
const helmet=new THREE.Group();helmet.rotation.order='YXZ';
const yellow=new THREE.MeshStandardMaterial({color:0xffc21a,metalness:.12,roughness:.24});
const dark=new THREE.MeshStandardMaterial({color:0x202a31,metalness:.2,roughness:.65});
const dome=new THREE.Mesh(new THREE.SphereGeometry(2.15,64,32,0,Math.PI*2,0,Math.PI*.62),yellow);dome.scale.set(1,.82,.92);dome.position.y=.65;helmet.add(dome);
const brim=new THREE.Mesh(new THREE.CylinderGeometry(2.65,2.45,.18,64),yellow);brim.scale.z=.70;brim.position.y=-.45;helmet.add(brim);
const visor=new THREE.Mesh(new THREE.BoxGeometry(2.8,.14,.38),yellow);visor.position.set(0,-.34,1.85);visor.rotation.x=-.08;helmet.add(visor);
for(let i=-2;i<=2;i++){const rib=new THREE.Mesh(new THREE.BoxGeometry(.13,1.55,3.15),yellow);rib.position.set(i*.42,.68,0);rib.rotation.x=Math.PI/2;rib.rotation.z=i*.025;rib.scale.z=.23;helmet.add(rib)}
for(const side of[-1,1]){const m=new THREE.Mesh(new THREE.BoxGeometry(.38,.65,.65),dark);m.position.set(side*2,.05,0);helmet.add(m)}
const band=new THREE.Mesh(new THREE.TorusGeometry(1.88,.10,18,72),dark);band.rotation.x=Math.PI/2;band.position.y=-.25;band.scale.z=.78;helmet.add(band);
const rear=new THREE.Mesh(new THREE.BoxGeometry(.8,.35,.22),dark);rear.position.set(0,0,-1.85);helmet.add(rear);
helmet.position.y=.15;scene.add(helmet);
const grid=new THREE.GridHelper(10,20,0x18506b,0x0c2a3a);grid.position.y=-1.33;scene.add(grid);
let drag=false,px=0,py=0,manualX=0,manualY=0;
renderer.domElement.addEventListener('pointerdown',e=>{drag=true;px=e.clientX;py=e.clientY});
window.addEventListener('pointerup',()=>drag=false);
window.addEventListener('pointermove',e=>{if(drag){manualY+=(e.clientX-px)*.01;manualX+=(e.clientY-py)*.01;px=e.clientX;py=e.clientY}});
renderer.domElement.addEventListener('wheel',e=>{e.preventDefault();camera.position.z=Math.max(3.8,Math.min(12,camera.position.z+e.deltaY*.006))},{passive:false});
let tr=0,tp=0,ty=0,sr=0,sp=0,sy=0;
function smooth(a,b,f){let d=b-a;while(d>180)d-=360;while(d<-180)d+=360;return a+d*f}
function animate(){requestAnimationFrame(animate);sr+=(tr-sr)*.2;sp+=(tp-sp)*.2;sy=smooth(sy,ty,.2);helmet.rotation.z=THREE.MathUtils.degToRad(sr);helmet.rotation.x=THREE.MathUtils.degToRad(sp)+manualX;helmet.rotation.y=THREE.MathUtils.degToRad(sy)+manualY;renderer.render(scene,camera)}
function resize(){const w=box.clientWidth,h=box.clientHeight;renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix()}
addEventListener('resize',resize);resize();animate();

function renderFrame(i){
  if(!frames.length)return;
  const d=frames[i];
  set('frameIdx',`${i+1} / ${frames.length}`);
  set('timestamp',d.timestamp);
  set('temperature',num(d.temperature));
  set('pressure',num(d.pressure));
  set('humidity',num(d.humidity));
  set('roll',num(d.roll,1));
  set('pitch',num(d.pitch,1));
  set('yaw',num(d.yaw,1));
  set('magstatus',d.magnetometer||'ACTIVE');
  set('ax',num(d.accel_x,3));set('ay',num(d.accel_y,3));set('az',num(d.accel_z,3));
  set('gyro',[d.gyro_x,d.gyro_y,d.gyro_z].map(v=>num(v,3)).join(' / '));
  set('mag',[d.mag_x,d.mag_y,d.mag_z].map(v=>num(v,2)).join(' / '));
  ['mq2','mq135','mq3','flame'].forEach(k=>badge(k,d[k+'_status']));
  $('warning').classList.toggle('show',['mq2','mq135','mq3','flame'].some(k=>d[k+'_status']==='DETECTED'));
  set('errors',d.i2c_errors||0);
  set('max30100',d.max30100_status||'NOT_AVAILABLE');
  tr=Number(d.roll)||0;tp=Number(d.pitch)||0;ty=Number(d.yaw)||0;

  const start=Math.max(0,i-119);
  const slice=frames.slice(start,i+1);
  chart.data.labels=slice.map(r=>(r.timestamp||'').slice(11,19));
  chart.data.datasets[0].data=slice.map(r=>Number(r.temperature));
  chart.data.datasets[1].data=slice.map(r=>Number(r.humidity));
  chart.data.datasets[2].data=slice.map(r=>Number(r.roll));
  chart.data.datasets[3].data=slice.map(r=>Number(r.pitch));
  chart.data.datasets[4].data=slice.map(r=>Number(r.yaw));
  chart.update('none');
}

$('togglePlay').addEventListener('click',()=>{
  playing=!playing;
  $('togglePlay').textContent=playing?'Pause Replay':'Resume Replay';
  $('connection').textContent=playing?'● TELEMETRY REPLAY':'❚❚ PAUSED';
});

async function boot(){
  initChart();
  const res=await fetch('./api/telemetry.json',{cache:'no-store'});
  frames=await res.json();
  renderFrame(0);
  setInterval(()=>{
    if(!playing||!frames.length)return;
    idx=(idx+1)%frames.length;
    renderFrame(idx);
  },300);
}
boot();
</script></body></html>
"""


def main():
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    API_DIR.mkdir(parents=True, exist_ok=True)

    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    frames = load_frames()
    (API_DIR / "telemetry.json").write_text(json.dumps(frames, indent=2), encoding="utf-8")

    if frames:
        fieldnames = list(frames[0].keys())
        with (API_DIR / "helmet_data_sample.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(frames)

    (DOCS_DIR / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    print(f"Built static GitHub Pages site in: {DOCS_DIR} ({len(frames)} telemetry frames)")


if __name__ == "__main__":
    main()