"""Build DriftSentinel test files from Chen (2017), DOI 10.24432/C5RK5G.
SPDX-License-Identifier: MIT (code). See README.md for data attribution.
"""
import hashlib
import io
import json
import os
import platform
import zipfile
from pathlib import Path
from importlib.metadata import version

for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[name] = "2"

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source" / "uci-501.zip"
CHECKSUM = "b04da438b2f331ac0ffd45aebdfec0d20d2367feb5f6948c4b1f7ce1191e33c4"
URL = "https://archive.ics.uci.edu/static/public/501/beijing+multi+site+air+quality+data.zip"
NUM = ["PM25", "PM10", "SO2", "NO2", "CO", "O3", "TEMP", "PRES", "DEWP", "RAIN", "WSPM", "hour"]
CAT = ["wd", "station", "weekday"]
LABEL = "pm25_high_6h"
SEED = 501


def read_source():
    blob = SOURCE.read_bytes()
    if hashlib.sha256(blob).hexdigest() != CHECKSUM:
        raise ValueError("UCI archive differs from the tested release")
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        raw = archive.read("PRSA2017_Data_20130301-20170228.zip")
    with zipfile.ZipFile(io.BytesIO(raw)) as data:
        names = sorted(n for n in data.namelist() if n.endswith(".csv"))
        assert len(names) == 12
        frame = pd.concat([pd.read_csv(data.open(n)) for n in names], ignore_index=True)
    frame = frame.rename(columns={"PM2.5": "PM25"})
    frame["time"] = pd.to_datetime(frame[["year", "month", "day", "hour"]])
    frame = frame.sort_values(["station", "time"]).reset_index(drop=True)
    assert len(frame) == 420768 and frame.station.nunique() == 12
    station = frame.groupby("station", sort=False)
    assert (station.time.diff().dropna().dt.total_seconds() == 3600).all()
    # Only pair an observation with a measurement at the same station, exactly six hours later.
    frame["target_time"] = station.time.shift(-6)
    frame["future"] = station.PM25.shift(-6)
    frame["weekday"] = frame.time.dt.dayofweek.map(dict(enumerate("Mon Tue Wed Thu Fri Sat Sun".split())))
    frame["wd"] = frame.wd.fillna("unknown")
    frame[LABEL] = (frame.future >= 75).astype("Int64").mask(frame.future.isna())
    return frame


def split(frame):
    # Each time interval contains its own outcomes. Stop before observations with a future label
    # in a different interval. Do not filter based on the value of the label.
    known = frame.dropna(subset=[LABEL])
    train = known[known.target_time < "2014-03-01"]
    year2 = known[(known.time >= "2014-03-01") & (known.target_time < "2015-03-01")]
    # Take entire days so that adjacent hours do not straddle the two random control sets.
    days = pd.date_range("2014-03-01", "2015-02-28")
    rng = np.random.default_rng(SEED)
    ref_days, other_days = [], []
    for month in days.to_period("M").unique():
        # Leave a day between sampled dates so the last 6 h can use the next day's labels.
        ix = days[(days.to_period("M") == month) & (days.day <= 27) & (days.day % 2 == 1)]
        chosen = rng.choice(ix, 6, replace=False)
        ref_days.extend(chosen[:3])
        other_days.extend(chosen[3:])
    def pick(block):
        return year2[year2.time.dt.normalize().isin(block)]
    reference = pick(ref_days)
    control = pick(other_days)
    reserved = pd.concat([reference, control])
    used_times = pd.Index(reserved.time).union(pd.Index(reserved.target_time)).unique()
    remainder = year2[~year2.time.isin(used_times) & ~year2.target_time.isin(used_times)]
    # One station-month with a real instrument gap, chosen by input missingness alone.
    by_site = remainder.groupby(["station", remainder.time.dt.to_period("M")])
    gap_key = by_site[NUM].agg(lambda s: s.isna().mean()).max(axis=1).idxmax()
    gap = by_site.get_group(gap_key)
    remainder = remainder.drop(index=gap.index)
    small = remainder.sample(n=120, random_state=SEED)
    extras = {"control_same_year": control, "small_120": small,
              f"gap_{gap_key[0]}_{gap_key[1]}": gap}
    for name, group in remainder.drop(index=small.index).groupby("station"):
        extras["station_" + name] = group
    months = {}
    for start in pd.date_range("2015-03-01", "2017-02-01", freq="MS"):
        stop = start + pd.offsets.MonthBegin()
        months[start.strftime("%Y-%m")] = known[(known.time >= start) & (known.target_time < stop)]
    extras["without_labels"] = frame[(frame.time >= "2015-03-01") & frame.future.isna()
                                      & frame.target_time.notna()]
    all_sets = [train, reference, *months.values(), *extras.values()]
    assert sum(len(part) for part in all_sets) == len(set().union(*(part.index for part in all_sets)))
    assert train.target_time.max() < reference.time.min()
    assert reference.target_time.max() < min(part.time.min() for part in months.values())
    return train, reference, months, extras


