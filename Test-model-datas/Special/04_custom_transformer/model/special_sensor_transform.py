import numpy as np
from sklearn.base import BaseEstimator, TransformerMixin

class SignedLogTransformer(TransformerMixin, BaseEstimator):
    def fit(self, X, y=None):
        self.feature_names_in_ = np.asarray(X.columns, dtype=object)
        return self

    def transform(self, X):
        values = np.asarray(X.loc[:, self.feature_names_in_], dtype=float)
        return np.sign(values) * np.log1p(np.abs(values))
