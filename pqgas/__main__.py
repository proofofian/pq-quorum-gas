"""python -m pqgas [--k 13] [--plot docs/quorum_gas.png]

Calibrate the model on results/measured.json, then print, for each signature
scheme, the gas of a k-signature quorum check, whether it fits in one
transaction under the EIP-7825 cap, and the most signatures one transaction
can hold.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .model import TX_GAS_CAP, calibrate, load_schemes, max_signers, quorum_gas, table

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pqgas", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--measured", default=str(ROOT / "results/measured.json"))
    ap.add_argument("--schemes", default=str(Path(__file__).parent / "schemes.json"))
    ap.add_argument("--k", type=int, default=13, help="quorum size to price (default 13, as in 13-of-19)")
    ap.add_argument("--json", help="also write the table to this file")
    ap.add_argument("--plot", help="draw gas against k for each scheme (needs matplotlib)")
    a = ap.parse_args(argv)

    measured = json.loads(Path(a.measured).read_text())
    cal = calibrate(measured)
    schemes = load_schemes(Path(a.schemes))
    rows = table(schemes, cal, a.k)

    print(f"Calibrated on {sum(1 for r in measured['rows'] if r['status'] == 'ok')} measured transactions; "
          f"worst model error on them {cal.max_error:.2%}")
    print(f"Per-signer quorum overhead W = {cal.W:,.0f} gas, ABI tokens per signer = {cal.t_abi:,.0f}")
    print(f"Transaction cap (EIP-7825): {TX_GAS_CAP:,} gas\n")
    gk = f"gas_k{a.k}"
    print(f"{'scheme':36} {'basis':9} {'verify gas':>11} {f'{a.k} sigs':>12} {'x ECDSA':>8} "
          f"{'floor':>5} {'max/tx':>7} {'txs':>4}")
    for r in rows:
        print(f"{r['scheme']:36} {r['basis']:9} {r['verify_gas']:>11,.0f} {r[gk]:>12,} {r['x_ecdsa']:>8} "
              f"{'yes' if r['floor_binds'] else 'no':>5} {r['max_signers_per_tx']:>7} {r['txs_for_k']:>4}")

    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps({"k": a.k, "calibration": cal.__dict__, "rows": rows}, indent=2) + "\n")
        print(f"\nwrote {a.json}")

    if a.plot:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            print("plot needs matplotlib", file=sys.stderr)
            return 2
        fig, ax = plt.subplots(figsize=(9.5, 4.8))
        colors = plt.get_cmap("tab20").colors
        ks = list(range(1, 41))
        styles = {"measured": "-", "published": "--", "proposed": ":"}
        for i, s in enumerate(schemes):
            is_ecdsa = s.name.startswith("ECDSA")
            ax.semilogy(ks, [quorum_gas(s, k, cal, is_ecdsa)[0] for k in ks], styles[s.basis],
                        color=colors[(2 * i) % 20 if i < 10 else (2 * i + 1) % 20],
                        label=f"{s.name} ({s.basis})", linewidth=1.4)
        ax.axhline(TX_GAS_CAP, color="black", linewidth=1)
        ax.text(1, TX_GAS_CAP * 1.15, "EIP-7825 transaction cap", fontsize=8)
        ax.axvline(a.k, color="gray", linewidth=0.8)
        ax.set_xlabel("signatures checked in one transaction (k)")
        ax.set_ylabel("transaction gas")
        ax.legend(fontsize=7, loc="center left", bbox_to_anchor=(1.01, 0.5), frameon=False)
        fig.tight_layout()
        fig.savefig(a.plot, dpi=150)
        print(f"wrote {a.plot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
