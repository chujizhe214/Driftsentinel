"""Reproducible tabular stress tests, statistical tests and model evaluation."""
import json
from itertools import combinations
import time
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency, ks_2samp
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score, roc_curve, confusion_matrix

HIGH_CARDINALITY_THRESHOLD = 50


def clean(value):
    """Convert numpy / pandas values to strictly valid JSON."""
    return json.loads(json.dumps(value, default=lambda x: x.item() if isinstance(x, np.generic) else str(x), allow_nan=False))


def read_csv(content: bytes, *, as_text=False, keep_source=False) -> pd.DataFrame:
    from io import StringIO
    if not content or len(content) > 30 * 1024 * 1024:
        raise ValueError('请选择非空 CSV，文件最大为 30 MB。')
    text = None
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    if text is None:
        raise ValueError('无法识别编码，请将 CSV 保存为 UTF-8。')
    import csv
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
        records = list(csv.reader(StringIO(text), dialect))
        records = [r for r in records if any(v.strip() for v in r)]
        if len(records) < 2:
            raise ValueError('CSV 需要表头和至少 30 行数据。')
        headers = [s.strip() for s in records[0]]
        if any(not h for h in headers) or len(set(headers)) != len(headers):
            raise ValueError('列名不能为空或重复，请检查 CSV 表头。')
        if len(headers) < 2 or len(headers) > 200:
            raise ValueError('CSV 需要 2–200 列。')
        if any(len(r) != len(headers) for r in records[1:]):
            raise ValueError('CSV 行的列数与表头不一致，请检查引号和分隔符。')
        if not 30 <= len(records)-1 <= 50000:
            raise ValueError('第一版支持 30–50,000 行数据。')
        if as_text:
            return pd.DataFrame(records[1:], columns=headers)
        frame = pd.read_csv(StringIO(text), dialect=dialect, skip_blank_lines=True)
        if len(frame) != len(records) - 1:
            normalized = StringIO()
            csv.writer(normalized).writerows(records)
            normalized.seek(0)
            frame = pd.read_csv(normalized)
        frame.columns = headers
        for col in headers:
            if frame[col].dtype == 'object':
                frame[col] = frame[col].map(lambda v: v.strip() if isinstance(v, str) else v).replace('', np.nan)
                numeric = pd.to_numeric(frame[col], errors='coerce')
                if numeric.notna().sum() == frame[col].notna().sum():
                    frame[col] = numeric
            if pd.api.types.is_numeric_dtype(frame[col]):
                frame[col] = frame[col].replace([np.inf, -np.inf], np.nan)
        if keep_source:
            frame.attrs['csv_source'] = content
        return frame
    except (csv.Error, pd.errors.ParserError) as exc:
        raise ValueError('CSV 格式有误，请检查分隔符与引号。') from exc


def field_type(series):
    return 'numeric' if pd.api.types.is_numeric_dtype(series) and series.notna().any() else 'categorical'


def category_values(series):
    # Missing entries can make pandas read integer category codes as floats.
    values = series.astype('string')
    if pd.api.types.is_float_dtype(series):
        values = values.str.replace(r'\.0$', '', regex=True)
    return values


def reference_field(series, typ):
    non_missing = series.dropna()
    item = {'type': typ, 'missingCount': len(series) - len(non_missing), 'count': len(series)}
    if typ == 'numeric':
        values = non_missing.astype(float)
        edges = np.unique(np.quantile(values, np.linspace(0, 1, 11))) if len(values) else np.array([])
        item.update(values=values, edges=edges, unique=int(non_missing.nunique()))
        if len(edges) > 1:
            bin_edges = edges.copy()
            bin_edges[0], bin_edges[-1] = -np.inf, np.inf
            item['distributionCounts'] = np.histogram(values, bin_edges)[0]
    else:
        values = category_values(non_missing).astype(str)
        counts = values.value_counts(sort=False).astype(int)
        item.update(distributionCounts=counts, unique=len(counts))
    return item


def omitted(settings):
    return {name for name, role in (settings or {}).items() if role in ('exclude', 'id', 'time')}


def prepare_reference(reference, label=None, *, on_field=None, settings=None):
    prepared = {}
    excluded = omitted(settings)
    for name in reference:
        if name == label or name in excluded:
            continue
        series = reference[name]
        prepared[name] = reference_field(series, (settings or {}).get(name) or field_type(series))
        if on_field:
            on_field(len(prepared))
    return prepared


def profile(frame: pd.DataFrame, settings=None):
    settings = settings or {}
    if set(settings) - set(frame.columns):
        raise ValueError('字段配置包含不存在的列')
    fields = []
    for name in frame:
        s = frame[name]
        typ = field_type(s)
        if settings.get(name) == 'numeric' and typ != 'numeric':
            raise ValueError(f'{name} 含非数值内容或全部为空，无法设为数值字段')
        if settings.get(name) == 'categorical':
            typ = 'categorical'
        item = {'name': name, 'type': typ, 'unique': int(s.nunique()), 'missing': float(s.isna().mean()), 'count': int(s.notna().sum())}
        if typ == 'numeric':
            x = s.dropna().astype(float)
            item.update(mean=float(x.mean()), std=float(x.std(ddof=0)), min=float(x.min()), max=float(x.max()),
                        median=float(x.median()), q25=float(x.quantile(.25)), q75=float(x.quantile(.75)))
        else:
            counts = category_values(s).fillna('∅ 缺失').value_counts().head(12)
            item['categories'] = [{'name': str(k), 'count': int(v), 'share': float(v/len(s))} for k, v in counts.items()]
        fields.append(item)
    labels = [str(c) for c in frame.columns if frame[c].nunique() == 2 and frame[c].notna().all()]
    return {'rows': len(frame), 'columns': len(frame.columns), 'missing': float(frame.isna().sum().sum()/frame.size),
            'duplicates': int(frame.duplicated().sum()), 'fields': fields, 'labelCandidates': labels,
            'preview': frame.head(8).astype(object).where(frame.head(8).notna(), None).to_dict('records')}


