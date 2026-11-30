"""Preprocessing."""
from pathlib import Path
import argparse
import os
import sys
import json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1],
                    help='Project or separate experiment workspace')

args = parser.parse_args()
ROOT = args.root.expanduser().resolve()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
os.environ.setdefault('MPLBACKEND', 'Agg')
from restep.core import setup, load_protocol
setup(ROOT)
import pandas as pd
import numpy as np


def display(value):
    if type(value).__name__ == "Styler":
        value = value.data
    print(value.to_string() if isinstance(value, (pd.DataFrame, pd.Series)) else value)


def Markdown(value):
    return value


def show_figure(name):
    print('Figure:', ROOT / '.local/report/figures' / f'{name}.png')

print('Project:', ROOT)


from restep.preprocessing import preprocess
raw=ROOT/'data/raw/sensor_data.csv'
if not raw.exists():raise FileNotFoundError('Place the original FoG-STAR v3 sensor_data.csv in data/raw/sensor_data.csv.')
stats=preprocess(ROOT,raw,rebuild=False)
from restep.preprocessing import export_episodes
print("Annotated episodes:",export_episodes(ROOT,raw))
display(pd.DataFrame(stats.items(),columns=['Measure','Actual count']))

from restep.reports import preprocessing_report
preprocessing_report(ROOT)
show_figure('F02_filtering')
show_figure('F03_windowing')

# Report figure: one real FoG episode through the preprocessing pipeline.
# Uses the current project's raw data and saved dev/test window metadata.
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy.signal import butter, sosfilt, sosfilt_zi
RAW = ROOT / 'data' / 'raw' / 'sensor_data.csv'
SAVED_WINDOWS = [ROOT / 'data' / 'processed' / p / 'window_metadata.csv' for p in ('dev','test')]
OUT = ROOT / ".local" / "report" / "figures_preprocessing"
OUT.mkdir(parents=True, exist_ok=True)

# Episode 31 in data/processed/fog_episodes.csv (the same one as the doc's windowing chart)
SUBJECT, SESSION, TASK = 11, 1, 3
ONSET, DURATION = 2664.8, 3.2
PAD_BEFORE, PAD_AFTER = 4.0, 4.0
SIDE = "ankleL"
FS, WIN, HOP = 60, 120, 30

ANKLE = [f"ankle{s}_{k}_{a}" for s in "LR" for k in ("acc", "gyro") for a in "xyz"]
df = pd.read_csv(RAW, usecols=["timestamp", "fog", "subjectID", "sessionID", "taskID"] + ANKLE)
df["original_row"] = np.arange(len(df))

# Steps 2-3: complete-case rows, then continuous segments
clean = df.loc[np.isfinite(df[ANKLE].to_numpy()).all(axis=1)].copy()
rec = ["subjectID", "sessionID", "taskID"]
clean["segment_id"] = (clean[rec].ne(clean[rec].shift()).any(axis=1)
                       | clean["original_row"].diff().ne(1)
                       | ~np.isclose(clean["timestamp"].diff(), 1 / FS, atol=1e-5)).cumsum()
rows = clean[(clean.subjectID == SUBJECT) & (clean.sessionID == SESSION) & (clean.taskID == TASK)]
seg = clean[clean.segment_id == rows.loc[(rows.timestamp - ONSET).abs().idxmin(), "segment_id"]]

# Step 4: causal band-pass over the whole segment
sos = butter(4, [0.5, 20.0], btype="bandpass", fs=FS, output="sos")
chan = [f"{SIDE}_acc_x", f"{SIDE}_gyro_z"]            # x = vertical, z = medio-lateral
raw = seg[chan].to_numpy(float)
filt, _ = sosfilt(sos, raw, axis=0, zi=sosfilt_zi(sos)[:, :, None] * raw[0][None, None, :])
t = seg["timestamp"].to_numpy() - ONSET
fog = seg["fog"].to_numpy()
orig = seg["original_row"].to_numpy()

# Steps 5-6: windows within the segment and their labels
starts = np.arange(0, len(seg) - WIN + 1, HOP)
win = pd.DataFrame({"start_row": orig[starts], "start_s": t[starts], "end_s": t[starts + WIN - 1] + 1 / FS,
                    "fog_share": [fog[s:s + WIN].mean() for s in starts]})
win["label"] = (win.fog_share >= 0.5).astype(int)

