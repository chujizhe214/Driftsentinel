from pathlib import Path

from xgboost import Booster, DMatrix

model = Booster()
model.load_model(Path(__file__).with_name('model.ubj'))


def predict_proba(frame):
    return model.predict(DMatrix(frame.loc[:, model.feature_names]))


def predict(frame):
    return (predict_proba(frame) > 0.5).astype(int)
