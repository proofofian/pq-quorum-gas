"""Transaction gas for a k-of-n quorum check, under the Osaka rules.

A quorum transaction costs

    gas(k) = 21000 + max(4 T(k) + X(k), 10 T(k))

where T(k) is the calldata token count (a zero byte is 1 token, any other byte
is 4), X(k) is execution gas, 4 per token is the standard calldata price, and
10 per token is the EIP-7623 floor. EIP-7825 caps any one transaction at
2^24 = 16,777,216 gas.

Execution and calldata both grow linearly with the number of signatures:

    X(k) = X0 + k (W + v)        T(k) = T0 + k (t_abi + t_sig)

v is the scheme's verification cost, W the quorum contract's work per signer
apart from verification (loop, index check, key lookup, the call itself),
t_sig the tokens of the signer's signature and any key passed with it, and
t_abi the ABI encoding around each signature. X0, T0, W and t_abi are
calibrated from the transactions measured on a local chain (results/measured.json).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

TX_BASE = 21_000
STANDARD_PER_TOKEN = 4
FLOOR_PER_TOKEN = 10
TX_GAS_CAP = 2**24


def tx_gas(tokens: float, execution: float) -> tuple[float, bool]:
    """Total gas and whether the EIP-7623 floor set the price."""
    standard = STANDARD_PER_TOKEN * tokens + execution
    floor = FLOOR_PER_TOKEN * tokens
    return TX_BASE + max(standard, floor), floor > standard


def fit_line(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - slope * mx, slope


@dataclass
class Calibration:
    """Per-signer constants fitted from measured transactions."""

    X0: float  # execution not tied to any signer
    T0: float  # calldata tokens not tied to any signer
    W: float  # per-signer quorum overhead, excluding verification
    t_abi: float  # per-signer ABI tokens around the signature bytes
    max_error: float  # worst relative error of the model on the measured rows
    notes: dict = field(default_factory=dict)


def calibrate(measured: dict) -> Calibration:
    rows = [r for r in measured["rows"] if r["status"] == "ok"]
    by = lambda scheme: [r for r in rows if r["scheme"].startswith(scheme) and isinstance(r["k"], int)]
    falcon, ecdsa = by("ethfalcon"), by("ecdsa")
    direct = next(r for r in rows if r["k"] == "direct verify()")

    def execution(r):
        return r["gas_used"] - TX_BASE - STANDARD_PER_TOKEN * r["calldata_tokens"]

    # Falcon's bare verify(), sent alone, gives the verifier's own execution:
    # remove the 4-byte selector, the call's ABI words and the 20-byte key handle.
    v_falcon = execution(direct)
    X0f, slope_f = fit_line([r["k"] for r in falcon], [execution(r) for r in falcon])
    T0f, tslope_f = fit_line([r["k"] for r in falcon], [r["calldata_tokens"] for r in falcon])
    W = slope_f - v_falcon

    # ABI tokens per signer: the measured per-signer token slope less the
    # signature's own tokens. Falcon and ECDSA should agree closely.
    t_abi_f = tslope_f - falcon[0]["signature_tokens"]
    t_abi_e = None

    # Check the line against every measured row of both schemes.
    X0e, slope_e = fit_line([r["k"] for r in ecdsa], [execution(r) for r in ecdsa])
    T0e, tslope_e = fit_line([r["k"] for r in ecdsa], [r["calldata_tokens"] for r in ecdsa])
    t_abi_e = tslope_e - sum(r["signature_tokens"] for r in ecdsa) / len(ecdsa)
    t_abi = t_abi_f
    worst = 0.0
    for r in falcon:
        g, _ = tx_gas(T0f + tslope_f * r["k"], X0f + slope_f * r["k"])
        worst = max(worst, abs(g - r["gas_used"]) / r["gas_used"])
    for r in ecdsa:
        g, _ = tx_gas(T0e + tslope_e * r["k"], X0e + slope_e * r["k"])
        worst = max(worst, abs(g - r["gas_used"]) / r["gas_used"])

    return Calibration(
        X0=X0f, T0=T0f, W=W, t_abi=t_abi, max_error=worst,
        notes={
            "falcon_verify_execution": v_falcon,
            "falcon_per_signer_execution": slope_f,
            "falcon_per_signer_tokens": tslope_f,
            "ecdsa_per_signer_execution": slope_e,
            "ecdsa_per_signer_tokens": tslope_e,
            "ecdsa_fixed_execution": X0e,
            "ecdsa_fixed_tokens": T0e,
            "abi_tokens_per_signer_falcon": t_abi_f,
            "abi_tokens_per_signer_ecdsa": t_abi_e,
            "falcon_signature_tokens": falcon[0]["signature_tokens"],
            "falcon_signature_bytes": 1064,
        },
    )


@dataclass
class Scheme:
    name: str
    verify_gas: float  # execution of one verification
    calldata_bytes: int  # signature bytes, plus key bytes if the key travels in calldata
    basis: str  # "measured", "published" or "proposed"
    source: str
    calldata_gas: float | None = None  # when the source states calldata gas instead of bytes

    def tokens_per_signer(self, cal: Calibration) -> float:
        if self.basis == "measured":
            return cal.notes["falcon_per_signer_tokens"]
        if self.calldata_gas:
            sig = self.calldata_gas / STANDARD_PER_TOKEN
        else:
            # No measured encoding for this scheme: count every byte as nonzero,
            # an upper bound on its calldata cost.
            sig = 4 * self.calldata_bytes
        return cal.t_abi + sig


def quorum_gas(s: Scheme, k: int, cal: Calibration, ecdsa: bool = False) -> tuple[float, bool]:
    if ecdsa:
        n = cal.notes
        T = n["ecdsa_fixed_tokens"] + n["ecdsa_per_signer_tokens"] * k
        X = n["ecdsa_fixed_execution"] + n["ecdsa_per_signer_execution"] * k
    else:
        T = cal.T0 + s.tokens_per_signer(cal) * k
        X = cal.X0 + (cal.W + s.verify_gas) * k
    return tx_gas(T, X)


def max_signers(s: Scheme, cal: Calibration, ecdsa: bool = False, cap: int = TX_GAS_CAP) -> int:
    lo, hi = 0, 1
    while quorum_gas(s, hi, cal, ecdsa)[0] <= cap:
        hi *= 2
        if hi > 1_000_000:
            return hi
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if quorum_gas(s, mid, cal, ecdsa)[0] <= cap:
            lo = mid
        else:
            hi = mid
    return lo


def load_schemes(path: Path) -> list[Scheme]:
    return [Scheme(**d) for d in json.loads(path.read_text())]


def table(schemes, cal, k_ref: int = 13):
    ecdsa_ref = None
    rows = []
    for s in schemes:
        is_ecdsa = s.name.startswith("ECDSA")
        g, floor = quorum_gas(s, k_ref, cal, is_ecdsa)
        if is_ecdsa:
            ecdsa_ref = g
        rows.append({
            "scheme": s.name, "basis": s.basis, "verify_gas": s.verify_gas,
            "calldata_bytes": s.calldata_bytes, f"gas_k{k_ref}": round(g),
            "floor_binds": floor, "fits_one_tx": g <= TX_GAS_CAP,
            "max_signers_per_tx": max_signers(s, cal, is_ecdsa),
            "txs_for_k": math.ceil(k_ref / max(1, max_signers(s, cal, is_ecdsa))),
            "source": s.source,
        })
    for r in rows:
        r["x_ecdsa"] = round(r[f"gas_k{k_ref}"] / ecdsa_ref, 1) if ecdsa_ref else None
    return rows
