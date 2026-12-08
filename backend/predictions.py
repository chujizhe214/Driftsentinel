"""Join saved predictions to each observed batch by the original CSV identifier."""

import numpy as np
import pandas as pd

from .analytics import class_values, evaluate_predictions, read_csv


def identifiers(frame, column, source):
    if column not in frame:
        raise ValueError(f'{source}缺少业务 ID 列「{column}」')
    values = frame[column]
    if values.isna().any() or values.astype(str).str.strip().eq('').any():
        raise ValueError(f'{source}的业务 ID 列「{column}」有空值')
    # Older snapshots have inferred types. Use the stored representation for those rows.
    ids = values if pd.api.types.is_object_dtype(values) else class_values(values)
    ids = pd.Index(ids)
    duplicates = ids[ids.duplicated()].unique()
    if len(duplicates):
        raise ValueError(f'{source}的业务 ID 重复（{len(duplicates)} 个）')
    return ids


def evaluate_batch(frame, label, table, mapping, model, side):
    content = frame.attrs.get('csv_source')
    source_frame = read_csv(content, as_text=True) if content else frame
    data_ids = identifiers(source_frame, mapping.data_id_column, f'{side}数据')
    prediction_ids = identifiers(table, mapping.prediction_id_column, f'{side}预测 CSV')
    missing = data_ids.difference(prediction_ids, sort=False)
    extra = prediction_ids.difference(data_ids, sort=False)
    if len(missing) or len(extra):
        message = f'{side}业务 ID 无法完整对齐：{len(missing)} 行缺少预测，{len(extra)} 条预测没有对应数据。'
        if not content:
            message += '这份数据为旧导入记录。如 ID 含前导零或 NA 等文本，请重新上传原 CSV。'
        raise ValueError(message)

    columns = [mapping.class_column]
    if mapping.probability_column:
        columns.append(mapping.probability_column)
    for column in columns:
        if column not in table:
            raise ValueError(f'{side}预测 CSV 缺少列「{column}」')
    ordered = table.iloc[prediction_ids.get_indexer(data_ids)]
    classes = ordered[mapping.class_column].to_numpy()
    proba = None
    if mapping.probability_column:
        proba = pd.to_numeric(ordered[mapping.probability_column], errors='coerce').to_numpy(dtype=float)
    try:
        # Compare original label strings when available, including numeric-looking class codes.
        truth = frame
        if content and label and label in source_frame:
            truth = source_frame[[label]].replace({'': np.nan})
        return evaluate_predictions(truth, label, model, classes, proba)
    except ValueError as error:
        raise ValueError(f'{side}预测 CSV：{error}') from error
