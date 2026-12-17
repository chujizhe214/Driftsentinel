"""Run the app offline in a temporary workspace, test restore, and save an importable ZIP.
SPDX-License-Identifier: MIT (code). Data attribution and changes in README.md.
"""
import csv
import io
import json
import os
import secrets
import sys
import time
import zipfile
from tempfile import TemporaryDirectory

from prepare import ROOT, LABEL, SEED
import pandas as pd
from fastapi.testclient import TestClient

MODEL = ROOT / "model" / "beijing_pm25_6h.onnx"
MAPPING = json.loads((ROOT / "model" / "mapping.json").read_text(encoding="utf8"))
ORIGIN = "http://127.0.0.1:8010"
NOTICE = """Song Chen (2017). Beijing Multi-Site Air Quality. UCI Machine Learning Repository.
https://doi.org/10.24432/C5RK5G
Data and adapted model under CC BY 4.0 https://creativecommons.org/licenses/by/4.0/
Modified for DriftSentinel testing. Inputs renamed and selected, weekday derived, missing
wind directions encoded as unknown. Label = PM2.5 >= 75 ug/m3 six hours later at the
same station. Model locally trained on 2013-03 to 2014-02 with scikit-learn HistGradientBoostingClassifier.
Reference sampled from the next year, monthly comparisons from 2015-03 to 2017-02.
Not an official UCI model or a health forecast.
"""


def checked(response):
    if not response.is_success:
        raise RuntimeError(f"{response.request.url} {response.status_code} {response.text[:400]}")
    return response.json()


def new_account(client, username):
    client.cookies.clear()
    checked(client.post("/api/auth/register", json={"username": username, "password": secrets.token_urlsafe(18)}))
    assert not checked(client.get("/api/batch-trends"))


def validate(client, mid, reference):
    info = checked(client.post(f"/api/models/{mid}/validate", json={"dataset_id": reference}))
    assert info["status"] == "ready" and info["hasProba"] and info["lastValidation"]["ok"]


def run(client, payload):
    job = checked(client.post("/api/experiments", json=payload))
    for _ in range(1200):
        item = checked(client.get("/api/experiments/" + job["id"]))
        if item["status"] == "completed":
            return item
        if item["status"] in ("cancelled", "failed"):
            raise RuntimeError(item.get("error"))
        time.sleep(0.15)
    raise TimeoutError(payload["name"])


def summarize(path, result):
    scene = result["scenarios"][0]
    ev = scene["evaluation"]
    metrics = ev["metrics"] or {}
    psi = max(scene["fields"], key=lambda x: x["psi"])
    gap = max(scene["fields"], key=lambda x: x["missing"])
    label = pd.read_csv(path).get(LABEL)
    assert (label is None) == (scene["f1Drop"] is None)
    return dict(file=path.name, rows=result["currentRows"], baselineF1=result["baseline"]["metrics"]["f1"],
                f1=metrics.get("f1"), f1Drop_pp=scene["f1Drop"]*100 if label is not None else None,
                impacted=scene["impacted"], auc=metrics.get("auc"),
                actualPositiveRate=label.mean() if label is not None else None,
                predictedPositiveRate=ev["positiveRate"], maxPSIField=psi["name"], maxPSI=psi["psi"],
                mostMissingField=gap["name"] if gap["missing"] else "", maxMissing=gap["missing"])


