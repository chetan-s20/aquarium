# FISHUT fish vision: plan (3 Dec 2026)

## What is wanted

The camera view should say, in text on the picture, what everything is. For each fish:

- **what it is**: a fish, and its species or breed, recognised automatically;
- **who it is**: its own tag (Fish 1, Fish 2, ... or a name) that stays with that fish all day,
  as planned in `PLAN.md` §5b;
- **where it is**, including when it is **hiding** behind a plant, rock or decoration;
- **whether something is wrong**: unusual behaviour, or visible signs of disease;
- **tank objects** labelled too (plant, rock, shell, decoration, filter, heater, food).

It has to be accurate, and it has to be built for fish.

## What exists today, and why it is not enough

`ml/track_fish.py` finds *anything that moves* (background subtraction) and follows it with
ByteTrack. It cannot tell a fish from a hand or a phone, does not know species, loses a fish that
stops moving or hides, and draws no labels. A YOLO11 detector exists, trained on lab zebrafish
(76% IDF1 on that benchmark), but it knows only "zebrafish in a clear lab tank". The disease CNN
classifies whole web photos (7 classes, 92.8%), not fish in this camera's view.

So the next step is a detector that knows what a fish *looks like*, not what moves.

## How it will work

```
Camera ─► camera_stream.py ─► fish_vision.py (on the RTX 4060 GPU, about 15–25 frames per second)
              1. Detector (YOLO11, trained on this tank): fish + tank objects, each with a box
              2. Tracker (BoT-SORT with appearance features): follows each fish frame to frame
              3. Identity: matches each track to the stock register (Fish 1..N, species, looks)
              4. Species: a classifier on each fish's crop, averaged over its whole track
              5. Hiding: fish last seen at a hiding place and not seen leaving it
              6. Anomalies: posture and behaviour from the track; skin and fins from crops
          ─► live view with boxes and text:  "Fish 3 · Rohu 97% · resting"   "plant"   "Fish 5 · hiding (left plant)"
          ─► API: positions, species, state, findings with a snapshot ─► dashboard and alerts
```

### Choices, and why