def generate(frame, config, seed):
    rng = np.random.default_rng(seed)
    out = frame.copy(deep=True).reset_index(drop=True)
    field, strength, typ = config['field'], config['strength'], config['type']
    if field not in frame:
        raise ValueError(f'找不到场景字段 {field}')
    s = frame[field]
    if typ in ('mean_shift', 'variance', 'outlier') and field_type(s) != 'numeric':
        raise ValueError(f'{field} 不是数值字段')
    if typ == 'mean_shift':
        # A zero mean still needs an interpretable, effective perturbation.
        scale = abs(float(s.mean())) or float(s.std(ddof=0)) or 1.
        out[field] = s.astype(float).to_numpy() + scale * strength / 100
    elif typ == 'variance':
        mean = float(s.mean())
        out[field] = mean + (s.astype(float).to_numpy()-mean) * np.sqrt(1+strength/100)
    elif typ == 'missing':
        # Strength is the target total missing rate, not an increment.
        needed = max(0, round(len(out)*strength/100)-int(s.isna().sum()))
        available = np.flatnonzero(out[field].notna().to_numpy())
        out.loc[rng.choice(available, min(needed, len(available)), replace=False), field] = np.nan
    elif typ == 'outlier':
        ids = rng.choice(len(out), round(len(out)*strength/100), replace=False)
        out[field] = out[field].astype(float)
        center, spread = float(s.mean()), float(s.std(ddof=0)) or 1.
        out.loc[ids, field] = center + rng.choice([-1, 1], len(ids))*spread*rng.uniform(5, 10, len(ids))
    elif typ == 'categorical':
        if field_type(s) != 'categorical' and not config.get('categorical_override'):
            raise ValueError(f'{field} 不是类别字段')
        if s.nunique() > HIGH_CARDINALITY_THRESHOLD:
            raise ValueError(f'{field} 有超过 {HIGH_CARDINALITY_THRESHOLD} 个类别，仅提供 PSI，不能用于类别比例场景。')
        category = str(config.get('category', ''))
        matches = category_values(s).fillna('∅ 缺失').to_numpy() == category
        yes = np.flatnonzero(matches)
        no = np.flatnonzero(~matches)
        if not len(yes) or not len(no):
            raise ValueError('类别比例场景需要选择一个有样本且不是唯一值的类别。')
        n = round(len(out)*strength/100)
        ids = np.concatenate([rng.choice(yes, n, replace=True), rng.choice(no, len(out)-n, replace=True)])
        rng.shuffle(ids)
        # Resample entire rows so observed feature/label relations stay paired.
        out = frame.iloc[ids].copy().reset_index(drop=True)
    return out


def distribution(reference, current, typ):
    present = current.dropna().astype(float) if typ == 'numeric' else category_values(current.dropna()).astype(str)
    return field_distribution(reference_field(reference, typ), present, len(current))


def field_distribution(reference, present, current_count, current_counts=None):
    category_stats = {}
    typ = reference['type']
    reference_count = reference['count']
    reference_missing = reference['missingCount']
    current_missing = current_count - len(present)
    if typ == 'numeric':
        edges = reference['edges']
        if len(edges) == 1:
            value = edges[0]
            labels = [f'< {value:.3g}', f'= {value:.3g}', f'> {value:.3g}']
            ca = [0, reference_count - reference_missing, 0]
            cb = [int((present < value).sum()), int((present == value).sum()), int((present > value).sum())]
        elif len(edges) > 1:
            labels = [f'[{lo:.6g}, {hi:.6g})' for lo, hi in zip(edges, edges[1:])]
            if len(labels) == 1:
                labels = ['全部非缺失值']
            else:
                labels[0], labels[-1] = f'< {edges[1]:.6g}', f'≥ {edges[-2]:.6g}'
            bin_edges = edges.copy()
            bin_edges[0], bin_edges[-1] = -np.inf, np.inf
            ca = reference['distributionCounts'].tolist()
            cb = np.histogram(present, bin_edges)[0].tolist()
        else:
            labels, ca, cb = [], [], []
    else:
        reference_counts = reference['distributionCounts']
        current_counts = current_counts if current_counts is not None else present.value_counts(sort=False).astype(int)
        category_index = reference_counts.index.append(
            current_counts.index.difference(reference_counts.index, sort=False)
        )
        # PSI uses every category. Only the chart combines the long tail.
        full_a = reference_counts.reindex(category_index, fill_value=0)
        full_b = current_counts.reindex(category_index, fill_value=0)
        new = full_a == 0
        category_stats = {
            'categoryCount': len(category_index),
            'newCategories': int(new.sum()),
            'lostCategories': int((full_b == 0).sum()),
            'newCategoryShare': float(full_b[new].sum()) / current_count,
        }
        categories = (full_a + full_b).sort_values(ascending=False).head(12).index
        labels = categories.tolist()
        ca, cb = full_a.loc[categories].tolist(), full_b.loc[categories].tolist()
        if len(category_index) > len(categories):
            labels.append('其他')
            ca.append(reference_count - reference_missing - sum(ca))
            cb.append(current_count - current_missing - sum(cb))
    labels.append('缺失')
    ca.append(reference_missing)
    cb.append(current_missing)
    pa, pb = np.array(ca, dtype=float)/reference_count, np.array(cb, dtype=float)/current_count
    # Add epsilon then renormalize: finite PSI even for previously unseen values.
    if typ == 'categorical' and len(category_index) > 12:
        psi_a = np.append(full_a.to_numpy(), reference_missing) / reference_count
        psi_b = np.append(full_b.to_numpy(), current_missing) / current_count
    else:
        psi_a, psi_b = pa, pb
    ea, eb = np.clip(psi_a, 1e-6, None), np.clip(psi_b, 1e-6, None)
    ea /= ea.sum(); eb /= eb.sum()
    psi = float(np.sum((eb-ea)*np.log(eb/ea)))
    return {'labels': labels, 'reference': pa.tolist(), 'current': pb.tolist(), 'psi': psi, **category_stats}


def benjamini_hochberg(pvalues):
    """Return monotonic Benjamini-Hochberg adjusted p-values in the input order."""
    valid = sorted((pvalue, index) for index, pvalue in enumerate(pvalues) if pvalue is not None)
    adjusted = [None] * len(pvalues)
    total = len(valid)
    running = 1.0
    for rank in range(total, 0, -1):
        pvalue, index = valid[rank - 1]
        running = min(running, pvalue * total / rank, 1.0)
        adjusted[index] = running
    return adjusted


def threshold_hit(family, value, threshold):
    if family == 'pvalue':
        return value is not None and value < threshold
    if family == 'missing':
        return value > threshold
    return value >= threshold


def field_missing_thresholds(rules, request):
    return {entry['field']: entry['threshold'] for entry in rules.get('field_missing', [])
            if entry['dataset_id'] == request.get('dataset_id') and entry['model_id'] == request.get('model_id')}


def psi_performance_rule(rules, request):
    return next((entry for entry in rules.get('psi_performance', [])
                 if entry['dataset_id'] == request.get('dataset_id') and entry['model_id'] == request.get('model_id')), None)


