from pathlib import Path

from catboost import CatBoostClassifier

model = CatBoostClassifier().load_model(str(Path(__file__).with_name('model.cbm')))


def model_input(frame):
    features = frame.loc[:, model.feature_names_].copy()
    for name in ('Sex', 'Embarked', 'Cabin'):
        features[name] = features[name].fillna('__missing__').astype(str)
    return features


def predict(frame):
    return model.predict(model_input(frame), thread_count=1)


def predict_proba(frame):
    return model.predict_proba(model_input(frame), thread_count=1)