| Part | Choice | Why |
|---|---|---|
| Detector | **YOLO11**, fine-tuned on frames from this tank | Real-time on the GPU; already used and benchmarked here. Trained on this camera, lighting and fish, it learns what a fish looks like, so hands, phones and reflections stop counting. |
| First labels | **Open-vocabulary detector** (YOLO-World live, Grounding DINO for pre-labelling) | Finds "fish", "plant", "rock" from words, with no training: labels on the live view from day one, and it pre-draws boxes so people only correct them. Not accurate enough on its own. |
| Species | **Separate classifier** on each fish crop, voted over the track | Adding a species needs only fish photos, not new boxes. One fish seen in 200 frames gets 200 votes, far more reliable than one frame. Below a confidence threshold it says "unknown fish", never a guess. Reuses the fine-tuning code of `train_disease_cnn.py`. |
| Identity (tags) | **Stock register + appearance re-identification** | The register says which fish live in the tank (tag, species, size, look). After a crossing or a hide, a fish is matched back to its tag by species, look and last place. Where fish of one species look identical, a camera cannot tell them apart for long; then small coloured **VIE tags** (the standard marking for small fish, visible to a camera) are the accurate option, fitted by a fish-health expert. |
| Hiding | **Hiding zones + stock count + last seen** | Plants, rocks and caves come from the detector. A fish that disappears at a zone and is not seen leaving is "hiding in that zone", not lost. If the register says 6 fish and 5 are visible, one is hiding, and the system knows which. Hiding for much longer than usual is a stress sign and gets flagged. |
| Behaviour anomalies | **From the tracks** (extends today's per-fish health flags) | Less active, resting on the bottom, gasping at the surface, keeping apart, plus **erratic darting**, **flashing** (rubbing on objects) and **tilted, sideways or belly-up posture**. Posture needs a small pose model (YOLO11-pose: head, dorsal fin, tail). A belly-up fish that does not move is an urgent alert. |
| Skin and fin anomalies | **Crop check every few seconds per fish** | White spots, red patches or ulcers, cotton-like fungus, frayed fins, bloating, cloudy eyes. Starts from today's disease CNN as a hint, then retrained on crops of these fish labelled by a fish-health expert. Always "inspect this fish", never a diagnosis. |
| Display | **Labels drawn on the live view** (reuses the detection preview stream), fish list with species, tag and state | Text on the picture is what was asked for; clicking a fish opens its profile. |

## Phases

Effort is rough and assumes fish in the tank and someone to label.

| Phase | What you get | Done when (measured on recorded clips of this tank) |
|---|---|---|
| **1. Labels now + test bench** (about 2 days) | Open-vocabulary labels ("fish", "plant", "rock", "shell", "hand") on the live view. A recorder that saves clips. A test runner that plays any video file through the pipeline, with no phone held up to the camera. Labelling set up (Label Studio or CVAT), with pre-drawn boxes. | Labels show live; any clip can be re-run and scored. |
| **2. Fish detector** (about 1 week, mostly labelling) | YOLO11 trained on about 1,000 labelled frames: fish + tank objects, partly hidden fish included. Labelled boxes on the dashboard's live view. | Fish mAP50 ≥ 0.90; partly hidden fish found ≥ 80%; objects mAP50 ≥ 0.80. |
| **3. Species** | Stock register on the dashboard (species and count per tank). Species classifier with "unknown". Species shown on each fish. | ≥ 95% of fish get the right species (track vote); single frames ≥ 85%. |
| **4. Tags and hiding** | Tracking with appearance re-ID matched to the register; states visible / hiding (zone) / missing; long-hiding flag. | Tags stay right through crossings and hides: IDF1 ≥ 0.90 over 10-minute clips; hiding state right ≥ 90%. |
| **5. Anomalies** | Pose model for posture; darting and flashing; skin and fin crop check with snapshots on the fish profile; urgent alert for a belly-up, still fish. | Each sign found ≥ 80% (recall) on expert-labelled examples; false alarms counted and shown. |
| **6. Dashboard and alerts** | Fish list with species, tag, state and findings; alerts through the existing alert system. | Staff can see what each fish is and what is wrong without reading numbers. |

## What makes it accurate

Accuracy comes from data from **this tank, this camera and these fish**, not from a bigger model.
Public datasets give a start (Open Images "Fish" boxes, Fish4Knowledge, FishNet, iNaturalist
photos for species), but they are other water, other light and often other species.

- **Camera.** Fixed, side view through the front glass, even light without glare, clean glass,
  ideally a plain dark background behind the tank. At least 1280×720 (this camera can do 2592 wide).
- **Recordings.** 2–3 hours of the real tank at different times: lights on and off, feeding, quiet.
- **Labels.** About 1,000 frames with boxes (pre-drawn, people correct them: roughly 6–10 hours of
  work), about 200 crops per species, and expert-labelled disease crops as they occur.
- **Testing.** Every phase is scored on recorded clips the models never trained on, re-run after
  every change, like `ml/benchmark_tracker.py` today. A phone held up to the camera is not a fair
  test (glare, blur, a moving screen); a video file fed in directly is.

## Honest limits

- A camera cannot see a fish fully inside a cave. "Hiding" is worked out from where it was last
  seen; it is not seen directly.
- Look-alike species (for example rohu and mrigal fingerlings) and identical-looking fish of one
  species are the hardest cases. They may need a closer camera, more examples, or physical tags.
- Early disease signs are small. Resolution, light and an expert's labels decide what can be found.
- Ultralytics YOLO and YOLO-World are AGPL-3.0: fine for this project. A closed commercial product
  would need their licence, or RF-DETR / RT-DETR (Apache-2.0) instead.

## Decided (3 Dec 2026)

- **Species: rohu (*Labeo rohita*) and catla (*Catla catla*).** The species classifier has three
  answers: rohu, catla, unknown. Adults differ clearly in a side view: catla has a large, broad head
  and an upturned mouth; rohu a smaller, pointed head, a mouth set lower, and a reddish tinge on
  scales and fins. Fingerlings look much more alike, so size matters.
- **Tagging is on screen only**, no physical tags. Rohu and catla are easy to tell apart, but two
  rohu of the same size look nearly identical. Their tags are kept by tracking and appearance
  re-identification; after a long hide two such fish may swap tags, and the view then shows the tag
  as uncertain ("Fish 3?") instead of guessing.
- **Fixed mount: later.** Phase 1 and a first species model do not need it; Phase 2 recordings do.

### Public data to start the species model before the fish are in the tank

All CC BY 4.0 (credit the authors). Photos of caught fish at markets, rivers and farms, not live fish
in a tank: they teach what separates the species, and the model is then retrained on this tank.

| Dataset | Images | Use |
|---|---|---|
| BD-Freshwater-Fish v3, Sylhet Agricultural University, [doi:10.17632/2gkj4h388d.3](https://data.mendeley.com/datasets/2gkj4h388d/3) | 4,389, 12 species incl. rohu and katla | Species classifier |
| Fish-Pak v3, University of Gujrat, [doi:10.17632/n3ydw29sbz.3](https://data.mendeley.com/datasets/n3ydw29sbz/3) | 915, 6 species incl. catla and rohu | Species classifier |
| MatsyaDx-BD v2, Khwaja Yunus Ali University, [doi:10.17632/sxkynv9t7n.2](https://data.mendeley.com/datasets/sxkynv9t7n/2) | 2,137, rohu, grass and silver carp; gill disease, red disease, EUS, healthy | Phase 5 disease hints (no catla) |

## Still needed from the team

1. **How many rohu and how many catla**, and roughly **how big** (fingerlings or grown fish).
2. **When fish will be in the tank**, for the Phase 2 recordings.
3. Who **labels** frames (Phase 2, roughly 6–10 hours of correcting pre-drawn boxes) and, later, a
   **fish-health expert** for disease labels (Phase 5).
