# FISHUT: project plan

Status as of 3 Dec 2026: real sensors and a camera are connected on a test bench and simulation is
off; there is no dissolved-oxygen probe yet. The go-live steps are in §10. What is done and what is
left overall: §7 (roadmap) and §9 (work log). This replaces `docs/phase1.md`.

## 1. The problem

Fish in ponds and tanks die mostly from **water going bad**, and it happens fast. The main cause is
dissolved oxygen (DO):

- Algae make oxygen by day and every living thing uses it all night, so DO falls overnight and is lowest
  **just before dawn**. On cloudy days, or after heavy feeding, the dawn low can drop below what fish
  survive (warm-water fish are stressed below about 3 mg/L; good practice keeps DO above 5 mg/L).
- By the time staff see fish gasping at the surface in the morning, fish are already being lost.
- Disease shows up later as visible skin, fin and gill symptoms. In South Asian carp farming that means
  bacterial red disease, aeromoniasis, gill disease, fungal infections, parasites and white-tail disease.

Today, farms check water by hand once or twice a day, so the dangerous pre-dawn hours go unwatched.
Nothing records the data in a form that can be analysed later.

**What this software does:** it reads pond sensors and a tank camera around the clock. It warns staff
before oxygen reaches a dangerous level, keeps every reading with its quality and source, and lets the
farm's analysts download the whole history to study how fish behaviour relates to water quality. A
separate model flags possible disease from fish photos.

## 2. Who uses it

| User | Needs | Where in the product |
|---|---|---|
| Farm operator (on shift) | "Is any tank in trouble right now? What do I do?" | Tank page: water verdict in plain words, "Tonight" low-oxygen warning, alerts with "Mark as seen", fish needing a check; works on a phone |
| Farm manager | Trends, which tanks dip at dawn, which fish are unwell | 24-hour charts, fish history for the last 3 days, fish profiles and staff notes; longer periods through **Download data** |
| Analyst / employer staff | All raw data, joined across sensors, for behaviour analysis and model training | **Download data** panel / `GET /export/readings.csv`, `/export/fish-positions.csv` |
| Device (probe gateway, camera PC) | A simple authenticated way to post readings | `POST /readings` with `X-Device-Key`, or MQTT (`fishut/readings/<device>`, broker login) |

## 3. Measurements

**Change from Phase 1:** TDS is dropped. Dissolved oxygen is the primary sensor.

| Metric | Unit | Source | Why it matters | Provisional limits (warn / critical) |
|---|---|---|---|---|
| Dissolved oxygen | mg/L | DO probe | Main cause of sudden fish deaths; lowest at dawn | below 5 / below 3 |
| Temperature | °C | probe | Warmer water holds less oxygen; carp grow best at ~25–32 °C | outside 24–32 / outside 20–35 |
| pH | pH | probe | Swings with algae photosynthesis; extremes stress fish | outside 6.5–8.5 / outside 6–9 |
| Turbidity | NTU | probe | Plankton bloom or silt; affects light and oxygen production | above 50 / above 100 (**placeholder**) |
| Fish activity | % of frame moving | camera + OpenCV | Fish move less when stressed or sick | recorded, no alert yet |
| Surface activity | % of motion in top 20% of frame | camera + OpenCV | Fish gasping at the surface is a classic low-oxygen sign | recorded, no alert yet |
| Sensor box turning / shaking (added 3 Dec 2026) | deg/s, m/s² | MPU6050 on the ESP32 board | Shows the box was knocked, moved or is vibrating; size of the x/y/z vector, axes kept in `raw_payload` | recorded, no alert |

The limits come from general warm-water pond guidance: Boyd (1982) as quoted in pond-culture
literature, and ICAR pond-management guidance. They have **not** been validated for the farm's species
or life stages. Each limit is stored in the `thresholds` table with its reference text. The farm's
fisheries officer must confirm them, and they can be set per tank.

Camera metrics have no alert limits on purpose. Published work (see Sources) shows behaviour responds
to hypoxia, but no validated activity threshold exists. The plan is to collect paired data first and
set limits from that (Phase 4).

## 4. Architecture

```
 Pond probes ──► ESP32 gateway ──► MQTT broker ──► mqtt_bridge.py ──┐
 (DO, temp, pH, NTU)               (Mosquitto, QoS 1)               │  POST /readings (X-Device-Key)
                 or HTTPS POST /readings directly ──────────────────┤
                                                                    ▼
 Tank camera ──► PC running ml/track_fish.py ──────────────► FastAPI backend ──► PostgreSQL
                 (OpenCV or YOLO + ByteTrack) and               │  quality check → store → alerts,
                 ml/fish_activity.py (OpenCV)                   │  dawn forecast, fish health
                                                                ├──► React dashboard (60 s refresh)
                                                                └──► CSV export for analysts

 Fish photo (phone) ──► dashboard ──► POST /disease/check ──► ml/disease_service.py (CNN)  [assistive]
```

