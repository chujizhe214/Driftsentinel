from typing import Annotated, Literal
from pydantic import BaseModel, Field, model_serializer, model_validator


class Scenario(BaseModel):
    id: str
    type: Literal['mean_shift', 'variance', 'categorical', 'missing', 'outlier']
    field: str = Field(min_length=1)
    strength: float = Field(ge=-90, le=500)
    category: str | None = None
    enabled: bool = True

    @model_validator(mode='after')
    def validate_strength(self):
        if self.type in ('missing', 'outlier', 'categorical') and not 0 <= self.strength <= 100:
            raise ValueError('缺失率、注入比例或类别比例必须位于 0–100%')
        return self


class FieldMissingRule(BaseModel):
    dataset_id: str = Field(min_length=1)
    model_id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    threshold: float = Field(ge=0, le=1)


class PsiPerformanceRule(BaseModel):
    dataset_id: str = Field(min_length=1)
    model_id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    threshold: float = Field(gt=0, allow_inf_nan=False)
    second_field: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode='after')
    def distinct_fields(self):
        if self.second_field == self.field:
            raise ValueError('双字段 PSI 性能预警需要两个不同的字段')
        return self

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        # Keep single-field snapshots identical to existing workspaces.
        data = handler(self)
        if self.second_field is None:
            data.pop('second_field', None)
        return data


class Rules(BaseModel):
    warning: float = Field(default=.2, gt=0, le=5)
    critical: float = Field(default=.3, gt=0, le=10)
    pvalue: float = Field(default=.05, gt=0, le=.5)
    missing: float = Field(default=.1, ge=0, le=1)
    field_missing: list[FieldMissingRule] = Field(default_factory=list)
    psi_performance: list[PsiPerformanceRule] = Field(default_factory=list)
    prediction_change: float = Field(default=.15, ge=0, le=1)
    impact: float = Field(default=.03, gt=0, le=1)
    window: Literal['15m', '1h', '6h', '24h'] = '1h'
    min_samples: int = Field(default=200, ge=10, le=100000)

    @model_validator(mode='after')
    def validate_order(self):
        if self.critical <= self.warning:
            raise ValueError('严重阈值必须大于预警阈值')
        keys = {(rule.dataset_id, rule.model_id, rule.field) for rule in self.field_missing}
        if len(keys) != len(self.field_missing):
            raise ValueError('同一基准、模型和字段只能保存一条缺失率规则')
        scopes = {(rule.dataset_id, rule.model_id) for rule in self.psi_performance}
        if len(scopes) != len(self.psi_performance):
            raise ValueError('同一基准和模型只能保存一条 PSI 性能预警规则')
        return self


ColumnName = Annotated[str, Field(min_length=1, max_length=512)]


class PredictionBatch(BaseModel):
    table_id: str = Field(min_length=1, max_length=100)
    data_id_column: ColumnName
    prediction_id_column: ColumnName
    class_column: ColumnName
    probability_column: ColumnName | None = None

    @model_validator(mode='after')
    def distinct_columns(self):
        columns = [self.prediction_id_column, self.class_column]
        if self.probability_column:
            columns.append(self.probability_column)
        if len(set(columns)) != len(columns):
            raise ValueError('预测 CSV 的 ID、类别和概率须选择不同的列')
        return self


class ImportedPredictions(BaseModel):
    reference: PredictionBatch
    current: PredictionBatch
    positive_class: ColumnName = '1'
    negative_class: ColumnName = '0'

    @model_validator(mode='after')
    def distinct_classes(self):
        if self.positive_class == self.negative_class:
            raise ValueError('正类与负类不能相同')
        return self


FieldSettings = dict[str, Literal['numeric', 'categorical', 'exclude', 'id', 'time']]


class RunRequest(BaseModel):
    field_settings: FieldSettings | None = None
    name: str = Field(min_length=1, max_length=100)
    dataset_id: str
    mode: Literal['stress', 'compare'] = 'stress'
    current_dataset_id: str | None = None
    current_label: str | None = None
    predictions: ImportedPredictions | None = None
    model_id: str | None = None
    label: str | None = None
    seed: int = Field(default=42, ge=0, le=2**32-1)
    samples: int | None = Field(default=None, ge=30, le=50000)
    scenarios: list[Scenario] = Field(default_factory=list, max_length=20)
    sweep: bool = True
    combine: bool = False
    rules: Rules = Field(default_factory=Rules)

    @model_validator(mode='after')
    def validate_mode(self):
        if self.predictions and (self.mode != 'compare' or self.model_id):
            raise ValueError('预测 CSV 仅用于实际数据对比，请选择一种预测来源')
        if self.predictions and (self.predictions.reference.data_id_column == self.label or
                                 self.predictions.current.data_id_column == self.current_label):
            raise ValueError('业务 ID 和真实标签须选择不同的列')
        if self.mode == 'compare':
            if not self.current_dataset_id:
                raise ValueError('请选择待检测数据集')
            if self.current_dataset_id == self.dataset_id:
                raise ValueError('待检测数据集不能与基准数据集相同')
            # Real comparisons always use both complete datasets, without simulation.
            self.samples = None
            self.scenarios = []
            self.sweep = False
            self.combine = False
        else:
            if not self.scenarios:
                raise ValueError('请至少配置一个漂移场景')
            self.current_dataset_id = None
            self.current_label = None
        return self


class ModelRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=30)
    positive_class: str = '1'
    negative_class: str = '0'
    consent: bool = False


class OnnxMapping(BaseModel):
    inputs: dict[ColumnName, list[ColumnName]] = Field(min_length=1, max_length=200)
    fill: dict[ColumnName, str] = Field(default_factory=dict, max_length=200)
    class_output: ColumnName
    probability_output: ColumnName | None = None
    probability_column: Literal[0, 1] | None = None


class BatchCalibrationRequest(BaseModel):
    experiment_ids: list[str] = Field(min_length=1, max_length=40)


class AdapterRequest(ModelRegistration):
    path: str = Field(min_length=1, max_length=1000)


DatasetRole = Literal['reference', 'current']


class DatasetUpdate(BaseModel):
    field_settings: FieldSettings = Field(default_factory=dict)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    label: str | None = None
    role: DatasetRole | None = None
