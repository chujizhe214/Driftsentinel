from pathlib import Path
from joblib import load

model = load(Path(__file__).with_name("model.joblib"))

def predict(X):
    return model.predict(X)

def predict_proba(X):
    return model.predict_proba(X)[:, list(model.classes_).index(1)]