`docker compose up` runs the broker, the bridge, the backend with the built dashboard, and
PostgreSQL; the photo checker runs with `--profile ml`. Local development can use SQLite.

### Data model

These tables already exist in the migration:

- `tanks`, `devices`, `sensors`, `calibrations`: what is installed where. Each sensor has a physical
  range, and a reading outside that range is marked invalid, not alarming.
- `readings`: every value with `observed_at` (when measured) and `received_at` (when the server got
  it), plus `quality_status` (valid / invalid / missing), `quality_rule_version`, `source`
  (sensor / camera / simulator / import), `raw_value` and `raw_payload`. Simulated data can never be
  mistaken for real data.
- `thresholds`: limits per metric, global or per tank, with hysteresis and a reference.
- `alerts`: one alert per sensor at a time. It opens on a breach, escalates from warning to critical,
  and **resolves itself** once the value recovers past the limit plus hysteresis, so values hovering
  near a limit don't flood staff. Staff can mark an alert as seen.
- `import_runs`: audit trail for bulk CSV imports, with a SHA-256 of the file.
- `fish`, `fish_positions`: every tracked fish (name, notes, in tank or removed) and its positions.
- `users`, `audit_log`: operator login and a record of who changed what.
- `media_assets`, `labels`: reserved for camera clips and expert disease labels (Phase 4).

### Key design rules

1. **The server decides quality and context.** A device sends only `sensor_id`, `value` and
   `observed_at`. The server takes tank, metric and unit from the registered sensor, so a misconfigured
   device can't file oxygen readings under pH.
2. **UTC everywhere.** The dashboard shows the viewer's local time. CSV exports use ISO-8601 with `Z`.
3. **No duplicates.** The same sensor and timestamp is rejected with 409. Re-runs of the camera script,
   imports and the simulator are all safe.
4. **Everything is labelled.** Simulated readings carry `source=simulator`, and the dashboard shows a
   "Demo data" banner while `SIMULATION_MODE=true`.

## 5. Behaviour analysis (OpenCV)

`ml/fish_activity.py` works on a fixed camera, from either a video file or a live feed:

1. MOG2 background subtraction learns the empty tank and marks moving pixels as fish. Blur and a
   morphological opening suppress ripples and sensor noise.
2. For each window (default 60 s) it reports:
   - `fish_activity`: the average % of the frame that is moving
   - `surface_activity`: the % of that motion in the top 20% of the frame
3. It posts both values to `/readings` as the tank's camera sensors, and can also write a CSV.

Because camera metrics are stored as ordinary readings, the tank page charts them over the last 24
hours (**Fish activity** and **Surface activity**), and they appear in the **wide** CSV export, which
has one row per timestamp with a column per metric. An analyst can load that file and correlate
behaviour with DO straight away.

**Limits of this approach.** Motion % depends on camera height, lighting, stocking density and water
clarity. Compare it within the same camera over time, not between tanks. Night-time needs IR
lighting. Individual fish (counting, routes, per-fish health) are tracked separately, in §5b.

## 5b. Tracking each fish (added 20 Nov 2026)

**What the farm asked for:** one page per tank listing every fish; click a fish to see where it went
through the day, how it behaved and whether it looks healthy, explained for non-technical staff.

**Research: existing tools**

| Tool | What it does | How we use it |
|---|---|---|
| OpenCV | Finds fish in each frame (difference from an empty-tank photo, or MOG2 background learning) | Detection inside `ml/track_fish.py` |
| Roboflow `trackers` (ByteTrack, Apache-2.0) + `supervision` | Links detections frame to frame into tracks; works with any detector | Tracking inside `ml/track_fish.py` |
| TRex | Real-time multi-animal tracking; markerless visual identification of up to ~100 individuals; exports per-individual CSV/NPZ | Upgrade path when identity must hold all day |
| idtracker.ai | Deep-learning identity tracking of unmarked animals; >99% identity accuracy reported in most lab videos | Same upgrade path |

**Design**

- The tracker posts `{track_key, time, x, y, size, colour}` to `POST /tanks/{id}/fish-positions`.
  Any of the tools above can feed the same endpoint, so swapping trackers needs no backend change.
- Positions are a side view: `x` 0 = left wall to 1 = right wall, `y` 0 = surface to 1 = bottom.
  The tank's `length_cm` / `depth_cm` turn them into centimetres.
