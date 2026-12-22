"""Fair-value references, each as a margin over today's price (0.20 = the reference is 20% above the price).

Graham  sqrt(22.5 x EPS x BVPS): P/E of 15 and P/B of 1.5 at the same time
Bazin   average dividend of five years / required yield. The required yield is today's long Tesouro IPCA+ real rate,
        not a fixed 6%
Gordon  fair P/B = (ROE - g) / (Ke - g), with the five-year average ROE, g = 12-month inflation (no real growth) and
        Ke = long IPCA+ rate, plus inflation, plus an equity risk premium

They are references, not part of the score, and small changes in the assumptions move them a lot.
"""

import numpy as np
import pandas as pd

EQUITY_RISK_PREMIUM = 0.05


def margins(df: pd.DataFrame, macro: dict) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    pe, pb = df["p_l"].astype(float), df["p_vp"].astype(float)
    ok = pe.gt(0) & pb.gt(0)
    out["graham_margin"] = np.sqrt(22.5 / (pe * pb).where(ok)) - 1
    real, inflation = macro.get("ipca_plus_long_pct"), macro.get("ipca_12m_pct")
    if real is None or inflation is None or pd.isna(real) or pd.isna(inflation) or real <= 0:
        return out.assign(bazin_margin=np.nan, gordon_margin=np.nan)
    real, inflation = real / 100, inflation / 100
    out["bazin_margin"] = df["dividend_yield_5y"].astype(float) / real - 1
    ke = (1 + real) * (1 + inflation) - 1 + EQUITY_RISK_PREMIUM
    fair = (df["roe_5y"].astype(float) - inflation).clip(lower=0) / (ke - inflation)
    out["gordon_margin"] = fair / pb.where(pb.gt(0)) - 1
    return out
