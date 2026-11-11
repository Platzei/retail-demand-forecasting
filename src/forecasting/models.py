from __future__ import annotations

from math import sqrt
from statistics import fmean


MODEL_NAMES = {"naive": "Последняя неделя", "moving_average": "Скользящее среднее"}


def predict(model: str, history: list[float], window: int = 4) -> float:
    if not history:
        raise ValueError("Sales history is empty")
    if model == "naive":
        return float(history[-1])
    if model == "moving_average":
        if window < 1 or len(history) < window:
            raise ValueError("Not enough weeks for the moving average")
        return fmean(history[-window:])
    raise ValueError(f"Unknown model: {model}")


def metrics(actual: list[float], predicted: list[float]) -> dict:
    if not actual or len(actual) != len(predicted):
        raise ValueError("Actual and predicted values must have the same nonzero length")
    errors = [a - p for a, p in zip(actual, predicted)]
    absolute_error = sum(abs(error) for error in errors)
    total = sum(abs(value) for value in actual)
    return {"mae": absolute_error / len(errors),
            "rmse": sqrt(fmean(error ** 2 for error in errors)),
            "wape_percent": 100 * absolute_error / total if total else None}