def psi_performance_result(rule, values):
    if rule is None or rule['field'] not in values:
        return None
    fields = [rule['field']]
    if rule.get('second_field'):
        if rule['second_field'] not in values:
            return None
        fields.append(rule['second_field'])
    field = max(fields, key=values.get)
    value = values[field]
    return {'field': field, 'threshold': rule['threshold'], 'psi': value,
            **({'fields': fields} if len(fields) > 1 else {}),
            'triggered': threshold_hit('psi', value, rule['threshold'])}


def detect(reference, current, label, rules, *, on_field=None, missing_thresholds=None,
           prepared_reference=None):
    missing_thresholds = missing_thresholds or {}
    fields = []
    for name in reference:
        if name == label or (prepared_reference is not None and name not in prepared_reference):
            continue
        a, b = reference[name], current[name]
        prepared = prepared_reference[name] if prepared_reference is not None else reference_field(a, field_type(a))
        typ = prepared['type']
        present = b.dropna().astype(float) if typ == 'numeric' else category_values(b.dropna()).astype(str)
        missing_count = len(b) - len(present)
        current_counts = present.value_counts(sort=False).astype(int) if typ == 'categorical' else None
        dist = field_distribution(prepared, present, len(b), current_counts)
        statistic, pvalue = None, None
        method = 'ks' if typ == 'numeric' else 'chi_square'
        method_note = None
        if typ == 'numeric':
            if min(len(prepared['values']), len(present)) >= 2:
                res = ks_2samp(prepared['values'], present, method='asymp')
                statistic, pvalue = float(res.statistic), float(res.pvalue)
        else:
            reference_counts = prepared['distributionCounts']
            cats = reference_counts.index.append(
                current_counts.index.difference(reference_counts.index, sort=False)
            )
            if len(cats) > HIGH_CARDINALITY_THRESHOLD:
                method = 'psi_only'
                method_note = '高基数类别，仅提供 PSI'
            else:
                if prepared['missingCount'] or missing_count:
                    cats = cats.union(pd.Index(['∅']), sort=False)
                reference_counts = reference_counts.reindex(cats, fill_value=0)
                current_counts = current_counts.reindex(cats, fill_value=0)
                if prepared['missingCount'] or missing_count:
                    reference_counts.loc['∅'] += prepared['missingCount']
                    current_counts.loc['∅'] += missing_count
                if len(cats) > 1:
                    counts = np.vstack((reference_counts.to_numpy(), current_counts.to_numpy()))
                    expected = np.outer(counts.sum(axis=1), counts.sum(axis=0)) / counts.sum()
                    if (expected < 5).any():
                        method = 'psi_only'
                        method_note = '类别期望频数过低，仅提供 PSI'
                    else:
                        statistic, pvalue, _, _ = chi2_contingency(counts, correction=False)
                        statistic, pvalue = float(statistic), float(pvalue)
        missing = missing_count / len(b)
        missing_threshold = missing_thresholds.get(name, rules['missing'])
        fields.append({'name': name, 'type': typ, 'psi': dist['psi'], 'method': method,
                       **({'methodNote': method_note} if method_note else {}),
                       'statistic': statistic, 'pvalue': pvalue, 'missing': missing,
                       'missingThreshold': missing_threshold,
                       'referenceMissing': prepared['missingCount'] / len(a), 'risk': 'stable',
                       'distribution': dist})
        if on_field:
            on_field(len(fields))

    adjusted = benjamini_hochberg([field['pvalue'] for field in fields])
    for field, adjusted_pvalue in zip(fields, adjusted):
        field['adjustedPvalue'] = adjusted_pvalue
        field['risk'] = (
            'critical'
            if threshold_hit('psi', field['psi'], rules['critical'])
            else 'warning'
            if (
                threshold_hit('psi', field['psi'], rules['warning'])
                or threshold_hit('missing', field['missing'], field['missingThreshold'])
                or threshold_hit('pvalue', adjusted_pvalue, rules['pvalue'])
            )
            else 'stable'
        )
    return sorted(fields, key=lambda f: f['psi'], reverse=True)


def load_predictor(model):
    if model['kind'] == 'builtin':
        data = json.loads(Path(model['path']).read_text(encoding='utf-8'))
        required = [f['name'] for f in data['numeric']+data['categorical']]
        def predict(frame):
            missing = [c for c in required if c not in frame]
            if missing:
                raise ValueError('内置模型缺少输入字段：' + ', '.join(missing))
            columns = []
            for f in data['numeric']:
                values = pd.to_numeric(frame[f['name']], errors='coerce').fillna(f['median'])
                columns.append((values.to_numpy()-f['mean'])/f['scale'])
            for f in data['categorical']:
                for category in f['categories']:
                    columns.append((frame[f['name']].astype(str) == category).astype(float).to_numpy())
            z = np.column_stack(columns) @ np.array(data['coefficients']) + data['intercept']
            proba = 1 / (1+np.exp(-np.clip(z, -700, 700)))
            classes = np.where(proba >= .5, model['positiveClass'], model['negativeClass'])
            return classes, proba
        return predict


def class_values(values):
    return pd.Series(values).map(lambda v: str(int(v)) if isinstance(v, (float, np.floating)) and np.isfinite(v) and v.is_integer() else str(v))


def validate_output(classes, proba, n, model):
    if classes.ndim != 1 or len(classes) != n:
        raise ValueError('predict 必须返回长度与样本数一致的一维数组')
    values = class_values(classes)
    allowed = {str(model['positiveClass']), str(model['negativeClass'])}
    if not set(values.unique()).issubset(allowed):
        raise ValueError('预测类别与模型配置的正类/负类不一致')
    if proba is not None:
        if len(proba) != n or not np.isfinite(proba).all() or ((proba < 0) | (proba > 1)).any():
            raise ValueError('预测概率必须是与样本等长的 0–1 有限数值')
    return (values == str(model['positiveClass'])).astype(int).to_numpy(), proba


def evaluate(frame, label, model, predictor, *, f1_only=False):
    if not predictor:
        return None
    classes, proba = predictor(frame.drop(columns=[label], errors='ignore'))
    return evaluate_predictions(frame, label, model, classes, proba, f1_only=f1_only)