- Re-linking: ByteTrack starts a new track whenever a fish is hidden. `track_fish.py` gives that new
  track back to the nearest recently-lost fish and never creates more fish than `--max-fish`.
- Resting fish: plain MOG2 slowly absorbs a fish that stops moving into the background, so a sick
  fish lying on the bottom would vanish. A photo of the empty tank (`--background`) avoids that.
- Health is **relative to tankmates on the same day**. Behaviour that is normal differs by species
  and setting, and the welfare literature treats *abrupt deviations from normal behaviour* as the
  reliable sign of stress or disease. Flags: much less active, resting on the bottom, staying at the
  surface (possible low oxygen or gill trouble), keeping apart from the group, and not seen for 2 hours.

**Measured on real fish (20 Nov 2026).** `ml/benchmark_tracker.py` runs the tracker on the
front camera of 3D-ZeF20 ZebraFish-02 (5 zebrafish, 900 frames at 60 fps, fish overlap in ~38% of
labels) and scores it with py-motmetrics:

| Detector | IDF1 (keeps one id per fish) | ID switches | Recall (fish found) | Precision (detections that are fish) |
|---|---|---|---|---|
| OpenCV background subtraction (20 Nov) | 58% | 12 in 15 s | 69% | ~100% |
| YOLO11n, trained on ZebraFish-01/03/04 (28 Nov) | **76%** | 15 in 15 s | **93%** | 99% |

With background subtraction almost every detection is a real fish, but two touching fish form one
blob, so one fish goes unseen. A trained detector fixes exactly that: `ml/train_fish_detector.py`
trains YOLO11n (6 epochs, about an hour on a 4-core CPU) and `track_fish.py --yolo` /
`benchmark_tracker.py --yolo` use it. Misses fall from 1,400 to 299 and all 5 fish are mostly
tracked (was 2). Id switches rise slightly (12 to 15) because overlapping fish are now both seen.
Re-run the benchmark after every tracker change. 3D-ZeF20 is CC BY-NC-SA 3.0, so the data and the
weights trained on it are for internal testing only.

**Limits and next steps**

- Identity can still swap when two similar fish cross. For identity across a whole day, use TRex /
  idtracker.ai. A YOLO detector for the farm needs boxes drawn on the farm's own video (zebrafish in
  a lab tank are not carp in a farm tank).
- One side camera can't see depth from the glass, so a fish hidden behind another counts as not seen.
- Activity limits are relative. Once real data exists, add absolute baselines per species.
- Storage: 12 fish at 5 s is about 200k rows per tank-day. Use PostgreSQL and a retention policy
  (for example, keep 5 s data for 30 days and per-minute data after that).

## 6. Disease model

**Dataset:** Kaggle "Freshwater Fish Disease Aquaculture in South Asia" (subirbiswas19). It has 7
classes (Aeromoniasis, Bacterial gill disease, Bacterial red disease, Saprolegniasis, Healthy,
Parasitic, White-tail), with 250 Train and 100 Test images per class. The images come from websites
and fisheries institutes.

**How to load it.** The dataset is a folder of images. kagglehub's `PANDAS` adapter only reads table
files such as CSV, JSON and Parquet. The only CSV in this dataset, `Train.csv`, is a list of image
filenames, so the adapter can't load the images. `ml/download_dataset.py` uses
`kagglehub.dataset_download()` instead, which needs no Kaggle login.

**What we found in the data:**

- **All 700 Test images are byte-identical copies of Train images.** Scoring on the official Test split
  gives a meaningless 100%.
- Train has 3 exact duplicates, and 1 image is filed under two different diseases.
- Train also holds near-copies of the same photo (resized, mirrored, rotated). With a random split,
  11% of test images had a near-copy in training. `ml/disease_data.py` groups near-copies by
  perceptual hash and keeps each group on one side of the split (details in `docs/DATASETS.md`).

**Models compared (28 Nov 2026)** on one shared test set of 348 photos that never appear in training
(random guessing: 14%):

| Model | Test accuracy |
|---|---|
| CNN: MobileNetV3 (ImageNet), fine-tuned; OpenCV CLAHE preprocessing | **92.8%** |
| Random Forest on OpenCV features (HSV colour histograms, HOG, edge density) | 74.4% |
| Logistic Regression on the same features | 46.0% |
| RBF SVM on the same features (the old baseline) | 43.4% |

The CNN called 10 of 298 sick fish (3.4%) healthy; its weakest class is parasitic disease (86%
recall). It trains in about 30 minutes on a 4-core CPU (`ml/train_disease_cnn.py`, Docker image
`ml/Dockerfile`). Reports: `ml/models/disease_cnn_report.json`, `ml/models/disease_report.json`.

