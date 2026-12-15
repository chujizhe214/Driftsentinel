"""Reproducible tabular stress tests, statistical tests and model evaluation."""
import json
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
        values = non_missing.astype(str)
        counts = values.value_counts(sort=False).astype(int)
        item.update(distributionCounts=counts, unique=len(counts))
    return item


def prepare_reference(reference, label=None, *, on_field=None):
    prepared = {}
    for name in reference:
        if name == label:
            continue
        series = reference[name]
        prepared[name] = reference_field(series, field_type(series))
        if on_field:
            on_field(len(prepared))
    return prepared


def profile(frame: pd.DataFrame):
    fields = []
    for name in frame:
        s = frame[name]
        typ = field_type(s)
        item = {'name': name, 'type': typ, 'unique': int(s.nunique()), 'missing': float(s.isna().mean()), 'count': int(s.notna().sum())}
        if typ == 'numeric':
            x = s.dropna().astype(float)
            item.update(mean=float(x.mean()), std=float(x.std(ddof=0)), min=float(x.min()), max=float(x.max()),
                        median=float(x.median()), q25=float(x.quantile(.25)), q75=float(x.quantile(.75)))
        else:
            counts = s.fillna('∅ 缺失').astype(str).value_counts().head(12)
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
        if field_type(s) != 'categorical':
            raise ValueError(f'{field} 不是类别字段')
        if s.nunique() > HIGH_CARDINALITY_THRESHOLD:
            raise ValueError(f'{field} 有超过 {HIGH_CARDINALITY_THRESHOLD} 个类别，仅提供 PSI，不能用于类别比例场景。')
        category = str(config.get('category', ''))
        yes = np.flatnonzero(s.fillna('∅ 缺失').astype(str).to_numpy() == category)
        no = np.flatnonzero(s.fillna('∅ 缺失').astype(str).to_numpy() != category)
        if not len(yes) or not len(no):
            raise ValueError('类别比例场景需要选择一个有样本且不是唯一值的类别。')
        n = round(len(out)*strength/100)
        ids = np.concatenate([rng.choice(yes, n, replace=True), rng.choice(no, len(out)-n, replace=True)])
        rng.shuffle(ids)
        # Resample entire rows so observed feature/label relations stay paired.
        out = frame.iloc[ids].copy().reset_index(drop=True)
    return out


def distribution(reference, current, typ):
    present = current.dropna().astype(float if typ == 'numeric' else str)
    return field_distribution(reference_field(reference, typ), present, len(current))


def field_distribution(reference, present, current_count, current_counts=None):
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
            labels = [f'{edges[i]:.3g}–{edges[i+1]:.3g}' for i in range(len(edges)-1)]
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
        combined_counts = (reference_counts.reindex(category_index, fill_value=0)
                           + current_counts.reindex(category_index, fill_value=0))
        # Match the tie ordering of Series.value_counts used by the original PSI calculation.
        categories = combined_counts.sort_values(ascending=False).head(12).index.tolist()
        labels = categories + (['其他'] if reference['unique'] + len(current_counts) > len(categories) else [])
        ca = reference_counts.reindex(categories, fill_value=0).tolist()
        cb = current_counts.reindex(categories, fill_value=0).tolist()
        if len(labels) > len(categories):
            ca.append(reference_count - reference_missing - sum(ca))
            cb.append(len(present) - sum(cb))
    labels.append('缺失')
    ca.append(reference_missing)
    cb.append(current_missing)
    pa, pb = np.array(ca, dtype=float)/reference_count, np.array(cb, dtype=float)/current_count
    # Add epsilon then renormalize: finite PSI even for previously unseen values.
    ea, eb = np.clip(pa, 1e-6, None), np.clip(pb, 1e-6, None)
    ea /= ea.sum(); eb /= eb.sum()
    psi = float(np.sum((eb-ea)*np.log(eb/ea)))
    return {'labels': labels, 'reference': pa.tolist(), 'current': pb.tolist(), 'psi': psi}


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
    value = values[rule['field']]
    return {'field': rule['field'], 'threshold': rule['threshold'], 'psi': value,
            'triggered': threshold_hit('psi', value, rule['threshold'])}


def detect(reference, current, label, rules, *, on_field=None, missing_thresholds=None,
           prepared_reference=None):
    missing_thresholds = missing_thresholds or {}
    fields = []
    for name in reference:
        if name == label:
            continue
        a, b = reference[name], current[name]
        prepared = prepared_reference[name] if prepared_reference is not None else reference_field(a, field_type(a))
        typ = prepared['type']
        present = b.dropna().astype(float if typ == 'numeric' else str)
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