def evaluate_predictions(frame, label, model, classes, proba, *, f1_only=False):
    pred, proba = validate_output(np.asarray(classes), proba, len(frame), model)
    result = {'positiveRate': float(pred.mean()), 'probability': None, 'metrics': None,
              'reason': '未选择有效的二分类真实标签，仅分析预测分布。'}
    if proba is not None and not f1_only:
        counts, _ = np.histogram(proba, bins=np.linspace(0,1,11))
        result['probability'] = (counts/len(proba)).tolist()
    if label and label in frame:
        values = frame[label]
        mapped = class_values(values)
        allowed = {str(model['positiveClass']), str(model['negativeClass'])}
        if values.notna().all() and set(mapped.unique()).issubset(allowed) and len(mapped.unique()) == 2:
            y = (mapped == str(model['positiveClass'])).astype(int).to_numpy()
            f1 = float(f1_score(y, pred, zero_division=0))
            if f1_only:
                return {'metrics': {'f1': f1}}
            metrics = {'accuracy': float(accuracy_score(y,pred)), 'precision': float(precision_score(y,pred,zero_division=0)),
                       'recall': float(recall_score(y,pred,zero_division=0)), 'f1': f1,
                       'auc': float(roc_auc_score(y,proba)) if proba is not None else None,
                       'confusion': confusion_matrix(y,pred,labels=[0,1]).tolist(), 'roc': None}
            if proba is not None:
                fpr,tpr,_=roc_curve(y,proba)
                ids=np.unique(np.linspace(0,len(fpr)-1,min(80,len(fpr))).astype(int))
                metrics['roc']=[{'x':float(fpr[i]),'y':float(tpr[i])} for i in ids]
            result.update(metrics=metrics, reason=None)
    return result


def batch_signals(result):
    """Signed rate changes against this experiment's own reference, and binned TV."""
    reference = result.get('baseline') or {}
    current = result['scenarios'][0].get('evaluation') or {}

    def actual_rate(evaluation):
        matrix = (evaluation.get('metrics') or {}).get('confusion')
        if not matrix:
            return None
        total = sum(map(sum, matrix))
        return sum(matrix[1]) / total if total else None

    def delta(before, after):
        return after - before if before is not None and after is not None else None

    left, right = reference.get('probability'), current.get('probability')
    distance = None
    if left and right and len(left) == len(right):
        distance = sum(abs(a - b) for a, b in zip(left, right)) / 2
    return {'predictionDelta': delta(reference.get('positiveRate'), current.get('positiveRate')),
            'actualDelta': delta(actual_rate(reference), actual_rate(current)),
            'probabilityDistance': distance}


CALIBRATION_THRESHOLDS = {
    'psi': (.05, .1, .15, .2, .25, .3, .4, .5),
    'pvalue': (.001, .005, .01, .025, .05, .1),
    'missing': (.02, .05, .1, .15, .2, .3),
    'prediction_change': (.01, .02, .05, .1, .15, .2, .25, .3, .4, .5),
}
CALIBRATION_CRITERIA = {'minScenariosPerClass': 2, 'minRecall': .5, 'maxFalseAlarm': .25}


def calibration_cases(results, baseline, rules, family, field=None):
    cases = []
    skipped = 0
    for result in results:
        typ = result['type']
        if typ == 'control' or family == 'pvalue' and typ == 'missing':
            continue
        if family == 'missing' and typ not in ('missing', 'observed') and not any(step['type'] == 'missing' for step in result.get('steps', [])):
            continue
        if field is not None and family == 'missing' and typ != 'observed' and (typ != 'missing' or result['field'] != field):
            continue
        evaluation = result['evaluation']
        if not evaluation or evaluation['metrics'] is None:
            skipped += 1
            continue
        if family == 'psi' and field is not None:
            value = result.get('fieldPsi', {}).get(field)
        elif family == 'psi':
            value = result['maxPsi']
        elif family == 'pvalue':
            # Older results may lack the adjusted field. An explicit null means no usable test.
            value = result.get('minAdjustedPvalue', result.get('minPvalue'))
        elif family == 'prediction_change':
            change = result.get('predictionDelta')
            if change is None:
                skipped += 1
                continue
            value = abs(change)
        elif field is None:
            value = result['maxMissing']
        else:
            missing = result.get('fieldMissing')
            value = (missing.get(field) if missing is not None else
                     next((entry['missing'] for entry in result.get('fields', []) if entry['name'] == field), None))
        if field is not None and value is None:
            skipped += 1
            continue
        drop = result['f1Drop'] if typ == 'observed' else baseline['metrics']['f1'] - evaluation['metrics']['f1']
        affected = drop >= rules['impact']
        cases.append((affected, value))
    return cases, skipped


def calibration_score(cases, family, threshold):
    tp = fp = fn = tn = 0
    for affected, value in cases:
        detected = threshold_hit(family, value, threshold)
        tp += int(detected and affected)
        fp += int(detected and not affected)
        fn += int(not detected and affected)
        tn += int(not detected and not affected)
    return {'threshold': threshold, 'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
            'recall': tp / (tp + fn) if tp + fn else None,
            'precision': tp / (tp + fp) if tp + fp else None,
            'falseAlarm': fp / (fp + tn) if fp + tn else None,
            'missRate': fn / (tp + fn) if tp + fn else None,
            'f1': 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None}


def calibration_issue(score, skipped, partition):
    minimum = CALIBRATION_CRITERIA['minScenariosPerClass']
    if skipped:
        return f'{partition}有 {skipped} 个场景无法计算有效 F1，请检查场景、数据与模型。'
    if min(score['tp'] + score['fn'], score['fp'] + score['tn']) < minimum:
        return f'{partition}至少需要 {minimum} 个达到 F1 影响标准的场景和 {minimum} 个未达到标准的场景。可尝试增加不同字段或不同强度的场景。'
    if score['recall'] < CALIBRATION_CRITERIA['minRecall'] or score['falseAlarm'] > CALIBRATION_CRITERIA['maxFalseAlarm']:
        return f'{partition}未同时达到检出率和告警率门槛。'
    return None


def calibration_grid(cases, family):
    """Add rounded decision boundaries only when the fixed grid misses a split."""
    grid = set(CALIBRATION_THRESHOLDS[family])
    values = sorted({value for _, value in cases if value is not None})
    lower, upper, digits = {'psi': (.01, .5, 2), 'missing': (0, 1, 2),
                            'pvalue': (.001, .5, 3), 'prediction_change': (.01, 1, 2)}[family]
    for lo, hi in zip(values, values[1:]):
        midpoint = round((lo + hi) / 2, digits)
        if not lower <= midpoint <= upper:
            continue
        def separates(t):
            return threshold_hit(family, lo, t) != threshold_hit(family, hi, t)
        if separates(midpoint) and not any(separates(t) for t in grid):
            grid.add(midpoint)
    return sorted(grid)


