"""Measure k-of-n quorum checks with real transactions on a local chain.

Starts Anvil with the Osaka rules (EIP-7623 calldata floor, EIP-7825
transaction gas cap), deploys the contracts built by compile.mjs, and for each
quorum size k sends one execute() transaction and records the gas it used.

Run from the repository root:
    node bench/compile.mjs
    python bench/measure.py            # writes results/measured.json

Needs Foundry's anvil and cast on PATH. Uses only throwaway keys derived from
fixed strings; nothing here touches a real network.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TX_GAS_CAP = 2**24  # EIP-7825
ANVIL_SENDER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"  # Anvil's first unlocked dev account


class Chain:
    def __init__(self, url: str):
        self.url = url
        self.id = 0

    def rpc(self, method, params):
        self.id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}).encode()
        req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.load(r)
        if "error" in out:
            raise RuntimeError(f"{method}: {out['error']}")
        return out["result"]

    def send(self, to, data, gas=None):
        tx = {"from": ANVIL_SENDER, "data": data}
        if to:
            tx["to"] = to
        if gas is None:
            gas = int(self.rpc("eth_estimateGas", [tx]), 16)
            gas = min(int(gas * 1.1) + 10_000, TX_GAS_CAP)
        tx["gas"] = hex(gas)
        h = self.rpc("eth_sendTransaction", [tx])
        for _ in range(200):
            rec = self.rpc("eth_getTransactionReceipt", [h])
            if rec:
                if rec["status"] != "0x1":
                    raise RuntimeError(f"transaction reverted: {h}")
                return rec
            time.sleep(0.05)
        raise RuntimeError("no receipt")

    def estimate(self, to, data):
        return int(self.rpc("eth_estimateGas", [{"from": ANVIL_SENDER, "to": to, "data": data}]), 16)

    def call(self, to, data):
        return self.rpc("eth_call", [{"from": ANVIL_SENDER, "to": to, "data": data}, "latest"])


def cast(*args) -> str:
    return subprocess.run(["cast", *args], check=True, capture_output=True, text=True).stdout.strip()


def deploy(chain, bytecode, ctor_sig=None, *ctor_args):
    data = bytecode
    if ctor_sig:
        data += cast("abi-encode", ctor_sig, *ctor_args)[2:]
    return chain.send(None, data)["contractAddress"]


def calldata_tokens(data_hex: str) -> int:
    b = bytes.fromhex(data_hex[2:])
    zeros = b.count(0)
    return zeros + 4 * (len(b) - zeros)


# ---------------------------------------------------------------- Falcon vector

def falcon_vector():
    """Test vector 0 from ZKNOX's ETHFALCON test suite (pinned in lib/ETHFALCON)."""
    src = (ROOT / "lib/ETHFALCON/test/ethfalcon.t.sol").read_text()
    body = src.split("function testVector0()")[1].split("function testVector1()")[0]
    pkc = [int(x) for x in re.search(r"tmp_pkc = \[([^\]]+)\]", body).group(1).split(",")]
    s2 = [int(x) for x in re.search(r"tmp_s2 = \[([^\]]+)\]", body).group(1).split(",")]
    lits = re.findall(r'bytes memory \w+ =\s*"([^"]*)"', body)
    message = bytes(int(h, 16) for h in re.findall(r"\\x([0-9a-fA-F]{2})", lits[0]))
    salt = bytes(int(h, 16) for h in re.findall(r"\\x([0-9a-fA-F]{2})", lits[1]))
    assert len(pkc) == 32 and len(s2) == 32 and len(message) == 32 and len(salt) == 40
    sig = salt + b"".join(w.to_bytes(32, "big") for w in s2)
    return pkc, message, sig


# ---------------------------------------------------------------- runs

def run_ecdsa(chain, art, ks, n):
    keys = [cast("keccak", f"pq-quorum-gas signer {i}") for i in range(n)]
    addrs = [cast("wallet", "address", "--private-key", k) for k in keys]
    q = deploy(chain, art["EcdsaQuorum"]["bytecode"], "constructor(address[])", "[" + ",".join(addrs) + "]")
    digest = cast("keccak", "pq-quorum-gas digest")
    sigs = [cast("wallet", "sign", "--no-hash", "--private-key", k, digest) for k in keys]
    return sweep(chain, q, digest, sigs, ks, "ecdsa-secp256k1")


