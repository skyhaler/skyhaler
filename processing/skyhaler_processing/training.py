"""Shared class definitions and D002 collection targets for training polygons."""

CLASS_GROUPS = {
    "ruderal": "positive",
    "lawn": "negative",
    "crops": "negative",
    "bare_soil": "negative",
    "buildings": "negative",
    "forest": "negative",
    "water": "negative",
}
ALLOWED_LABELS = tuple(CLASS_GROUPS)
LABEL_ORDER = {label: index for index, label in enumerate(ALLOWED_LABELS)}

RUDERAL_TARGET = 100
NEGATIVE_TARGET = 180
NEGATIVE_CLASS_MINIMUMS = {
    "lawn": 40,
    "crops": 40,
    "bare_soil": 40,
    "buildings": 20,
    "forest": 20,
    "water": 20,
}
