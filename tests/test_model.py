import json
import unittest
from pathlib import Path

from pqgas.model import (TX_GAS_CAP, Calibration, Scheme, calibrate, fit_line, load_schemes, max_signers,
                         quorum_gas, table, tx_gas)

ROOT = Path(__file__).resolve().parent.parent
MEASURED = json.loads((ROOT / "results/measured.json").read_text())
SCHEMES = load_schemes(ROOT / "pqgas/schemes.json")


class TxGasTests(unittest.TestCase):
    def test_standard_pricing_when_execution_dominates(self):
        g, floor = tx_gas(tokens=1000, execution=100_000)
        self.assertEqual(g, 21_000 + 4 * 1000 + 100_000)
        self.assertFalse(floor)

    def test_floor_when_calldata_dominates(self):
        g, floor = tx_gas(tokens=10_000, execution=1_000)
        self.assertEqual(g, 21_000 + 10 * 10_000)
        self.assertTrue(floor)

    def test_matches_chain_floor_measurement(self):
        # 1,000 bytes of 0xff sent to an empty account used 61,000 gas on the local Osaka chain.
        self.assertEqual(tx_gas(tokens=4000, execution=0)[0], 61_000)

    def test_fit_line(self):
        self.assertEqual(fit_line([1, 2, 3], [3, 5, 7]), (1.0, 2.0))


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.cal = calibrate(MEASURED)

    def test_chain_enforced_the_cap(self):
        self.assertTrue(MEASURED["chain"]["cap_enforced"])
        self.assertEqual(MEASURED["chain"]["tx_gas_cap"], TX_GAS_CAP)

    def test_model_reproduces_measurements(self):
        self.assertLess(self.cal.max_error, 0.005)

    def test_abi_overhead_agrees_across_schemes(self):
        n = self.cal.notes
        self.assertAlmostEqual(n["abi_tokens_per_signer_falcon"], n["abi_tokens_per_signer_ecdsa"], delta=10)

    def test_overhead_is_small_next_to_verification(self):
        self.assertGreater(self.cal.W, 0)
        self.assertLess(self.cal.W, 0.01 * self.cal.notes["falcon_verify_execution"])

    def test_max_signers_matches_measured_cutoff(self):
        # On chain, 12 Falcon signatures fit and 13 exceeded the cap.
        falcon = next(s for s in SCHEMES if s.name.startswith("ETHFALCON"))
        self.assertEqual(max_signers(falcon, self.cal), 12)
        rows = {r["k"]: r["status"] for r in MEASURED["rows"] if r["scheme"].startswith("ethfalcon")}
        self.assertEqual(rows[12], "ok")
        self.assertEqual(rows[13], "over_tx_cap")

    def test_gas_grows_with_k(self):
        for s in SCHEMES:
            e = s.name.startswith("ECDSA")
            self.assertLess(quorum_gas(s, 5, self.cal, e)[0], quorum_gas(s, 6, self.cal, e)[0])

    def test_table(self):
        rows = table(SCHEMES, self.cal, 13)
        self.assertEqual(rows[0]["x_ecdsa"], 1.0)
        for r in rows:
            self.assertEqual(r["fits_one_tx"], r["gas_k13"] <= TX_GAS_CAP)
            self.assertEqual(r["fits_one_tx"], r["max_signers_per_tx"] >= 13)

    def test_unmeasured_encodings_use_all_nonzero_bound(self):
        s = Scheme("x", 1000, 100, "proposed", "test")
        self.assertAlmostEqual(s.tokens_per_signer(self.cal), self.cal.t_abi + 400)


if __name__ == "__main__":
    unittest.main()