# Check against the pipeline's saved windows
saved = pd.concat([pd.read_csv(p) for p in SAVED_WINDOWS], ignore_index=True).set_index("start_row")
chk = win.set_index("start_row").join(saved[["fog_proportion", "fog_label"]], how="inner")
assert len(chk) == len(win), "Windows do not line up with window_metadata.csv"
assert np.allclose(chk.fog_share, chk.fog_proportion) and (chk.label == chk.fog_label).all()
print(f"Check passed: {len(win)} windows match window_metadata.csv")

lo, hi = -PAD_BEFORE, DURATION + PAD_AFTER
show = (t >= lo) & (t <= hi)
wshow = win[(win.start_s >= -2.6) & (win.start_s <= DURATION + 0.6)].reset_index(drop=True)   # windows touching the episode, plus two either side

# Small CSVs of what is plotted (so the doc charts can use the same numbers)
pd.DataFrame({"t_from_onset_s": t[show], "acc_vertical_raw_g": raw[show, 0], "acc_vertical_filtered_g": filt[show, 0],
              "gyro_ml_raw_dps": raw[show, 1], "gyro_ml_filtered_dps": filt[show, 1], "fog": fog[show]}
             ).round(5).to_csv(OUT / "episode31_signal.csv", index=False)
wshow.drop(columns="start_row").round(4).to_csv(OUT / "episode31_windows.csv", index=False)

# Figure
GREY, BLUE, INK, QUIET, BAND, EDGE = "#a3a29b", "#2a78d6", "#0b0b0b", "#52514e", "#ecebe7", "#8a8980"
plt.rcParams.update({"font.size": 9.5, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#c3c2b7", "axes.labelcolor": QUIET, "xtick.color": QUIET, "ytick.color": QUIET})
fig, ax = plt.subplots(3, 1, figsize=(9, 7.8), sharex=True, gridspec_kw={"height_ratios": [1, 1, 1.6]})
for a in ax:
    a.axvspan(0, DURATION, color=BAND, zorder=0)
    for e in (0, DURATION):
        a.axvline(e, color=EDGE, lw=0.8, ls=(0, (4, 3)), zorder=1)

ax[0].plot(t[show], raw[show, 0], color=GREY, lw=1.1)
ax[0].set_ylabel("raw (g)")
ax[0].set_title("(a) Raw vertical acceleration: sits on a gravity offset of about −1 g", loc="left", fontsize=10, color=INK)
ax[0].text(DURATION / 2, 0.96, "annotated FoG", transform=ax[0].get_xaxis_transform(), ha="center", va="top", color=QUIET)

ax[1].plot(t[show], filt[show, 0], color=BLUE, lw=1.2)
ax[1].axhline(0, color="#c3c2b7", lw=0.6)
ax[1].set_ylabel("filtered (g)")
ax[1].set_title("(b) After the causal 0.5–20 Hz band-pass: offset and drift gone, freeze oscillation kept", loc="left", fontsize=10, color=INK)

for i, r in wshow.iterrows():
    y = len(wshow) - i
    ax[2].barh(y, r.end_s - r.start_s, left=r.start_s, height=0.6, color=BLUE if r.label else "#c3c2b7")
    ax[2].text(hi + 0.15, y, f"{r.fog_share:.0%}", va="center", fontsize=8.5,
               color=INK if r.label else QUIET, fontweight="bold" if r.label else "normal")
ax[2].set_yticks([])
ax[2].spines["left"].set_visible(False)
ax[2].set_title("(c) 2-s windows every 0.5 s: FoG (blue) when at least 50% of samples are annotated FoG",
                loc="left", fontsize=10, color=INK)
ax[2].set_xlabel("seconds from FoG onset")
ax[2].set_xlim(lo, hi)

fig.text(0.01, 0.975, "One FoG episode through the preprocessing pipeline", ha="left", va="top",
         fontsize=12, fontweight="bold", color=INK)
side_name = "left" if SIDE == "ankleL" else "right"
fig.text(0.01, 0.948, f"Participant {SUBJECT}, 10-m walking task, {side_name} ankle", ha="left", va="top", color=QUIET)
fig.subplots_adjust(left=0.09, right=0.93, top=0.88, bottom=0.07, hspace=0.42)

for ext in ("png", "pdf"):
    fig.savefig(OUT / f"fig_preprocessing_episode31.{ext}", dpi=300, bbox_inches="tight")
plt.show()
print("Saved to", OUT)