def pair_evidence(left, right, threshold):
    """Require each side to catch positives that the other side misses."""
    return [sum(affected and a >= threshold > b
                for (affected, a), (_, b) in zip(first, second))
            for first, second in ((left, right), (right, left))]


def select_psi_performance(results, baseline, rules):
    """Select a single field first. Only try a pair if no single field qualifies."""
    fields = sorted({field for result in results for field in result.get('fieldPsi', {})})
    selected = None
    shortlist = []
    lookup = {}

    def consider(cases, field, second=None):
        nonlocal selected
        values = sorted({value for _, value in cases})
        thresholds = [(a + b) / 2 for a, b in zip(values, values[1:])]
        if second is not None:
            # The broader OR rule must not exploit near-zero numerical noise.
            thresholds = sorted({max(CALIBRATION_THRESHOLDS['psi'][0], t) for t in thresholds})
        rows = [calibration_score(cases, 'psi', threshold) for threshold in thresholds]
        for row in rows:
            if calibration_issue(row, 0, '选阈组') is not None:
                continue
            quality = (row['f1'], -row['falseAlarm'])
            if selected is not None and quality <= selected[0]:
                continue
            extra = {}
            if second is not None:
                support = pair_evidence(lookup[field], lookup[second], row['threshold'])
                if min(support) < 2:
                    continue
                extra = {'secondField': second, 'uniqueHits': support}
            selected = (quality, {'field': field, 'rows': rows, 'count': len(cases),
                                  'candidate': row, 'validation': None, 'best': None,
                                  'reason': None, **extra})
        return rows

    for field in fields:
        cases, skipped = calibration_cases(results, baseline, rules, 'psi', field)
        if skipped:
            continue
        rows = consider(cases, field)
        if rows and min(sum(a for a, _ in cases), sum(not a for a, _ in cases)) >= 4:
            shortlist.append((max(row['f1'] or 0 for row in rows), field, cases))
    if selected is None:
        # Bound the search to at most 66 pairs, ranked on the tuning set only.
        shortlist.sort(key=lambda item: -item[0])
        lookup.update({field: cases for _, field, cases in shortlist[:12]})
        for first, second in combinations(lookup, 2):
            cases = [(affected, max(a, b)) for (affected, a), (_, b)
                     in zip(lookup[first], lookup[second])]
            consider(cases, first, second)
    return selected[1] if selected is not None else None


def calibration(results, baseline, rules, *, select=False, unavailable=None, batches=False):
    if baseline is None or baseline['metrics'] is None:
        return {'available': False, 'reason': '阈值校准需要有效真实标签和可用模型，以 F1 下降为参照。', 'families': {}}
    fields = sorted({r['field'] for r in results if r['type'] == 'missing' and r.get('field')}
                    | {field for r in results if r['type'] == 'observed' for field in r.get('fieldMissing', {})})
    calibrated = {'available': True, 'families': {}, 'missingFields': {}}
    groups = [(family, None) for family in CALIBRATION_THRESHOLDS if batches or family != 'prediction_change']
    groups += [('missing', field) for field in fields]
    for family, field in groups:
        cases, skipped = calibration_cases(results, baseline, rules, family, field)
        if not cases and not skipped:
            continue
        thresholds = calibration_grid(cases, family) if select else CALIBRATION_THRESHOLDS[family]
        rows = [calibration_score(cases, family, threshold) for threshold in thresholds]
        candidate = None
        reason = unavailable or '当前实验没有留出样本复测。'
        if select:
            valid_rows = [row for row in rows if calibration_issue(row, skipped, '选阈组') is None]
            reason = calibration_issue(rows[0], skipped, '选阈组') if not valid_rows else None
            if family == 'prediction_change' and skipped:
                reason = f'选阈组有 {skipped} 个批次缺少预测正类比例。'
            if valid_rows:
                # With equal quality, prefer the stricter alert cutoff.
                direction = -1 if family == 'pvalue' else 1
                candidate = max(valid_rows, key=lambda row: (row['f1'], -row['falseAlarm'], direction * row['threshold']))
        reports = calibrated['families'] if field is None else calibrated['missingFields']
        reports[family if field is None else field] = {
            'rows': rows, 'best': None, 'candidate': candidate, 'validation': None,
            'count': len(cases), 'reason': reason,
        }
    if select and calibrated['families'].get('psi', {}).get('candidate') is None:
        calibrated['psiPerformance'] = select_psi_performance(results, baseline, rules)
    return calibrated


def validate_calibration(calibrated, results, baseline, rules):
    groups = [(family, None, report) for family, report in calibrated['families'].items()]
    groups += [('missing', field, report) for field, report in calibrated['missingFields'].items()]
    performance = calibrated.get('psiPerformance')
    if performance is not None:
        groups.append(('psi', performance['field'], performance))
    for family, field, report in groups:
        candidate = report['candidate']
        if candidate is None:
            continue
        cases, skipped = calibration_cases(results, baseline, rules, family, field)
        second = report.get('secondField')
        if second:
            other, other_skipped = calibration_cases(results, baseline, rules, family, second)
            if skipped or other_skipped:
                report.update(validation=None, reason='复测组缺少可比较的双字段 PSI。', best=None)
                continue
            report['validationUniqueHits'] = pair_evidence(cases, other, candidate['threshold'])
            cases = [(affected, max(a, b)) for (affected, a), (_, b) in zip(cases, other)]
        validation = calibration_score(cases, family, candidate['threshold'])
        reason = calibration_issue(validation, skipped, '复测组')
        if family == 'prediction_change':
            previous = calibration_score(cases, family, rules['prediction_change'])
            report['previousValidation'] = previous
            if skipped:
                reason = f'复测组有 {skipped} 个批次缺少预测正类比例。'
            elif not reason and previous['tp'] >= validation['tp'] and previous['fp'] <= validation['fp']:
                if previous['tp'] > validation['tp'] or previous['fp'] < validation['fp']:
                    reason = '同一复测组中，实验原阈值的检出和额外告警表现更好，保留原阈值。'
        if second and not reason and (min(report['validationUniqueHits']) < 2
                                      or validation['fp'] + validation['tn'] < 4):
            reason = '双字段复测需要各自独立检出至少 2 个受影响样本，并覆盖至少 4 个未受影响样本。'
        report.update(validation=validation, reason=reason, best=candidate if reason is None else None)