**What is still needed (Phase 4):** these are web photos, so the numbers rank the methods but do not
predict accuracy on the farm. Collect the farm's own photos, labelled by a fish-health expert, using
the `media_assets` and `labels` tables, then fine-tune the CNN on them and check per-class recall
(target ≥ 80%). Missing a sick fish costs more than a false alarm. Until then any prediction is an
"inspect this fish" hint, **not** a diagnosis.

## 7. Roadmap

| Phase | Scope | Done when | Status (28 Nov 2026) |
|---|---|---|---|
| **1–2** | Data model, migrations, API, quality rules, alert lifecycle, simulator, CSV import, CSV export, dashboard, OpenCV activity meter, disease model, tests | `pytest` passes for backend and ml; the dashboard runs on simulated data | **Done.** Plus per-fish tracking, FISHUT dashboard for all screen sizes |
| **3: real sensors** | Choose and install probes (an optical DO probe is preferred for low upkeep), ESP32 gateway posting every 1–5 min, calibration records, offline buffering on the gateway, device-offline alert | One pond streams real data for 2 weeks; manual check readings agree within probe spec | **Software done:** device registry, calibrations table, device-offline alert, MQTT broker + bridge (tested with a fake ESP32, nothing lost while the API is down), USB serial bridge. **3 Dec 2026:** ESP32 with temperature, pH, turbidity and MPU6050 streaming on a bench (§10). **Left:** a dissolved-oxygen probe, pH and turbidity calibration, the 2-week run |
| **3b: notifications** | SMS / WhatsApp / phone call for critical DO, especially 02:00–07:00; escalation if nobody marks it seen | A test alert reaches the on-call phone in under 1 minute | **Left:** needs an SMS / call provider |
| **4: behaviour + disease** | Camera on one tank; collect paired DO and behaviour data; derive data-driven activity limits; CNN disease model with farm photos | Activity limit validated against at least 5 real low-DO events; disease model recall ≥ 80% on farm photos | **Software done:** activity-limit derivation, CNN (92.8% on web photos), YOLO detector (IDF1 76% on lab video), photo check on the dashboard. **Left:** camera at the farm, the farm's labelled photos and video, validation against real low-DO events |
| **5: prediction** | Forecast tonight's dawn DO from the afternoon trend, temperature and weather, so aerators can start early | Forecast error under 1 mg/L on held-out nights | **Built:** dawn forecast (persistence + anomaly) and a 3-hour early-warning model (92% of crash hours warned on USGS lake data). **Left:** validate both on the farm's nights, add weather |
| **6: hardening** | User login and roles (replacing shared keys), HTTPS, PostgreSQL in production, backups, retention policy, audit log | Security review passes | **Done:** login, audit log, retention, backups, PostgreSQL via docker compose. **Left:** HTTPS / MQTT TLS, per-device keys, security review |

## 8. Risks and open questions for the farm

- **Species, life stage and stocking density** per tank are still unconfirmed, so the limits stay
  provisional until then.
- **Turbidity limit** is a placeholder. Pond turbidity from plankton is normal; turbidity from silt is not.
- **Power and connectivity** at the ponds: gateways need battery backup and must store readings while
  offline. The API already accepts late readings, because `observed_at` is kept separate from
  `received_at`.
- **Probe fouling.** DO and pH probes drift. A cleaning and calibration schedule has to be followed,
  and the `calibrations` table is there to record it.
- **Security before going online.** Operators now log in (session cookie); viewing stays open. All
  devices still share one `DEVICE_API_KEY`, the MQTT broker has one shared login, and neither the API
  nor MQTT uses TLS yet. Change every dev password and key, add per-device keys and TLS, and keep the
  system on the farm network until then.
- **Models trained on someone else's fish.** The disease CNN learned from web photos, YOLO from lab
  zebrafish, and the early-warning model from a US lake. They show that the methods work; their
  accuracy on this farm is unknown until they are retrained on the farm's own labelled data.
- **Licences.** Ultralytics YOLO is AGPL-3.0, and 3D-ZeF20 (used to train and test YOLO) is
  non-commercial. Fine for this project; a commercial product needs a licence or a different detector,
  trained on the farm's own video.

## Sources