def save_frame(rows, file, labeled=True):
    assert 30 <= len(rows) <= 50000
    if labeled:
        assert rows[LABEL].notna().all() and rows[LABEL].nunique() == 2, file
    cols = NUM + CAT + ([LABEL] if labeled else [])
    rows.sort_values(["time", "station"])[cols].to_csv(file, index=False, lineterminator="\n")
    assert file.stat().st_size < 30 * 1024 ** 2


def train_model(rows):
    transform = ColumnTransformer([
        ("numeric", SimpleImputer(strategy="median"), NUM),
        ("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CAT),
    ])
    clf = HistGradientBoostingClassifier(max_iter=100, max_leaf_nodes=23, min_samples_leaf=50,
                                         learning_rate=0.08, l2_regularization=1, early_stopping=False,
                                         random_state=SEED)
    # The ONNX graph receives float32 inputs. Use the same precision at tree splits in Python.
    model = make_pipeline(transform, FunctionTransformer(np.asarray, kw_args={"dtype": np.float32}), clf)
    model.fit(rows[NUM + CAT], rows[LABEL].astype("int64"))
    joblib.dump(model, ROOT / "model" / "beijing_pm25_6h.joblib", compress=3)
    return model


def export_onnx(model):
    import onnx
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType, StringTensorType
    inputs = [(col, FloatTensorType([None, 1])) for col in NUM]
    inputs.extend((col, StringTensorType([None, 1])) for col in CAT)
    # ONNX already casts the numeric inputs and one-hot vectors to float32.
    graph = convert_sklearn(make_pipeline(model[0], model[-1]), initial_types=inputs, target_opset=17)
    onnx.helper.set_model_props(graph, {"data": "Chen (2017) https://doi.org/10.24432/C5RK5G",
                                        "task": "same station PM2.5 >= 75 ug/m3 at t+6h",
                                        "training": "2013-03 to 2014-02"})
    onnx.checker.check_model(graph)
    onnx.save_model(graph, ROOT / "model" / "beijing_pm25_6h.onnx")
    mapping = {"inputs": {name: [name] for name in NUM + CAT},
               "class_output": graph.graph.output[0].name, "probability_output": graph.graph.output[1].name,
               "probability_column": None, "fill": {name: "unknown" for name in CAT}}
    (ROOT / "model" / "mapping.json").write_text(json.dumps(mapping, indent=2), encoding="utf8")


def main():
    for sub in ["datas", "model", "extras", "reports"]:
        (ROOT / sub).mkdir(exist_ok=True)
    frame = read_source()
    train, reference, months, extras = split(frame)
    print("training", len(train), "reference", len(reference), "monthly", sum(map(len, months.values())))
    save_frame(reference, ROOT / "datas" / "00_reference.csv")
    for n, (month, rows) in enumerate(months.items(), 1):
        save_frame(rows, ROOT / "datas" / f"{n:02d}_current_{month}.csv")
    for name, rows in extras.items():
        save_frame(rows, ROOT / "extras" / f"{name}.csv", name != "without_labels")
    model = train_model(train)
    export_onnx(model)
    info = {"source": URL, "sha256": CHECKSUM, "sourceRows": len(frame),
            "trainRows": len(train), "referenceRows": len(reference),
            "referenceDays": sorted(set(reference.time.dt.strftime("%Y-%m-%d"))),
            "monthlyRows": {month: len(rows) for month, rows in months.items()},
            "extraRows": {name: len(rows) for name, rows in extras.items()},
            "numericMedians": dict(zip(NUM, model[0].named_transformers_["numeric"].statistics_.tolist())),
            "python": platform.python_version(), "versions": {pkg: version(pkg) for pkg in
                ["numpy", "pandas", "scikit-learn", "scipy", "joblib", "onnx", "onnxruntime", "skl2onnx"]}}
    (ROOT / "reports" / "build.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    print("Done", info["versions"])


if __name__ == "__main__":
    main()