def calibrate_observed(results, rules):
    """Keep the second half of chronologically ordered experiments out of selection."""
    observed = []
    for result in results:
        scene = result['scenarios'][0]
        observed.append({**scene, 'predictionDelta': batch_signals(result)['predictionDelta'],
                         'fieldPsi': {f['name']: f['psi'] for f in scene['fields']},
                         'fieldMissing': {f['name']: f['missing'] for f in scene['fields']}})
    split = (len(observed) + 1) // 2
    tuning, validation = observed[:split], observed[split:]
    baseline = results[0]['baseline']
    minimum = CALIBRATION_CRITERIA['minScenariosPerClass']
    tuning_hits = sum(row['f1Drop'] >= rules['impact'] for row in tuning)
    validation_hits = sum(row['f1Drop'] >= rules['impact'] for row in validation)
    enough = min(tuning_hits, len(tuning) - tuning_hits) >= minimum
    calibrated = calibration(tuning, baseline, rules, batches=True, select=enough,
                             unavailable=f'选阈组中 F1 下降达标和未达标的批次各需至少 {minimum} 个。')
    if enough and calibrated['available']:
        validate_calibration(calibrated, validation, baseline, rules)
    # Descriptive replay only. Never use the pooled scores to pick a cutoff.
    cases, skipped = calibration_cases(observed, baseline, rules, 'prediction_change')
    replay = calibration_score(cases, 'prediction_change', rules['prediction_change'])
    return {**calibrated, 'predictionReplay': {**replay, 'skipped': skipped},
            'screening': {**CALIBRATION_CRITERIA, 'source': 'batches', 'splitMethod': 'chronological',
                          'tuningSamples': len(tuning), 'validationSamples': len(validation),
                          'tuningAffected': tuning_hits, 'validationAffected': validation_hits,
                          'affectedBatches': tuning_hits + validation_hits,
                          'otherBatches': len(observed) - tuning_hits - validation_hits}}


def comparison_frames(reference, current, label, current_label, *, id_columns=(None, None), settings=None, model_inputs=False):
    """Align real datasets by feature name; never fill absent fields or discard rows."""
    if label and label not in reference:
        raise ValueError('基准数据中不存在所选真实标签列')
    if current_label and current_label not in current:
        raise ValueError('待检测数据中不存在所选真实标签列')
    reference_id, current_id = id_columns
    excluded = omitted(settings)
    features = [name for name in reference if name not in (label, reference_id)
                and (model_inputs or name not in excluded)]
    if not set(features) - excluded:
        raise ValueError('基准数据至少需要一个非标签字段')
    missing = [name for name in features if name not in current or name in (current_label, current_id)]
    if missing:
        raise ValueError('待检测数据缺少基准特征字段：' + '、'.join(missing))
    aligned = current[features].copy()
    for name in features:
        if field_type(reference[name]) == 'numeric' and (settings or {}).get(name) != 'categorical':
            converted = pd.to_numeric(aligned[name], errors='coerce')
            if (aligned[name].notna() & converted.isna()).any():
                raise ValueError(f'待检测字段 {name} 应为数值，包含无法转换的内容，请检查 CSV')
            aligned[name] = converted
    ignored = [name for name in current if name not in features and name not in excluded and name not in (current_label, label, current_id)]
    return reference[features].copy(), aligned, ignored


def run_comparison(reference, current, model, request, progress, cancelled, *, predictor, imported=None):
    started = time.perf_counter()
    progress(10, '正在对齐基准与待检测字段')
    config = request.get('predictions')
    id_columns = tuple(config[side]['data_id_column'] for side in ('reference', 'current')) if config else (None, None)
    ref_features, cur_features, ignored = comparison_frames(
        reference, current, request['label'], request['current_label'], id_columns=id_columns,
        settings=request.get('field_settings'), model_inputs=bool(model))
    if cancelled():
        raise InterruptedError('检测已取消')
    ref_eval = ref_features.copy()
    cur_eval = cur_features.copy()
    if request['label']:
        ref_eval[request['label']] = reference[request['label']]
    if request['current_label']:
        cur_eval[request['current_label']] = current[request['current_label']]
    if predictor:
        progress(20, '正在评估模型在基准数据上的表现')
    baseline = imported[0] if imported else evaluate(ref_eval, request['label'], model, predictor)
    if cancelled():
        raise InterruptedError('检测已取消')
    field_count = len(set(ref_features.columns) - omitted(request.get('field_settings')))
    progress(30, f'正在准备基准字段统计 · 已完成 0/{field_count} 个字段')

    def prepare_field(done):
        if cancelled():
            raise InterruptedError('检测已取消')
        progress(30 + 10 * done // field_count,
                 f'正在准备基准字段统计 · 已完成 {done}/{field_count} 个字段')

    reference_stats = prepare_reference(ref_features, on_field=prepare_field, settings=request.get('field_settings'))
    field_progress = 40
    progress(field_progress, f'正在检测字段漂移 · 已完成 0/{field_count} 个字段')

    def report_field(done):
        nonlocal field_progress
        if cancelled():
            raise InterruptedError('检测已取消')
        value = 40 + 35 * done // field_count
        if value > field_progress:
            field_progress = value
            progress(value, f'正在检测字段漂移 · 已完成 {done}/{field_count} 个字段')

    fields = detect(ref_features, cur_features, None, request['rules'], on_field=report_field,
                    prepared_reference=reference_stats,
                    missing_thresholds=field_missing_thresholds(request['rules'], request))
    if predictor:
        progress(75, '正在评估模型在待检测数据上的表现')
    evaluation = imported[1] if imported else evaluate(cur_eval, request['current_label'], model, predictor)
    if cancelled():
        raise InterruptedError('检测已取消')
    delta = baseline['metrics']['f1'] - evaluation['metrics']['f1'] if baseline and baseline['metrics'] and evaluation and evaluation['metrics'] else None
    warnings = []
    if ignored:
        warnings.append('待检测数据的额外字段未参与对比：' + '、'.join(ignored))
    if min(len(reference), len(current)) < request['rules']['min_samples']:
        warnings.append(f'至少一份数据少于规则要求的 {request["rules"]["min_samples"]} 个样本，统计结果请谨慎解读。')
    pvalues = [f['pvalue'] for f in fields if f['pvalue'] is not None]
    adjusted_pvalues = [f['adjustedPvalue'] for f in fields if f['adjustedPvalue'] is not None]
    scenario = {'id': 'observed', 'type': 'observed', 'name': '实际采集数据', 'field': '全部基准特征', 'strength': 0,
                'fields': fields, 'evaluation': evaluation, 'maxPsi': max(f['psi'] for f in fields),
                'minPvalue': min(pvalues) if pvalues else None,
                'minAdjustedPvalue': min(adjusted_pvalues) if adjusted_pvalues else None,
                'maxMissing': max(f['missing'] for f in fields),
                'f1Drop': delta, 'impacted': delta >= request['rules']['impact'] if delta is not None else None}
    scenario['psiPerformance'] = psi_performance_result(psi_performance_rule(request['rules'], request),
                                                        {field['name']: field['psi'] for field in fields})
    progress(95, '正在汇总实际检测结果')
    return clean({'mode': 'compare', 'categoricalPsi': 'all', 'pvalueCorrection': 'benjamini-hochberg',
                  'predictionSource': 'csv' if imported else 'model' if predictor else None,
                  'baseline': baseline, 'scenarios': [scenario],
                  'calibration': {'available': False, 'families': {}, 'reason': '单次实际数据对比不自动校准阈值。可使用已有监控规则，或在模拟压力测试中校准后应用。'},
                  'duration': round(time.perf_counter()-started, 3), 'rows': len(reference),
                  'currentRows': len(current), 'fields': len(fields), 'ignoredFields': ignored, 'warnings': warnings,
                  'assumption': ('固定基准与本次实际采集数据按同名字段对比，使用全部样本。'
                                 + ('两批预测按各自业务 ID 对齐，有有效真实标签时计算性能。' if imported
                                    else '有模型和有效真实标签时计算性能。')
                                 + '两批数据的性能差异不能单独证明由漂移导致。')})