- Fish identity tracking: [TRex (eLife 2021)](https://elifesciences.org/articles/64000);
  [idtracker.ai new version (eLife reviewed preprint)](https://elifesciences.org/reviewed-preprints/107602);
  [Roboflow trackers / supervision docs](https://supervision.roboflow.com/latest/trackers/).
- Behaviour as a welfare signal: [Stirling thesis on AI behaviour monitoring](https://dspace.stir.ac.uk/bitstream/1893/32947/1/070721_Barreto.pdf);
  [Fish welfare in aquaculture editorial (PMC12383228)](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12383228/).

- Water-quality guidance: Boyd (1982) ranges as cited in pond-culture literature
  ([SciELO](https://scielo.br/j/bjb/a/cmKqrbqsf9p68MhYbztndvb/abstract/?lang=pt));
  ICAR Indian Journal of Fisheries, pond water quality
  ([ICAR ePubs](https://epubs.icar.org.in/index.php/IJF/article/view/13339)).
- Dataset description: [GTS listing](https://gts.ai/dataset-download/freshwater-fish-disease-aquaculture-in-south-asia/);
  [Indian Journal of Animal Research](https://arccjournals.com/journal/indian-journal-of-animal-research/bf-1946).
- kagglehub adapters: [kagglehub README](https://raw.githubusercontent.com/Kaggle/kagglehub/main/README.md).
- Every dataset used or rejected (USGS, 3D-ZeF20, Kaggle, Mendeley), with licences: [docs/DATASETS.md](DATASETS.md).
- Fish behaviour and computer vision: [Fish tracking & behaviour survey (arXiv 2406.17800)](https://arxiv.org/html/2406.17800v1);
  [Hypoxia stress behaviour detection](https://chaoweifang.github.io/publication/aquaculture25real-time);
  [Computer vision fish-behaviour monitoring review (PMC5903295)](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC5903295/).

## 9. Work log — done vs. left (status as of 28 Nov 2026)

### Done on 28 Nov 2026 (everything that needs no hardware)

- **FISHUT dashboard.** Renamed to FISHUT. Layout works from 320 px phones to wide screens, with
  touch-size controls and 16 px inputs (no iPhone zoom). Water tiles wrap for any number of metrics;
  the coloured status edges on alerts and findings were being overridden and now show again.
- **Ammonium** metric (placeholder limits 0.5 / 1.0 mg/L), in the simulator, dashboard and advice.
  Removed on 3 Dec 2026: there is no ammonia probe.
- **PostgreSQL through `docker compose`.** The compose file pointed at a deleted Dockerfile; it now
  builds the full-stack image on PostgreSQL. Running it exposed a bug that meant PostgreSQL had never
  worked: the seed inserted rows before the rows they reference. Fixed; the backend tests run on
  PostgreSQL with `TEST_DATABASE_URL` and on SQLite.
- **MQTT.** Mosquitto broker with a login, `backend/scripts/mqtt_bridge.py` (QoS 1, acknowledges a
  message only after the API stored it) and `backend/scripts/fake_esp32.py`. Tested end to end:
  anonymous clients are refused, and readings published while the API was down arrived once it was back.
- **Dashboard additions.** Camera activity charts; the "Tonight" low-oxygen warning from the new
  forecast (below); a photo check on each fish's page (`POST /disease/check`, operators only, runs the
  CNN in `ml/disease_service.py`; opt-in compose profile `ml`).
- **ML, all in a Docker image (`ml/Dockerfile`), results in `ml/README.md`:**
  - Disease photos: SVM, Random Forest, Logistic Regression and a MobileNetV3 CNN on one split with no
    near-duplicate photos across train and test. CNN 92.8%, Random Forest 74.4% (random guessing 14%).
  - YOLO11n fish detector: on unseen lab video, IDF1 58% → 76%, fish found 69% → 93%.
  - Low-oxygen early warning (entry below).
- **`docs/DATASETS.md`:** source, licence, split and known problems of every dataset, including the
  two public pond datasets that were rejected and why.

### Done: details by phase

- **Phase 3 server-side — device-offline alert.** Devices post readings every 1–5 min;
  `evaluate_device_offline` (`backend/app/services/alerts.py`) sweeps on every `GET /alerts` and
  opens one warning alert per device that has not reported for `DEVICE_OFFLINE_MINUTES` (default
  10). The alert resolves when the device posts a reading again. `alerts.device_id` column added
  (migration `4d52c4042583`). Tests: `tests/test_device_offline.py` (3).

- **Phase 4 server-side — data-driven activity limits.** `derive_activity_limits`
  (`backend/app/services/activity_limits.py`) pairs valid activity readings with nearby (±30 min)
  valid dissolved-oxygen readings; DO below the tank's warning limit is a "low-DO event"; returns
  a proposal (`low_warning` = the activity level typically reached during low-DO events) only when
  at least 5 such events have activity. Tests: `tests/test_activity_limits.py` (3).

- **Phase 5 — dawn DO forecast.** `dawn_do_forecast` (`backend/app/services/forecast.py`) uses
  persistence + anomaly: last night's dawn DO, shifted by how much DO now differs from the same time
  yesterday (same 30-min trailing window for each lookup). It replaced a straight-line fit of DO
  against hour of day, which forecast a *high* dawn value every evening (the fit window was centred on
  the afternoon peak) and broke across midnight. `GET /tanks/{id}/forecast` serves it; the dashboard
  shows it only as a heads-up when it is below the warning limit, never as reassurance, until it is
  validated on real nights. Tests: `tests/test_forecast.py` (3, synthetic daily curves).

- **Low-oxygen early warning (ML, 28 Nov 2026).** `ml/train_water_model.py` answers "will oxygen fall
  below 5 mg/L in the next 3 hours, while it is still safe now?" from oxygen, temperature, pH and
  their recent change. Trained on 14 years of a calibrated USGS lake monitor (`ml/fetch_usgs.py`; the
  two public fish-pond datasets failed basic checks, see `docs/DATASETS.md`) and tested on 2022–2025:
  Logistic Regression warns before 92% of crash hours (43% of its alarms real), against 40% for a
  plain "oxygen below 5.3 now" cut-off; Random Forest 53% / 65%. Next: retrain on FISHUT's own probes
  once they stream (Phase 3), then compare it with the dawn forecast as the trigger for the
  "Tonight" warning.

- **Phase 6 — login/roles, audit, retention, backup.**
  - Login/roles: `users` table + migration `ea191d344f70`; `app/auth.py` (pbkdf2 password hashing,
    HMAC-signed `aquarium_session` cookie, `require_user`); `POST /auth/login`, `POST /auth/logout`,
    `GET /auth/me` (`app/api/auth.py`). Operator endpoints (create tank, acknowledge, simulate,
    imports commit, fish rename) now require a session; devices keep `X-Device-Key`. CORS allows
    credentials. Seed creates the `operator` account (password from `OPERATOR_PASSWORD`, default
    `letmein`). Frontend: cookie auth + operator-login form in `App.tsx`. Tests:
    `tests/test_auth.py` (3).
  - Audit log: `audit_log` table + migration `92be7bbac19c`; write-through `audit()`
    (`app/services/audit.py`) on `create_tank`, `update_fish`, `acknowledge`, `import_commit`.
    Tests: `tests/test_audit.py`.
  - Retention: `RETENTION_DAYS` setting (0 = off) + `delete_expired_readings`
    (`app/services/retention.py`) + `scripts/retain.py`. Tests: `tests/test_retention.py`.
  - Backup: `scripts/backup.sh` (copies the SQLite file, `pg_dump` for PostgreSQL).

Tests now: 43 backend (on SQLite and PostgreSQL) and 15 ML pass; `npm run build` passes.

- **Dashboard wired to fish tracking (20 Nov 2026, merged after the above).** The opencode commits
  added login to the *old* water-only dashboard, so the new tank and fish pages were unreachable.
  `App.tsx` now routes `#/tank/<id>` (water check, tank drawing with every fish, fish cards),
  `#/fish/<id>` (fish profile: route replay, favourite spots, hourly activity, health findings,
  staff notes) and `#/download` (water CSV + fish-positions CSV). Login moved to a header button;
  viewing needs no login. Duplicate `HourBars` from the merge removed.

### Left

Everything left needs the farm's hardware, its data or a decision from the team.

- **Phase 3 install: probes + gateway.**
  - Choose and buy the probes (DO, temperature, pH, turbidity) and the gateway.
  - Write the ESP32 firmware: publish to MQTT `fishut/readings/<device>`, buffer while offline.
  - Register each device and sensor, then calibrate (pH buffers, DO) and record it in `calibrations`.
  - Stream one pond for 2 weeks and compare with manual test-kit readings.
- **Confirm the alert limits** for the farm's species and life stages with the fisheries officer.
  Every limit is provisional now; the turbidity limit is a placeholder.
- **Phase 3b: SMS / phone-call notifications.** The treg catalog has no SMS-send or phone-call
  provider (`catalog_request`s filed: #3856 `sms.send`, #3855 `phone.call`). Needs the team to add
  a provider or use their own SMS bridge.
- **Phase 4: camera and farm data.**
  - Mount a fixed camera with IR light for night, photograph the empty tank, measure the tank.
  - Draw fish boxes on the farm's video and fine-tune YOLO on them.
  - Collect the farm's own fish photos, labelled by a fish-health expert, and fine-tune the CNN.
    The target is ≥ 80% recall per disease.
  - Check activity limits against at least 5 real low-oxygen events.
  - Check that tracking runs fast enough on the farm PC.
- **Phase 5: prediction on real nights.** Measure the dawn forecast's error on the farm's nights
  (target under 1 mg/L) and retrain the early-warning model on FISHUT's own sensor data. Then decide
  which one triggers the "Tonight" warning. Add weather if it helps.
- **Phase 6: before going online.**
  - Change every dev password and key.
  - Add per-device keys, and HTTPS and MQTT TLS.
  - Pass a security review.

## 10. Going live with the connected hardware (3 Dec 2026)

### What is connected (bench test)

| Hardware | Where | Reaches FISHUT as | Checked on 3 Dec |
|---|---|---|---|
| ESP32 board (CH340 USB-serial, 115200 baud) | COM5 | `backend/scripts/serial_bridge.py` → `POST /readings`, tank `tank-1` | 3 averaged windows stored |
| DS18B20 water temperature | board | `temperature` | 21.2 °C, valid |
| pH probe | board | `ph`: volts only until calibrated | 0.155 V **in tank water** (raw 16–27 of 4095): no signal, see step 2 |
| Turbidity probe | board | `turbidity`: volts only until calibrated | 1.657 V ± 0.007 in clear tank water: the 0 NTU point |
| MPU6050 gyro + accelerometer | board | `gyro`, `acceleration` | 2.1 deg/s and 9.96 m/s² at rest |
| 4 relays | board | not used | all OFF |
| USB camera (8 MP) | camera index 1 (0 = laptop camera) | `ml/camera_stream.py` → dashboard live view, `ml/fish_activity.py`, `ml/track_fish.py` | 18–30 fps at 640×480; looks **down into the tank from above**, desk visible on the right |
| Dissolved oxygen | — | not fitted: no sensor registered; the dashboard says "No data" | — |

### Done on 3 Dec 2026

- **Simulation off.** `SIMULATION_MODE` defaults to `false` (config, `.env.example`, docker compose).
  The seed now registers `tank-1` and writes no demo data, so Docker's start command no longer tops
  up simulated readings on every restart. The old demo database is kept as
  `backend/aquarium.demo-2026-11-23.db`.
- **`serial_bridge.py`.** Reads the board's text output, drops DS18B20 error values (−127, 85),
  averages each minute, keeps pH and turbidity as volts until calibrated, and reopens the port if
  the cable is pulled. Tests: `tests/test_serial_bridge.py` (4).
- **Dashboard.** Sensor-box charts. A tile with nothing measured says "No data" (it said "No limit
  set"). The water verdict said **"Water is healthy"** while oxygen was not measured at all; it now
  says "No problems in the readings we have" and lists what is not measured.
- **Fish tracker fix.** With more blobs on screen than `--max-fish`, it created fish beyond the limit
  (93 fish from 5 allowed on the live camera). Extra blobs are now ignored. Test:
  `test_tracker_ignores_extra_blobs_when_tank_is_full`.
- **First real alert:** water at 21.2 °C is below the provisional 24 °C warning limit (carp guidance).
- **Live camera on the dashboard.** Windows lets one program use a camera, so `ml/camera_stream.py`
  owns it and serves MJPEG: the tank page shows it live (retrying every 10 s while it is off), and
  both fish scripts read the stream URL as their `--source`. `fish_activity.py` gained `--roi`;
  `track_fish.py` now times samples by the clock for live sources and posts each sample at once, so
  fish appear within seconds (it waited for 500 positions, ~8 min). Test:
  `test_camera_stream_serves_frames_opencv_can_read`.
- **Everything running together** (README "Run it live"), checked with a dashboard screenshot. The
  tracker found one pale, still animal on the gravel and split it into 3 blobs; with `--max-fish 1`
  it is one fish (the 2 extra entries are marked removed).

- **Sensor checks (later on 3 Dec).** A **Sensors** page (every sensor's newest reading, probe volts,
  5-minute range, arriving or silent; updates every 3 s) and live tiles on the tank page (every 5 s,
  showing volts for an uncalibrated probe). `GET /tanks/{id}/sensors` now returns each sensor's newest
  reading, and readings carry `raw_value`. The 2D tank drawing is gone from the tank page.
- **Empty-tank detection check.** There are no fish yet. With the camera fixed and nobody in view,
  OpenCV found nothing moving (0 blobs in 194 frames). With the camera being moved and a person in
  view, both detection modes saw "fish" in every frame. Background subtraction needs a fixed camera
  and a view of the water only. The 3 false fish are marked removed.

- **Fixes from the phone-video test.** (1) A tracker run numbers its fish from 1 again, and those
  positions were stored on fish already marked removed, so new fish never appeared; a removed fish
  now gives up its tracker id and the positions start a new fish (`test_reused_tracker_id_...`).
  (2) When most of the view changes at once (camera moved, light switched), the tracker and the
  activity meter now take the new view as background instead of reporting one giant "fish" or a
  burst of activity for up to 80 s (`test_whole_view_changing_is_not_a_fish_or_activity`).
  (3) `track_fish.py --preview-port 8082` shows the detections live, each fish circled.

- **Sensor setup on the Sensors page (3 Dec).** Which board line feeds which measurement (a new probe
  is mapped there, no code change) and probe calibration from reference points (live volts,
  history kept, applies to the next reading). The bridge sends raw lines; `POST /readings` applies
  the mapping's calibration (`app/services/calibration.py`). Migration `b3e9d2a41c07`. Tests:
  `tests/test_sensor_setup.py` (4). `run.ps1` installs what is missing and finds the ESP32 itself.
- **Next: fish vision.** Detection that knows fish (not just motion), species, tags, hiding and
  anomalies, labelled on the live view: plan in [FISH_VISION_PLAN.md](FISH_VISION_PLAN.md).

### What is left, in order

1. **Camera: fix it in place, crop to the water, photograph the empty tank now.** The tank is empty, so
   this is the moment for the `--background` photo (from the final camera position). It looked down from above. The fish
   analysis assumes a side view (`y` 0 = surface, 1 = bottom), so "resting on the bottom", "at the
   surface" and surface activity are meaningless from above; position, distance and activity still
   work. Mount it looking through the front glass, redraw `--roi`, photograph the tank without fish
   for `--background`, set `tank-1`'s visible `length_cm` / `depth_cm`, and set `--max-fish` to the
   real count (1 is a guess from one visible animal).
2. **Fix the pH probe's signal, then calibrate it.** In tank water it reads 0.155 V (raw 16–27 of
   4095): the ESP32 sees almost nothing. pH boards usually give roughly 1.5–2.5 V in neutral water.
   Check the probe's BNC plug on its board, the board's power (V+ and GND), and that its output pin
   goes to the ADC pin the firmware reads. Once steady, on the Sensors page's **Sensor setup**: probe
   in pH 7 buffer, wait for the volts to settle, **Add point** with 7; rinse, pH 4 buffer, **Add point**
   with 4; **Save calibration**. Check with a third buffer or a test kit. Repeat monthly: probes drift (§8).
3. **Calibrate turbidity.** The 0 NTU point is measured: 1.657 V in clear tank water (3 Dec). The
   second point needs a known cloudiness, from a formazin standard or a handheld turbidity meter, added
   the same way on the Sensor setup. Between points the reading follows a straight line; the probe's
   response is curved, so add more points if a meter disagrees.
4. **Confirm species and limits.** The temperature limits are for Indian carps (24–32 °C), so a 21 °C
   bench tank alerts now. Set per-tank limits (`thresholds.tank_id`) once the species is known.
5. **Keep it running.** The API, the serial bridge and the camera script must start with the PC
   (Windows Task Scheduler, or Docker on a Linux box). The device-offline alert fires after 10 min of
   silence from the board or the camera. Use PostgreSQL and `RETENTION_DAYS` for long runs.
6. **Fit a dissolved-oxygen probe: the main measurement.** Have the board print a line such as
   `Dissolved Oxygen: <mg/L>` (or its volts). It then appears under **Board lines** on the Sensor
   setup: choose "Oxygen" (and "probe volts" if it reports volts, then calibrate). Until then the
   dawn forecast, the "Tonight" warning and the early-warning model have no input: **check oxygen by
   hand, above all between 02:00 and 07:00.**
7. **Relays.** If a relay drives the aerator, FISHUT could switch it on for a critical low-oxygen
   alert. That needs the oxygen probe first, and a decision: automatic, or a person decides.
8. Then the 2-week streaming run (Phase 3) and the rest of §9 "Left": SMS alerts and the security
    work before anything faces a network.

## December 2026 implementation checkpoint

- The fixed top-view tracker now reports an explicit overhead camera view. The API and dashboard use tank width for the image axis, and omit depth-dependent behavior metrics for overhead positions.
- ESP32 firmware, USB parsing, sensor registration (including oxygen voltage), motion sensor readings, and the Windows-to-Fedora relay are in the repository. Analog probe readings require reference calibration. The firmware keeps relay outputs off.
- A portable appearance-classifier baseline and local overhead background calibration workflow are available. The four-fish tracker uses appearance and motion to handle brief overlaps; individual grey-fish identity accuracy still needs annotated video validation.
- Critical-alert delivery and escalation are available through a configurable webhook. A production delivery provider and its end-to-end test remain pending.
- Hardware-free verification covers the API, migrations, serial parsing, ML tracking, and frontend and firmware builds. Next physical session: measure tank dimensions, check pH wiring, calibrate all three analog channels, validate fish identities and the live camera, and run a sustained sensor-to-Fedora test. Production setup also needs deployment-specific HTTPS, broker security, PostgreSQL integration verification and a real notification provider.
