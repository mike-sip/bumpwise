import numpy as np


def stats(values):
    a = np.array(values, dtype=np.float_)  # BREAK np.float_ removed, use np.float64
    missing = np.NaN  # BREAK np.NaN removed, use np.nan
    label = np.unicode_("x")  # BREAK np.unicode_ removed, use np.str_
    total = np.product(a)  # BREAK np.product removed, use np.prod
    rounded = np.round_(a, 2)  # BREAK np.round_ removed, use np.round
    inside = np.in1d(a, [1.0])  # ALLOWED deprecated, use np.isin
    stacked = np.row_stack([a, a])  # ALLOWED deprecated, use np.vstack
    return np.mean(a), missing, label, total, rounded, inside, stacked