def scenario_configs(request):
    configs=[{'id':'control','type':'control','field':'', 'strength':0,'name':'对照组 · 无变化'}]
    names={'mean_shift':'均值偏移','variance':'方差变化','categorical':'类别比例','missing':'缺失值','outlier':'极端值'}
    settings = request.get('field_settings') or {}
    items = [dict(item, categorical_override=True) if settings.get(item['field']) == 'categorical' else item
             for item in request['scenarios']]
    for item in items:
        if not item['enabled']:
            continue
        for mult in ([.5,1,1.5] if request['sweep'] else [1]):
            value=item['strength']*mult
            if item['type'] in ('missing','outlier','categorical'):
                value=min(100,value)
            value=max(-90,value)
            configs.append({**item,'strength':value,'id':f'{item["id"]}-{mult}', 'name':f'{item["field"]} · {names[item["type"]]} {value:+g}%'})
    if request.get('combine'):
        steps=[s for s in items if s['enabled']]
        configs.append({'id':'combined','type':'combined','field':'多个字段','strength':100,
                        'name':f'组合压力 · {len(steps)} 项变换（1×）','steps':steps})
    return configs


def scenario_frame(frame, config, seed):
    if config['type'] == 'control':
        return frame.copy()
    if config['type'] == 'combined':
        current = frame
        for index, step in enumerate(config['steps']):
            step_seed = int(np.random.SeedSequence([seed, index]).generate_state(1)[0])
            current = generate(current, step, step_seed)
        return current
    return generate(frame, config, seed)


def scenario_signals(fields):
    return {'maxPsi': max((f['psi'] for f in fields), default=0),
            'minPvalue': min((f['pvalue'] for f in fields if f['pvalue'] is not None), default=None),
            'minAdjustedPvalue': min((f['adjustedPvalue'] for f in fields if f['adjustedPvalue'] is not None), default=None),
            'maxMissing': max((f['missing'] for f in fields), default=0)}


