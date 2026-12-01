"""Validate construction without adapting source data."""

from math import isfinite


def integer(value, name, *, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")


def number(value, name, *, positive=False):
    finite = type(value) is int or (type(value) is float and isfinite(value))
    if not finite or value < 0 or (positive and value == 0):
        bound = "positive" if positive else "non-negative"
        raise ValueError(f"{name} must be finite and {bound}")


def fraction(value, name, *, include_one=True):
    number(value, name, positive=True)
    if value > 1 or (not include_one and value == 1):
        raise ValueError(f"{name} is outside the permitted fraction range")


def instance(value, kind, name):
    if not isinstance(value, kind):
        raise ValueError(f"Invalid {name}")


def items(value, kind, name):
    if type(value) is not tuple or not all(isinstance(item, kind) for item in value):
        raise ValueError(f"{name} must be a tuple of {kind.__name__} values")


def text(value, name):
    if type(value) is not str or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