CALIBRATION_THRESHOLDS = {
    'psi': (.05, .1, .15, .2, .25, .3, .4, .5),
    'pvalue': (.001, .005, .01, .025, .05, .1),
    'missing': (.02, .05, .1, .15, .2, .3),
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


def select_psi_performance(results, baseline, rules):
    """Choose one field and cutoff using the selection partition only."""
    fields = sorted({field for result in results for field in result.get('fieldPsi', {})})
    selected = None
    for field in fields:
        cases, skipped = calibration_cases(results, baseline, rules, 'psi', field)
        values = sorted({value for _, value in cases})
        # Midpoints represent changes in the alert decision without placing the cutoff on an observation.
        thresholds = [(a + b) / 2 for a, b in zip(values, values[1:])]
        rows = [calibration_score(cases, 'psi', threshold) for threshold in thresholds]
        for row in rows:
            if calibration_issue(row, skipped, '选阈组') is not None:
                continue
            quality = (row['f1'], -row['falseAlarm'])
            if selected is None or quality > selected[0]:
                selected = (quality, {'field': field, 'rows': rows, 'count': len(cases),
                                      'candidate': row, 'validation': None, 'best': None, 'reason': None})
    return selected[1] if selected is not None else None


def calibration(results, baseline, rules, *, select=False, unavailable=None):
    if baseline is None or baseline['metrics'] is None:
        return {'available': False, 'reason': '阈值校准需要有效真实标签和可用模型，以 F1 下降为参照。', 'families': {}}
    fields = sorted({r['field'] for r in results if r['type'] == 'missing' and r.get('field')}
                    | {field for r in results if r['type'] == 'observed' for field in r.get('fieldMissing', {})})
    calibrated = {'available': True, 'families': {}, 'missingFields': {}}
    groups = [(family, None) for family in CALIBRATION_THRESHOLDS] + [('missing', field) for field in fields]
    for family, field in groups:
        cases, skipped = calibration_cases(results, baseline, rules, family, field)
        if not cases and not skipped:
            continue
        rows = [calibration_score(cases, family, threshold) for threshold in CALIBRATION_THRESHOLDS[family]]
        candidate = None
        reason = unavailable or '当前实验没有留出样本复测。'
        if select:
            valid_rows = [row for row in rows if calibration_issue(row, skipped, '选阈组') is None]
            reason = calibration_issue(rows[0], skipped, '选阈组') if not valid_rows else None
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
        validation = calibration_score(cases, family, candidate['threshold'])
        reason = calibration_issue(validation, skipped, '复测组')
        report.update(validation=validation, reason=reason, best=candidate if reason is None else None)


def comparison_frames(reference, current, label, current_label, *, id_columns=(None, None)):
    """Align real datasets by feature name; never fill absent fields or discard rows."""
    if label and label not in reference:
        raise ValueError('基准数据中不存在所选真实标签列')
    if current_label and current_label not in current:
        raise ValueError('待检测数据中不存在所选真实标签列')
    reference_id, current_id = id_columns
    features = [name for name in reference if name not in (label, reference_id)]
    if not features:
        raise ValueError('基准数据至少需要一个非标签字段')
    missing = [name for name in features if name not in current or name in (current_label, current_id)]
    if missing:
        raise ValueError('待检测数据缺少基准特征字段：' + '、'.join(missing))
    aligned = current[features].copy()
    for name in features:
        if field_type(reference[name]) == 'numeric':
            converted = pd.to_numeric(aligned[name], errors='coerce')
            if (aligned[name].notna() & converted.isna()).any():
                raise ValueError(f'待检测字段 {name} 应为数值，包含无法转换的内容，请检查 CSV')
            aligned[name] = converted
    ignored = [name for name in current if name not in features and name not in (current_label, label, current_id)]
    return reference[features].copy(), aligned, ignored


def run_comparison(reference, current, model, request, progress, cancelled, *, predictor, imported=None):
    started = time.perf_counter()
    progress(10, '正在对齐基准与待检测字段')
    config = request.get('predictions')
    id_columns = tuple(config[side]['data_id_column'] for side in ('reference', 'current')) if config else (None, None)
    ref_features, cur_features, ignored = comparison_frames(
        reference, current, request['label'], request['current_label'], id_columns=id_columns)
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
    field_count = len(ref_features.columns)
    progress(30, f'正在准备基准字段统计 · 已完成 0/{field_count} 个字段')

    def prepare_field(done):
        if cancelled():
            raise InterruptedError('检测已取消')
        progress(30 + 10 * done // field_count,
                 f'正在准备基准字段统计 · 已完成 {done}/{field_count} 个字段')

    reference_stats = prepare_reference(ref_features, on_field=prepare_field)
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
    return clean({'mode': 'compare', 'pvalueCorrection': 'benjamini-hochberg',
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
    for item in request['scenarios']:
        if not item['enabled']:
            continue
        for mult in ([.5,1,1.5] if request['sweep'] else [1]):
            value=item['strength']*mult
            if item['type'] in ('missing','outlier','categorical'):
                value=min(100,value)
            value=max(-90,value)
            configs.append({**item,'strength':value,'id':f'{item["id"]}-{mult}', 'name':f'{item["field"]} · {names[item["type"]]} {value:+g}%'})
    if request.get('combine'):
        steps=[s for s in request['scenarios'] if s['enabled']]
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
        reference_stats = prepare_reference(frame, label, on_field=check_cancelled)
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
    field_count = len(frame.columns) - (1 if request['label'] else 0)
    progress(17, f'正在准备基准字段统计 · 0/{field_count} 个字段')

    def prepare_field(done):
        if cancelled():
            raise InterruptedError('实验已取消')
        if field_count:
            progress(17 + 3 * done // field_count,
                     f'正在准备基准字段统计 · {done}/{field_count} 个字段')

    reference_stats = prepare_reference(frame, request['label'], on_field=prepare_field)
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
    return clean({'pvalueCorrection':'benjamini-hochberg',
                  'baseline':baseline,'scenarios':results,'calibration':calibrated,
                  'referenceDistributions': reference_distributions,
                  'duration':round(time.perf_counter()-started,3),'rows':len(frame),'fields':len(frame.columns)-(1 if request['label'] else 0),
                  'assumption':'数值、缺失与极端值场景保留原始标签，仅衡量受控输入扰动下的稳健性；不代表真实线上概念漂移。'})
