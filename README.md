# FISHUT

Water-quality monitoring and **individual fish tracking** for fish farms. Water sensors and a tank camera
report around the clock. Staff see each tank's water in plain words, every fish in the tank, and a profile
for each fish: where it swam through the day, how active it was, and whether it behaves differently from
its tankmates (a sign it may be unwell). Analysts can download all water readings and every fish position.

The full problem statement, design, research and roadmap are in **[docs/PLAN.md](docs/PLAN.md)**; every
dataset used for training and testing (source, licence, split, known problems) is in **[docs/DATASETS.md](docs/DATASETS.md)**.

## Status (December 2026)

**The sensor node has been tested on the bench, and simulation defaults to off.** An ESP32 board on USB sends
water temperature, pH, oxygen and turbidity probe voltages, and gyro/accelerometer readings through
`backend/scripts/serial_bridge.py`; a USB camera is shared by the live view and the fish scripts.
The dashboard's **Sensors** page shows every sensor live. Start everything with `.\run.ps1`.

- Previously verified: temperature, turbidity and dissolved oxygen voltage, MPU6500 gyro and accelerometer, camera.
- The pH channel previously saturated or gave an implausible signal; check wiring and calibrate.
- The tank has three grey fish and one orange fish, with a fixed overhead camera.
- Next: verify persistent identities, probe calibration and species with the physical tank. Go-live steps:
  [docs/PLAN.md §10](docs/PLAN.md#10-going-live-with-the-connected-hardware-3-dec-2026).

- Software: readings API with quality checks and alerts, MQTT for ESP32 gateways, PostgreSQL,
  operator login, audit log, CSV import/export, and a dashboard for phones to wide screens. The
  dashboard covers water, every fish, camera activity, a "Tonight" low-oxygen warning and a
  photo check for disease.
- Models on public data:

  | Model | Result |
  |---|---|
  | Disease CNN, 7 classes | 92.8% |
  | YOLO fish detector | IDF1 76% (OpenCV: 58%) |
  | Low-oxygen early warning, 3 h ahead | warns before 92% of crash hours |

  The numbers come from web photos, lab zebrafish and a US lake, not this farm.

**Left (needs the farm or the team):**
- Check the pH channel and calibrate oxygen, pH and turbidity with reference measurements.
- Configure and test an SMS / phone provider through the critical-alert webhook.
- Retrain the models on the farm's own labelled photos, video and sensor data.
- Confirm the alert limits per species.
- HTTPS / TLS and a security review.

Details: [docs/PLAN.md §7 and §9](docs/PLAN.md#7-roadmap).

## What's in the repo

| Folder | What it is |
|---|---|
| `backend/` | FastAPI + SQLAlchemy + Alembic: readings ingestion, quality checks, alerts, dawn-oxygen forecast, fish behaviour and health, login, CSV import/export, simulator, MQTT bridge (`scripts/mqtt_bridge.py`), USB serial bridge for the ESP32 board (`scripts/serial_bridge.py`) and a fake ESP32 (`scripts/fake_esp32.py`) |
| `run.ps1` | One command that starts the live system: API, camera stream, ESP32 bridge and dashboard |
| `frontend/` | React + Vite dashboard: tank page (live tiles, alerts, live camera, fish), Sensors page (live readings and probe volts for calibration), fish profiles with a photo check, data download |
| `ml/` | Camera stream (one camera shared by everything), fish tracker (OpenCV or YOLO + ByteTrack), activity meter, disease models (Random Forest, CNN), low-oxygen early warning, benchmarks, Docker image |
| `mqtt/` | Mosquitto broker config |
| `docker-compose.yml` | PostgreSQL, API + dashboard, MQTT broker and bridge; photo checker with `--profile ml` |
| `docs/` | `PLAN.md` (plan, roadmap, done vs left), `FISH_VISION_PLAN.md` (fish detection, species, tags), `DATASETS.md` (every dataset) |

Measured: **dissolved oxygen**, temperature, pH, turbidity, plus camera-based fish activity and surface
activity. TDS is not used.

## Run everything: one command

With the ESP32 board and the USB camera plugged in, from the repo root:

```powershell
.\run.ps1
```

It installs what is missing, then starts everything:

1. **Python 3.11+ and a compatible Node.js release** (20.19+ on Node 20, 22.13+ on Node 22,
   or 23.5+). The launcher offers to install missing runtimes with `winget`.
2. **Packages** for the selected features. The camera uses OpenCV, and `-Fish` also installs the
   ML packages and PyTorch. The dashboard dependencies install from its npm lockfile.
3. **ESP32 discovery** checks for one recognized USB-serial adapter. If discovery is inconclusive,
   the launcher prints the available COM ports and continues. Use `-ListPorts` to inspect ports
   without starting anything, or `-Port COM5` to select a port explicitly. If Windows sees a
   CP210x adapter without a COM port, normal startup offers to install the official Silicon Labs
   driver. Run `.\run.ps1 -InstallCp210xDriver -ListPorts` to install it and list ports without
   starting the aquarium services. Windows prompts for administrator approval.
4. **Database** migrations and live tank registration. The launcher uses live mode.
5. One window each for the enabled services. The **Sensors** page opens at http://localhost:5173
   once the API and dashboard respond.

Close a service window to stop that part. If you change the camera index, COM port, or tank, close
the affected service windows before relaunching so they pick up the new settings.

| Option | Default | Meaning |
|---|---|---|
| `-Port` | `auto` | ESP32 serial port, such as `COM5`. Use `none` to skip the bridge. |
| `-ListPorts` | off | Show available COM ports and recognized USB-serial adapters, then exit. |
| `-InstallCp210xDriver` | off | Download and install the Silicon Labs CP210x driver with Windows administrator approval. |
| `-Camera` | `1` | USB tank camera index. Index 0 is usually the laptop's own camera. |
| `-ProbeCameras` | off | Preview camera indexes without starting the services. Press N for the next camera or Q to quit. |
| `-CameraBackend` | `auto` | OpenCV capture backend. Try `dshow` or `msmf` if the wrong camera opens. Use the same backend for the probe and live stream. |
| `-NoCamera` | off | Skip the camera while allowing the serial bridge to run. |
| `-Tank` | `tank-1` | Live tank ID to register and monitor, up to 19 letters, digits, underscores or hyphens. |
| `-Every` | `5` | Seconds per stored board reading. Use 60 after calibration. |
| `-Fish`, `-MaxFish` | off, 4 | Enable fish tracking and set the maximum fish count. |
| `-Overhead` | off | Use the fixed overhead tracker. It previews until a background calibration is present. |
| `-DashboardOnly` | off | Start the API and dashboard without hardware. |
| `-NoBrowser` | off | Print the Sensors URL without opening a browser. |
| `-Water` | `0.02,0.04,0.90,0.84` | Left, top, right and bottom fractions in the raw front-glass camera view. |
| `-Upright` | off | Use if the USB camera is mounted right side up. |

Close the Windows Camera app first: only one program can use a camera. If PowerShell blocks
scripts on a PC: `powershell -ExecutionPolicy Bypass -File run.ps1`.

## Run it with Docker (server, no sensors)

```bash
docker compose up -d --build                 # http://127.0.0.1:8000 (dashboard + API, API docs at /docs)
docker compose --profile ml up -d --build    # also the photo checker (needs a trained CNN, see below)
```

This starts PostgreSQL, the API serving the built dashboard (migrations and the seed run on start;
`SIMULATION_MODE=true` gives the demo tanks), the MQTT broker on port 1883 and the bridge. Data is kept in the `pgdata` volume.

## Run it locally (development)

You need Python 3.11+ and Node 20+. Without `DATABASE_URL` the backend uses a local SQLite file.

```powershell
# 1. Backend  (http://127.0.0.1:8000, API docs at /docs)
cd backend
python -m pip install -r requirements.txt
copy ..\.env.example ..\.env          # optional: defaults work for local dev
python -m alembic upgrade head
python scripts/seed.py                # registers tank-1 (with SIMULATION_MODE=true: 2 demo tanks, SIMULATED data)
python -m uvicorn app.main:app --reload

# 2. Dashboard  (http://localhost:5173), in a second terminal
cd frontend
npm install
npm run dev
```

Simulation is off by default: the seed registers the real tank (`tank-1`) and writes no data. For a
demo, set `SIMULATION_MODE=true` on an empty database. The seed then creates two demo tanks with
simulated history, the dashboard shows a "Demo data" banner, and **Update demo data to now** fills in
simulated readings and fish movements. Never mix the two in one database.

## Run it live (real sensors and camera)

`.\run.ps1` (above) starts these for you. By hand, one per terminal from the repo root (on the bench
PC the ESP32 is COM5 and the USB camera is index 1):

```powershell
cd backend; python -m uvicorn app.main:app                               # API, http://127.0.0.1:8000
cd backend; python scripts/serial_bridge.py --port COM5 --tank tank-1 --every 5   # ESP32 board; 5 s while checking and calibrating, 60 s (default) after
python ml/camera_stream.py --source 1 --tank tank-1                      # shares the camera: http://127.0.0.1:8081/tank-1.mjpg
python ml/fish_activity.py --source http://127.0.0.1:8081/tank-1.mjpg --roi 0,45,385,350 --tank tank-1 --api http://127.0.0.1:8000
python ml/track_fish.py --source http://127.0.0.1:8081/tank-1.mjpg --roi 0,45,385,350 --tank tank-1 --max-fish 1 --api http://127.0.0.1:8000
cd frontend; npm run dev                                                 # dashboard, http://localhost:5173
```

**Sensors** (top right of the dashboard) lists every sensor with its newest reading, the probe volts
for pH and turbidity, their range over the last 5 minutes and whether data is arriving; it updates
every 3 s. Its **Sensor setup** section lists every line the board prints and which measurement it
feeds (map a new probe there, e.g. oxygen, with no code change), and calibrates pH and turbidity:
probe in a reference solution, wait for the volts to settle, **Add point**, repeat, **Save
calibration**. It applies to the next reading, with no restart; the history is kept and the volts
of every reading are stored, so old readings can be recalculated. The tank page's tiles update every 5 s.

`camera_stream.py` owns the camera and serves it as MJPEG: the tank page shows it live, and both
fish scripts read it as their source. To check what OpenCV detects, run the tracker without `--api` and with `--preview-port 8082`, then
open `http://127.0.0.1:8082/tank-1.mjpg`: every detected fish is circled and numbered, nothing is stored.

`--roi x,y,w,h` crops the frame to the water, so movement on
the desk beside the tank isn't counted; redraw it whenever the camera moves. `--max-fish` is the
number of fish in the tank.

If you have an older `aquarium.db` (Phase 1 TDS sensors, or the `pond-a` / `nursery-b` demo tanks), delete or
rename it before running `alembic upgrade head` and the seed.

## Tracking individual fish

For the fixed four-fish overhead tank, use `run.ps1 -Fish -Overhead`. To calibrate the background
from a steady recording of the installed camera, run `python ml/top_calibration.py path/to/recording.mp4`.
The resulting `ml/models/top_background.npz` remains local. A small learned appearance baseline
is included in `ml/assets/top_appearance.npz`. The tracker uses body shape, colour, appearance and
motion continuity to reject bubbles, glare and shadows and match visible fish.
The annotated local preview is at `http://127.0.0.1:8082/tank-1.mjpg`.
The water boundary assumes a fixed camera. Fish hidden by glare or other fish can be missed,
and a mirror image inside the boundary may still be counted. The activity meter measures motion separately.

For the Fedora Quick Tunnel setup, run `node sensor-node.mjs` from the Windows project root
instead of starting the local backend. This uses the existing Python and frontend dependencies.
The relay reads `relay.pem` and `relay.json` from the private directory specified by `FISHUT_CONFIG`
(default `data/camera_check`). The JSON contains the tunnel hostname and a base64 RSA-OAEP SHA256
sealed JSON payload with `token` and `device`. Replace it when the tunnel changes.
Use `http://127.0.0.1:5173` for the local dashboard. Video stays local.
Set `FISHUT_PORT` to the ESP32 COM port to start the serial bridge as well.

Use `node sensor-node.mjs --dashboard-only` without hardware. Set `FISHUT_CAMERA` to change the
USB camera index. The node retries failed workers and tunnel connections. It skips position uploads
until the overhead background calibration exists. Track 4 is reserved for orange and the other
three slots are for grey fish. Hidden positions are withheld; grey IDs can still change after a
long overlap or restart. The fish dashboard uses tank width for overhead positions and suppresses
depth-dependent metrics. Older generic camera records retain their original side-view interpretation.
Enter actual tank dimensions and operator-confirmed species in the dashboard.

To build the Windows owner setup ZIP, run `python setup/build_owner_zip.py` from the repository.
It requires the current private relay files under `data/camera_check/` and the fixed-camera
calibration at `ml/models/top_background.npz`. The ZIP is written to the ignored `data/` directory.
Share it privately with the tank owner, who can extract it and double-click `Start-FISHUT.cmd`.
`Check-Connection.cmd` checks Fedora and the hosted API without starting hardware.

### Hosted dashboard (Vercel)

The `frontend/` directory is deployable as a Vercel Vite project. Set the production environment
variables `FISHUT_TUNNEL_HOST` (the current Quick Tunnel hostname) and `FISHUT_TUNNEL_TOKEN`
(the existing private tunnel credential) in Vercel, then deploy. The server-side API function
authenticates aquarium requests against Fedora's existing operator account and returns an HTTPS
session cookie. The frontend does not receive the tunnel credential. Live video remains available
on the aquarium computer through the local sensor node.

If the Fedora Quick Tunnel restarts with a new hostname, update `FISHUT_TUNNEL_HOST` in Vercel
and redeploy the frontend. The Vercel dashboard URL remains the same. To check the API proxy
locally, run `node --test frontend/test/proxy.test.mjs`.

**Phone alerts.** Sign in on the hosted dashboard and choose Enable notifications, grant permission,
and choose Send test. On iPhone, add the dashboard to the Home Screen and open it there before enabling.
Each subscribed device receives new warning and critical alert records through browser push. The
backend must have persistent VAPID public/private keys configured and a single running
`python -m scripts.alert_worker` process. Private keys stay on Fedora; the public key is served to
signed-in browsers. Subscriptions and delivery records are stored in the existing database.

The following commands describe the original motion-based mode.

The tank camera watches the tank from the side. `ml/track_fish.py` finds every fish with OpenCV, follows
it from frame to frame with ByteTrack (Roboflow `trackers` library), keeps one id per fish through short
hides and crossings, and posts each fish's position every few seconds:

```powershell
# photo of the EMPTY tank from the same camera makes resting fish visible (recommended)
python ml/track_fish.py --source tank.mp4 --start 2026-11-19T06:00:00Z --tank tank-a --max-fish 12 `
    --background empty_tank.jpg --api http://127.0.0.1:8000 --csv tracks.csv
python ml/track_fish.py --source 0 --tank tank-a --max-fish 12 --background empty_tank.jpg --api http://127.0.0.1:8000
```

From those positions the server works out, per fish and per day: distance swum, time moving, time at
the surface and on the bottom, distance to the nearest fish, favourite area, size, and activity by
hour. **Health is judged by comparing each fish with its tankmates on the same day**, so it works for
any species without tuning: much less active, resting on the bottom, staying at the surface, keeping
apart from the group, or not seen for 2 hours. Each finding comes with a plain-language suggestion.
It is a prompt to look at the fish, not a diagnosis.

With trained YOLO weights, add `--yolo path/to/weights.pt` to detect fish with YOLO instead of the
background difference. On a zebrafish benchmark this separates touching fish and raises IDF1 from 58% to
76% (`ml/README.md`). The weights in this repo's results are trained on non-commercial lab data, so a
farm detector needs boxes drawn on the farm's own video.

Known limit: when two similar fish cross, the tracker can swap their ids. If identity must be
guaranteed all day, run [TRex](https://trex.run) or [idtracker.ai](https://idtracker.ai) on the video
and post their per-fish trajectories to the same endpoint (below).

## Getting data out (for analysts)

Use the **Download data** panel in the dashboard, or call the API directly:

```
GET /export/readings.csv?tank_id=tank-a&start=2026-11-12T00:00:00Z&layout=wide&valid_only=true
GET /export/fish-positions.csv?tank_id=tank-a&start=2026-11-19T00:00:00Z
```

`fish-positions.csv` has one row per fish per sample: time, fish, `x`/`y` (0 to 1; `y` 0 = surface),
the same in cm, and body length.

- `layout=wide`: one row per tank and time, with a column per measurement. Best for comparing oxygen
  with fish behaviour.
- `layout=long`: one row per reading, including `quality_status` and `source`.
- Filters: `tank_id` and `metric` (both repeatable), `start`, `end`, `valid_only`.

```python
import pandas as pd
df = pd.read_csv("http://127.0.0.1:8000/export/readings.csv?layout=wide&valid_only=true", parse_dates=["observed_at"])
df.groupby("tank_name")[["dissolved_oxygen", "surface_activity"]].corr()
```

Other read endpoints: `GET /tanks`, `/tanks/{id}/sensors`, `/tanks/{id}/thresholds`,
`/readings?tank_id=&metric=&start=&end=`, `/alerts?tank_id=&status=`,
`/tanks/{id}/fish?day=YYYY-MM-DD` (every fish with behaviour and health),
`/fish/{id}?day=` (one fish with its route, favourite spots and hourly activity).

## Sending data in (devices)

```http
POST /readings
X-Device-Key: <DEVICE_API_KEY>
{"sensor_id": "tank-a-dissolved_oxygen", "value": 6.4, "observed_at": "2026-11-19T00:10:00Z"}

POST /tanks/tank-a/fish-positions
X-Device-Key: <DEVICE_API_KEY>
{"positions": [{"track_key": "7", "observed_at": "2026-11-19T00:10:00Z", "x": 0.42, "y": 0.18, "size": 0.07}]}
```

A new `track_key` becomes a new fish (named "Fish N"; staff can rename it, add notes, or mark it removed).

The server fills in tank, metric and unit from the registered sensor. It also marks out-of-range values
as invalid, rejects duplicates (409) and opens or resolves alerts. To bulk-load history, use
`POST /imports/preview` and then `/imports/commit` while logged in as an operator (session cookie).

**Over MQTT (ESP32 gateways).** `docker compose up` also starts a Mosquitto broker on port 1883 and
`scripts/mqtt_bridge.py`, which stores each message through `POST /readings`. A device logs in with
`MQTT_USER` / `MQTT_PASSWORD` and publishes one reading, or a JSON list of them, in the same JSON as
above, with QoS 1, to `fishut/readings/<device>`. Nothing is lost if the API is down: the bridge
acknowledges a message only after the API has stored it. To try it without hardware:

```powershell
docker compose run --rm --no-deps mqtt-bridge python scripts/fake_esp32.py --tank tank-a --every 60
```

**Over USB serial (the ESP32 board plugged into the PC).** The board prints a text block about every
2 s of "Label: number" lines. `scripts/serial_bridge.py` reads them, averages each window and stores
them through `POST /readings` (`run.ps1` starts it):

```powershell
cd backend
python scripts/serial_bridge.py --port COM5 --tank tank-1 --every 5
```

Which line feeds which sensor, and the calibrations, come from the dashboard's **Sensor setup**: the
bridge reads the mapping every window and sends mapped lines as raw values, and the server makes
the measurement (with the latest calibration for probe volts). It also reports every line it saw,
for the Sensor setup's list. It computes the sensor box's turn rate and acceleration itself from the
three axis lines. Until pH and turbidity are calibrated, their readings carry only the probe volts
(`raw_value`). DS18B20 error values (−127, 85) and the board's boot messages are dropped.

## Camera and ML (`ml/`)

Install with `python -m pip install -r ml/requirements.txt` plus CPU PyTorch, or use the Docker image
(`docker build -t fishut-ml ml`; see [ml/README.md](ml/README.md)).

```powershell
# Fish behaviour from a fixed tank camera (OpenCV), posted to the dashboard.
# On the bench PC the USB tank camera is index 1 (0 is the laptop's own camera):
python ml/fish_activity.py --source 1 --tank tank-1 --api http://127.0.0.1:8000
python ml/fish_activity.py --source tank.mp4 --start 2026-11-19T05:00:00Z --csv activity.csv

# Fish-disease models (download the Kaggle images automatically, no login needed):
python ml/train_disease_classifier.py   # SVM vs Random Forest vs Logistic Regression
python ml/train_disease_cnn.py          # CNN (MobileNetV3), ~30 min on a 4-core CPU
python ml/predict_disease.py photo.jpg

# Early warning of low oxygen (3 h ahead), on real calibrated monitor data from USGS (public domain):
python ml/fetch_usgs.py --site 421401121480900
python ml/train_water_model.py --csv data/usgs/421401121480900.csv

# YOLO fish detector, then score it against the OpenCV detector on unseen fish:
python ml/train_fish_detector.py
python ml/benchmark_tracker.py --seq ZebraFish-02 --yolo ml/models/fish_yolo.pt
```

The disease CNN scores **92.8% over 7 classes** (random guessing: 14%) on test photos that never
appear in training; results for every model are in [ml/README.md](ml/README.md). These are web photos,
so treat any prediction as a hint to inspect a fish, not a diagnosis
([docs/PLAN.md §6](docs/PLAN.md#6-disease-model)).

**Photo check on the dashboard.** With a trained CNN, `docker compose --profile ml up` also starts
`ml/disease_service.py`. Logged-in staff can then take or upload a photo on a fish's page and see the
three most likely conditions.

## Tests

```powershell
cd backend; python -m pytest -q     # API, alerts, forecast, bridges, photo check, fish behaviour + health
cd ..; python -m pytest -q ml       # tracker, activity meter, camera stream, data splits and model labels
cd frontend; npm run build          # type-check and build

# Score the fish tracker on real zebrafish with hand-labelled identities (3D-ZeF20, front camera).
# Downloads ~0.5 GB of one sequence into data/zef/. Data is CC BY-NC-SA: internal testing only.
python ml/benchmark_tracker.py --seq ZebraFish-02
```

The ML tests also run in the Docker image:
`docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/work:z" fishut-ml python -m pytest -q ml`.

## Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./aquarium.db` | Use `postgresql+psycopg://...` in production |
| `SIMULATION_MODE` | `false` | `true` = demo tanks with simulated data, the simulator and the demo banner |
| `FARM_UTC_OFFSET_HOURS` | `5.5` | Puts the simulated dawn oxygen low at local dawn |
| `DEVICE_API_KEY` | dev value | Devices post readings with `X-Device-Key` |
| `OPERATOR_PASSWORD` | `letmein` | Password of the seeded `operator` account |
| `SECRET_KEY` | dev value | Signs operator session cookies |
| `CORS_ORIGINS` | localhost:5173 | Comma-separated dashboard origins |
| `MQTT_USER` / `MQTT_PASSWORD` | `fishut` / dev value | Broker login for devices and the bridge (docker compose) |
| `DISEASE_URL` | empty (off) | Photo checker service (`ml/disease_service.py`); compose sets it |
| `APP_ENV` | development | Production requires strong keys/passwords and disables simulation |
| `ALERT_WEBHOOK_URL` | empty | Critical-alert delivery via `docker compose --profile notifications up` |
| `ALERT_WEBHOOK_TOKEN` | empty | Optional bearer token for the delivery provider |
| `ALERT_ESCALATION_MINUTES` | 5 | Time before one escalation for an unacknowledged critical alert |
| `POSTGRES_PASSWORD` | aquarium | Compose database password; use a URL-safe value or set `FISHUT_DATABASE_URL` explicitly |

The frontend reads `VITE_API_BASE` and calls the API with the operator's session cookie, set on
login (the seeded `operator` account, password from `OPERATOR_PASSWORD`). Anyone can view the
dashboard; **Log in** (top right) is needed to mark alerts as seen, rename fish, save notes or update
demo data. Devices keep using `X-Device-Key`.

## Important caveats

- Alert limits are general warm-water pond guidance (Boyd 1982 / ICAR).
  Confirm them for your species.
- All demo readings are `source=simulator`. They are not measurements.
- Every model was trained and scored on public data: web photos, lab zebrafish, a US lake. The numbers
  show which methods work, not how well they work on this farm. Retrain them on the farm's own data
  before relying on them. Disease output is a hint to inspect a fish, never a diagnosis.
- The dawn-oxygen forecast is tested only on synthetic curves. The dashboard shows it only as a
  low-oxygen warning, never as reassurance, until it is checked against real nights.
- Licences: YOLO (Ultralytics) is AGPL-3.0, and 3D-ZeF20 is non-commercial. A closed commercial
  product would need a different detector, or a licence, and the farm's own training video.
- The dev passwords and keys (`.env.example`, MQTT) must be changed before anything faces a network.
  Use HTTPS at the reverse proxy and a trusted network or TLS-enabled broker for MQTT. Production
  cookies require HTTPS. Configure and test the notification provider before relying on delivery.
- Run the backend tests on PostgreSQL with `TEST_DATABASE_URL=postgresql+psycopg://...` pointing at an
  empty database; SQLite does not enforce foreign keys, so it misses insert-order bugs.
