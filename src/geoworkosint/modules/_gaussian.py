"""The linear Gaussian marginal likelihood shared by M4 and M5, with at most one gross reading.

Readings ``y`` (N cells by n rows, as residuals ``r`` from the cell's predicted means) have independent
normal errors of variance ``var``; nuisance parameters enter linearly through ``G`` (N by n by m) with
independent normal priors of precision ``lam``. The nuisances are integrated out exactly (information form):

    log L = -1/2 r'Wr + 1/2 h'H^-1 h - 1/2 log|H| + 1/2 sum log lam - 1/2 sum log var - n/2 log 2 pi,
    H = diag(lam) + G'WG,  h = G'Wr,  W = diag(1 / var).

With ``eps`` > 0 each reading is genuine with probability 1 - eps or uniform over ``range_``, and at most
one reading is taken to be wrong; "reading i wrong" removes it by a rank-one (Sherman-Morrison) update.
Checked against direct computation in the M4 tests.
"""

from __future__ import annotations

import numpy as np

LOG_2PI = float(np.log(2 * np.pi))


def marginal_loglik(r: np.ndarray, var: np.ndarray, G: np.ndarray, lam: np.ndarray, eps: float, range_: float,
                    components: bool = False) -> np.ndarray:
    n = r.shape[1]
    w = 1.0 / var
    GW = G * w[None, :, None]
    H = np.einsum("nim,nik->nmk", GW, G) + np.diag(lam)[None]
    h = np.einsum("nim,ni->nm", GW, r)
    L = np.linalg.cholesky(H)
    logdetH = 2 * np.log(np.diagonal(L, axis1=1, axis2=2)).sum(1)
    Hinv = np.linalg.inv(H)
    Hh = np.einsum("nmk,nk->nm", Hinv, h)
    base = (-0.5 * (w[None] * r ** 2).sum(1) + 0.5 * (h * Hh).sum(1) - 0.5 * logdetH
            + 0.5 * np.log(lam).sum() - 0.5 * np.log(var).sum() - 0.5 * n * LOG_2PI)
    if eps <= 0:
        return base
    # leave reading i out: H_i = H - w_i g_i g_i^T and h_i = h - w_i g_i r_i (Sherman-Morrison)
    Hg = np.einsum("nmk,nik->nim", Hinv, G)                 # H^-1 g_i for every row
    gHg = np.einsum("nim,nim->ni", G, Hg)                   # g_i^T H^-1 g_i
    denom = 1.0 - w[None] * gHg                              # > 0 since H includes the prior
    hHg = np.einsum("nm,nim->ni", h, Hg)                     # h^T H^-1 g_i
    # h_i^T H_i^-1 h_i with h_i = h - w r g:  expand with the Sherman-Morrison inverse
    a_ = w[None] * r                                         # coefficient of g_i in h_i
    quad_h = (h * Hh).sum(1)[:, None]
    t1 = quad_h - 2 * a_ * hHg + a_ ** 2 * gHg               # h_i^T H^-1 h_i
    t2 = (hHg - a_ * gHg) ** 2                               # (g_i^T H^-1 h_i)^2
    quad_i = t1 + w[None] * t2 / denom
    drop = (-0.5 * ((w[None] * r ** 2).sum(1)[:, None] - w[None] * r ** 2) + 0.5 * quad_i
            - 0.5 * (logdetH[:, None] + np.log(denom)) + 0.5 * np.log(lam).sum()
            - 0.5 * (np.log(var).sum() - np.log(var))[None] - 0.5 * (n - 1) * LOG_2PI - np.log(range_))
    comps = np.concatenate([(n * np.log1p(-eps) + base)[:, None], np.log(eps) + (n - 1) * np.log1p(-eps) + drop], axis=1)
    if components:
        return comps
    top = comps.max(1)
    return top + np.log(np.exp(comps - top[:, None]).sum(1))
