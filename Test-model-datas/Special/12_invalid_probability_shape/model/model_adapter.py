from pathlib import Path
import numpy as np
from joblib import load

model = load(Path(__file__).with_name("model.joblib"))

def predict(X):
    return model.predict(X)

def predict_proba(X):
    binary = model.predict_proba(X)
    return np.column_stack((binary, np.zeros(len(binary))))