def calibration_samples(frame, label, samples, min_samples, rng):
    classes = class_values(frame[label])
    if frame[label].isna().any() or classes.nunique() != 2:
        return None
    first_class = classes.to_numpy() == classes.iloc[0]
    first = rng.permutation(np.flatnonzero(first_class))
    second = rng.permutation(np.flatnonzero(~first_class))
    # Equal-size subsets with near-original class proportions and both labels in each.
    size = min(samples or len(frame), len(first) // 2 + len(second) // 2)
    if size < min_samples or min(len(first), len(second)) < 2:
        return None
    first_size = int(np.clip(round(size * len(first) / len(frame)),
                             max(1, size - len(second) // 2), min(size - 1, len(first) // 2)))
    second_size = size - first_size
    tuning = rng.permutation(np.concatenate([first[:first_size], second[:second_size]]))
    validation = rng.permutation(np.concatenate([first[first_size:2 * first_size], second[second_size:2 * second_size]]))
    return frame.iloc[tuning].reset_index(drop=True), frame.iloc[validation].reset_index(drop=True)


def check_psi_noise(report, frame, settings, seed, cancelled, repeats=40):
    """Veto a locked simulation rule if same-source resamples frequently trigger it."""
    if not report or not report['best']:
        return
    names = [report['field']]
    if report.get('secondField'):
        names.append(report['secondField'])
    types = {name: (settings or {}).get(name) or field_type(frame[name]) for name in names}
    rng = np.random.default_rng(np.random.SeedSequence([seed, 1771]))
    hits = 0
    for _ in range(repeats):
        if cancelled():
            raise InterruptedError('实验已取消')
        left, right = rng.integers(len(frame), size=(2, len(frame)))
        # Preserve correlations by drawing the same row indices for both fields.
        peak = max(distribution(frame[name].iloc[left], frame[name].iloc[right], types[name])['psi']
                   for name in names)
        hits += int(peak >= report['candidate']['threshold'])
    report['noiseCheck'] = {'hits': hits, 'repeats': repeats, 'sampleSize': len(frame)}
    if hits / repeats > CALIBRATION_CRITERIA['maxFalseAlarm']:
        report.update(best=None, reason='未施加扰动的同源重采样告警频率过高，暂不推荐。')


def calibrate_experiment(source, configs, results, baseline, model, request, predictor, progress, cancelled):
    rules = request['rules']
    if not baseline or baseline['metrics'] is None:
        return calibration(results, baseline, rules)
    label = request['label']
    seed_split, seed_tuning, seed_validation = np.random.SeedSequence(request['seed']).spawn(3)
    folds = calibration_samples(source, label, request['samples'], rules['min_samples'], np.random.default_rng(seed_split))
    screening = {**CALIBRATION_CRITERIA, 'tuningSamples': None, 'validationSamples': None}
    if folds is None:
        reason = f'无法从原始数据划出两组互不重叠的样本。每组需要至少 {rules["min_samples"]} 行且包含两类真实标签，请检查数据量和实验采样数。'
        return {**calibration(results, baseline, rules, unavailable=reason), 'screening': screening}

    # An unchanged control and repeated configurations provide no extra evidence.
    pressure_configs = []
    seen = set()
    for config in configs:
        if config['type'] == 'control':
            continue
        steps = config.get('steps', [config])
        key = tuple((s['type'], s['field'], s['strength'], s.get('category') if s['type'] == 'categorical' else None) for s in steps)
        if key not in seen:
            seen.add(key)
            pressure_configs.append(config)

    def check_cancelled(*_):
        if cancelled():
            raise InterruptedError('实验已取消')

    def measure(frame, seed, name, start):
        check_cancelled()
        progress(start, f'正在评估{name}的基准 F1')
        base = evaluate(frame, label, model, predictor, f1_only=True)
        if base['metrics'] is None:
            raise ValueError(f'{name}缺少可用的基准 F1。')
        reference_stats = prepare_reference(frame, label, on_field=check_cancelled, settings=request.get('field_settings'))
        scores = []
        total = len(pressure_configs)
        for i, config in enumerate(pressure_configs):
            check_cancelled()
            progress(start + 10 * i // total, f'正在校准阈值 · {name} {i + 1}/{total} · {config["name"]}')
            try:
                current = scenario_frame(frame, config, seed)
            except ValueError:
                scores.append({**config, 'evaluation': None})
                continue
            evaluation = evaluate(current, label, model, predictor, f1_only=True)
            fields = detect(frame, current, label, rules, on_field=check_cancelled,
                            prepared_reference=reference_stats) if evaluation['metrics'] else []
            scores.append({**config, 'evaluation': evaluation, **scenario_signals(fields),
                           'fieldPsi': {field['name']: field['psi'] for field in fields},
                           'fieldMissing': {field['name']: field['missing'] for field in fields}})
        return scores, base

    try:
        tuning = measure(folds[0], int(seed_tuning.generate_state(1)[0]), '选阈组', 74)
    except ValueError:
        reason = '模型或数据无法在选阈组上完成评估。可检查特征、标签以及模型对压力场景的支持。'
        return {**calibration(results, baseline, rules, unavailable=reason), 'screening': screening}
    screening.update(tuningSamples=len(folds[0]), validationSamples=len(folds[1]))
    calibrated = calibration(*tuning, rules, select=True)
    reports = [*calibrated['families'].values(), *calibrated['missingFields'].values()]
    if calibrated.get('psiPerformance') is not None:
        reports.append(calibrated['psiPerformance'])
    candidates = [report for report in reports if report['candidate'] is not None]
    if candidates:
        try:
            validation = measure(folds[1], int(seed_validation.generate_state(1)[0]), '复测组', 84)
        except ValueError:
            for report in candidates:
                report['reason'] = '模型或数据无法在复测组上完成评估。可检查特征、标签以及模型对压力场景的支持。'
        else:
            validate_calibration(calibrated, *validation, rules)
            check_psi_noise(calibrated.get('psiPerformance'), folds[1], request.get('field_settings'),
                            request['seed'], cancelled)
    check_cancelled()
    return {**calibrated, 'screening': screening}


def run_experiment(frame, model, request, progress, cancelled, *, predictor):
    started = time.perf_counter()
    progress(10, '正在准备基准样本')
    source = frame
    if request['samples']:
        frame=frame.sample(n=request['samples'], replace=request['samples']>len(frame), random_state=request['seed']).reset_index(drop=True)
    if predictor:
        progress(15, '正在评估模型在基准数据上的表现')
    baseline=evaluate(frame,request['label'],model,predictor)
    field_count = len(set(frame.columns) - omitted(request.get('field_settings')) - {request['label']})
    progress(17, f'正在准备基准字段统计 · 0/{field_count} 个字段')

    def prepare_field(done):
        if cancelled():
            raise InterruptedError('实验已取消')
        if field_count:
            progress(17 + 3 * done // field_count,
                     f'正在准备基准字段统计 · {done}/{field_count} 个字段')

    reference_stats = prepare_reference(frame, request['label'], on_field=prepare_field, settings=request.get('field_settings'))
    configs = scenario_configs(request)
    missing_thresholds = field_missing_thresholds(request['rules'], request)
    performance_rule = psi_performance_rule(request['rules'], request)
    main_budget = 54 if baseline and baseline['metrics'] else 70
    results=[]
    reference_distributions = {}
    for index, config in enumerate(configs):
        if cancelled():
            raise InterruptedError('实验已取消')
        scenario_start = 20 + main_budget * index // len(configs)
        progress(scenario_start,
                 f'已完成 {index}/{len(configs)} 个场景 · 正在分析 {config["name"]} · 已完成 0/{field_count} 个字段')
        current = scenario_frame(frame, config, request['seed'])

        def report_field(done):
            if cancelled():
                raise InterruptedError('实验已取消')
            scenario_progress = scenario_start + main_budget * done // (len(configs) * max(field_count, 1))
            progress(scenario_progress,
                     f'已完成 {index}/{len(configs)} 个场景 · 正在分析 {config["name"]} · 已完成 {done}/{field_count} 个字段')

        fields=detect(frame,current,request['label'],request['rules'],on_field=report_field,
                      prepared_reference=reference_stats,missing_thresholds=missing_thresholds)
        for field in fields:
            distribution = field['distribution']
            reference_distribution = {
                'labels': distribution['labels'],
                'values': distribution['reference'],
            }
            shared = reference_distributions.setdefault(field['name'], reference_distribution)
            if shared == reference_distribution:
                del distribution['reference']
        evaluation=evaluate(current,request['label'],model,predictor)
        delta=baseline['metrics']['f1']-evaluation['metrics']['f1'] if baseline and baseline['metrics'] and evaluation and evaluation['metrics'] else None
        results.append({**config,'fields':fields,'evaluation':evaluation,**scenario_signals(fields),
                        'psiPerformance':psi_performance_result(performance_rule, {field['name']: field['psi'] for field in fields}),
                        'f1Drop':delta,'impacted':delta >= request['rules']['impact'] if delta is not None else None})
    if cancelled():
        raise InterruptedError('实验已取消')
    calibrated = calibrate_experiment(source, configs, results, baseline, model, request, predictor, progress, cancelled)
    progress(95, '正在汇总压力测试结果')
    return clean({'categoricalPsi': 'all', 'pvalueCorrection':'benjamini-hochberg',
                  'baseline':baseline,'scenarios':results,'calibration':calibrated,
                  'referenceDistributions': reference_distributions,
                  'duration':round(time.perf_counter()-started,3),'rows':len(frame),'fields':field_count,
                  'assumption':'数值、缺失与极端值场景保留原始标签，仅衡量受控输入扰动下的稳健性；不代表真实线上概念漂移。'})