def run_falcon(chain, art, ks, n):
    pkc, message, sig = falcon_vector()
    v = deploy(chain, art["ZKNOX_ethfalcon"]["bytecode"])
    # setKey takes abi.encode(uint256[] ntth): offset, length, then the 32 words
    key_bytes = "0x" + f"{0x20:064x}" + f"{32:064x}" + "".join(f"{w:064x}" for w in pkc)
    set_key = cast("calldata", "setKey(bytes)", key_bytes)
    pointers = []
    for _ in range(n):
        ret = chain.call(v, set_key)
        pointers.append("0x" + cast("abi-decode", "f()(bytes)", ret)[2:].rjust(40, "0")[-40:])
        chain.send(v, set_key)
    # One bare ERC-7913 verify() call, sent as a transaction, to separate the
    # verifier's own cost from the quorum contract's per-signer overhead.
    direct = cast("calldata", "verify(bytes,bytes32,bytes)", pointers[0], "0x" + message.hex(), "0x" + sig.hex())
    rec = chain.send(v, direct)
    direct_row = {"scheme": "ethfalcon-512 (ZKNOX main)", "k": "direct verify()",
                  "calldata_bytes": (len(direct) - 2) // 2, "calldata_tokens": calldata_tokens(direct),
                  "status": "ok", "gas_used": int(rec["gasUsed"], 16)}
    print(direct_row, file=sys.stderr)
    q = deploy(chain, art["Erc7913Quorum"]["bytecode"], "constructor(address,address[])", v,
               "[" + ",".join(pointers) + "]")
    digest = "0x" + message.hex()
    # Every signer slot holds its own key pointer to the same Falcon key, so each
    # verification reads a separate cold pointer, as distinct keys would.
    sigs = ["0x" + sig.hex()] * n
    return [direct_row] + sweep(chain, q, digest, sigs, ks, "ethfalcon-512 (ZKNOX main)")


def sweep(chain, q, digest, sigs, ks, scheme):
    # Warm-up: the first execute() moves the nonce slot from zero to one, which
    # costs about 17,100 gas more than every later call. Pay it before measuring.
    chain.send(q, cast("calldata", "execute(bytes32,uint256,uint256[],bytes[])", digest, "1", "[0]",
                       "[" + sigs[0] + "]"))
    rows = []
    for k in ks:
        who = "[" + ",".join(str(i) for i in range(k)) + "]"
        data = cast("calldata", "execute(bytes32,uint256,uint256[],bytes[])", digest, str(k), who,
                    "[" + ",".join(sigs[:k]) + "]")
        row = {"scheme": scheme, "k": k, "calldata_bytes": (len(data) - 2) // 2,
               "calldata_tokens": calldata_tokens(data),
               "signature_tokens": sum(calldata_tokens(x) for x in sigs[:k]) / k}
        try:
            est = chain.estimate(q, data)
        except RuntimeError as e:
            row.update(status="error", detail=str(e)[:200])
            rows.append(row)
            print(row, file=sys.stderr)
            continue
        if est > TX_GAS_CAP:
            row.update(status="over_tx_cap", estimate=est)
        else:
            rec = chain.send(q, data)
            row.update(status="ok", gas_used=int(rec["gasUsed"], 16), estimate=est)
        rows.append(row)
        print(f"{scheme:28} k={k:4} {row['status']:12} gas={row.get('gas_used', row.get('estimate'))}",
              file=sys.stderr)
    return rows


def cap_check(chain):
    """Confirm the chain rejects a transaction whose gas limit is above the cap."""
    try:
        chain.send("0x000000000000000000000000000000000000dEaD", "0x", gas=TX_GAS_CAP + 1)
        return False
    except RuntimeError:
        return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", default=os.environ.get("PQGAS_RPC"), help="use a running chain instead of starting one")
    ap.add_argument("--port", type=int, default=8556)
    ap.add_argument("--out", default=str(ROOT / "results/measured.json"))
    a = ap.parse_args(argv)

    art = json.loads((ROOT / "build/contracts.json").read_text())["contracts"]
    proc = None
    url = a.rpc
    if not url:
        url = f"http://127.0.0.1:{a.port}"
        proc = subprocess.Popen(
            ["anvil", "--hardfork", "osaka", "--enable-tx-gas-limit", "--gas-limit", "60000000",
             "--port", str(a.port), "--silent"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                Chain(url).rpc("eth_chainId", [])
                break
            except Exception:
                time.sleep(0.1)
    chain = Chain(url)
    try:
        rejected = cap_check(chain)
        ecdsa = run_ecdsa(chain, art, [1, 2, 4, 8, 13, 19, 32, 64, 128], 128)
        falcon = run_falcon(chain, art, list(range(1, 15)), 14)
    finally:
        if proc:
            proc.terminate()
    out = {
        "chain": {"client": chain.rpc("web3_clientVersion", []) if not proc else "anvil (stopped)",
                  "hardfork": "osaka", "tx_gas_cap": TX_GAS_CAP, "cap_enforced": rejected},
        "sources": {"ETHFALCON": "github.com/ZKNoxHQ/ETHFALCON @ 5d60fa1 (main, 2026-11-23), test vector 0 of test/ethfalcon.t.sol",
                    "compiler": json.loads((ROOT / "build/contracts.json").read_text())["compiler"],
                    "settings": "optimizer 10000 runs, evm cancun (ETHFALCON main profile)"},
        "rows": ecdsa + falcon,
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