def save_csv(name, rows):
    with (ROOT / "reports" / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def calibrate(client, ids):
    assert len(checked(client.get("/api/batch-trends"))) == len(ids) == 24
    url = "/api/experiments/" + ids[-1] + "/calibration-batches"
    assert [r["id"] for r in checked(client.get(url))] == ids
    return checked(client.post(url, json={"experiment_ids": ids}))


def build(client):
    new_account(client, "air_build")
    rules = checked(client.get("/api/rules"))
    print("Rules", rules, flush=True)
    files = sorted((ROOT / "datas").glob("*.csv"))
    assert len(files) == 25
    datasets = []
    for n, path in enumerate(files):
        role = "current" if n else "reference"
        name = path.stem[-7:] + " 北京空气" if n else "北京空气 · 年度基准"
        record = checked(client.post("/api/datasets", params={"role": role},
                                     files={"file": (path.name, path.read_bytes(), "text/csv")}))
        updated = checked(client.patch("/api/datasets/" + record["id"], json={"name": name, "label": LABEL}))
        assert updated["role"] == role and updated["label"] == LABEL and updated["name"] == name
        datasets.append(updated["id"])
    meta = dict(name="北京空气 PM2.5 · 6h", version="1.0", positive_class="1", negative_class="0")
    model = checked(client.post("/api/models/onnx", files={"file": (MODEL.name, MODEL.read_bytes())},
                                data={"metadata": json.dumps(meta)}))
    mid = model["id"]
    checked(client.put(f"/api/models/{mid}/onnx-mapping", json=MAPPING))
    validate(client, mid, datasets[0])
    print("Datasets and model ready", flush=True)
    ids, rows = [], []
    for path, current in zip(files[1:], datasets[1:], strict=True):
        payload = dict(mode="compare", name="北京空气 · " + path.stem[-7:], rules=rules,
                       dataset_id=datasets[0], current_dataset_id=current, model_id=mid,
                       label=LABEL, current_label=LABEL)
        item = run(client, payload)
        ids.append(item["id"])
        row = summarize(path, item["result"])
        rows.append(row)
        print(path.name, round(row["f1"], 4), row["impacted"], flush=True)
    save_csv("metrics.csv", rows)
    report = calibrate(client, ids)
    (ROOT / "reports" / "calibration.json").write_text(
        json.dumps({"rules": rules, "calibration": report}, ensure_ascii=False, indent=2), encoding="utf8")
    export = client.get("/api/workspace/export")
    export.raise_for_status()
    buf = io.BytesIO(export.content)
    with zipfile.ZipFile(buf, "a", compression=zipfile.ZIP_DEFLATED) as archive:
        records = json.loads(archive.read("workspace.json"))["records"]
        assert not records["settings"] and not records["predictions"]
        assert len(records["models"]) == 1 and len(records["datasets"]) == 25
        archive.writestr("SOURCE.txt", NOTICE)
    new_account(client, "air_restore")
    result = checked(client.post("/api/workspace/import", files={"file": ("air.zip", buf.getvalue(), "application/zip")}))
    print("Restored", result, flush=True)
    assert (result["datasets"], result["models"], result["experiments"], result["unavailable"]) == (25, 1, 24, 0)
    assert checked(client.get("/api/rules")) == rules
    assert calibrate(client, ids) == report
    validate(client, mid, datasets[0])
    (ROOT / "DriftSentinel-Beijing.zip").write_bytes(buf.getvalue())
    print("Verified ZIP", flush=True)
    return rules


def check_extras(rules):
    from backend.analytics import read_csv, run_comparison, run_experiment
    from backend.onnx_model import load_model
    from backend.schemas import RunRequest
    predictor = load_model(MODEL, MAPPING, "1", "0")
    reference = read_csv((ROOT / "datas" / "00_reference.csv").read_bytes())
    model = {"positiveClass": "1", "negativeClass": "0"}

    def compare(base, path):
        current = read_csv(path.read_bytes())
        request = dict(mode="compare", dataset_id="base", model_id="air", rules=rules, label=LABEL,
                       current_label=LABEL if LABEL in current else None, field_settings={})
        result = run_comparison(base, current, model, request, lambda *_: None, lambda: False, predictor=predictor)
        return summarize(path, result)

    rows = [compare(reference, path) for path in sorted((ROOT / "extras").glob("*.csv"))]
    save_csv("extras.csv", rows)
    print("Verified extra comparisons", len(rows), flush=True)

    # A matched negative control, reusing the held-out days in control_same_year only.
    folder = ROOT / "control"
    folder.mkdir(exist_ok=True)
    held = pd.read_csv(ROOT / "extras" / "control_same_year.csv")
    left = held.sample(frac=0.5, random_state=SEED).sort_index()
    left.to_csv(folder / "reference.csv", index=False, lineterminator="\n")
    held.drop(left.index).to_csv(folder / "current.csv", index=False, lineterminator="\n")
    control = compare(read_csv((folder / "reference.csv").read_bytes()), folder / "current.csv")
    save_csv("control.csv", [control])
    print("Control", control, flush=True)

    # The stress test uses separate simulated variations. Never mix these into the real batches.
    tests = [("mean_shift", "PM25", 35), ("variance", "TEMP", 50), ("categorical", "wd", 55),
             ("missing", "PM25", 40), ("outlier", "PM10", 10)]
    scenarios = [dict(id=kind, type=kind, field=field, strength=value, category="NE" if field == "wd" else None)
                 for kind, field, value in tests]
    request = RunRequest(name="模拟压力测试", dataset_id="base", model_id="air", seed=SEED,
                         rules=rules, label=LABEL, scenarios=scenarios, sweep=True).model_dump()
    stress = run_experiment(reference, model, request, lambda *_: None, lambda: False, predictor=predictor)
    save_csv("stress.csv", [dict(type=row["type"], field=row["field"], strength=row["strength"],
                                  f1=row["evaluation"]["metrics"]["f1"], maxPSI=row["maxPsi"],
                                  f1Drop_pp=100*row["f1Drop"]) for row in stress["scenarios"]])
    print("Verified stress scenarios", len(stress["scenarios"]), flush=True)


def main():
    sys.path.insert(0, str(ROOT.parents[2]))
    with TemporaryDirectory(prefix="driftsentinel-air-") as workspace:
        os.environ.update(DRIFTSENTINEL_DATA_DIR=workspace, DRIFTSENTINEL_PUBLIC_ORIGIN=ORIGIN,
                          DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS="1")
        from backend.app import app
        with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 50000)) as client:
            rules = build(client)
        check_extras(rules)


if __name__ == "__main__":
    main()
