"""Require an input column absent from the built-in demo dataset."""


def predict(X):
    if 'delivery_days' not in X:
        raise ValueError('模型缺少输入字段：delivery_days')
    return (X['delivery_days'].to_numpy() > 5).astype(int)
